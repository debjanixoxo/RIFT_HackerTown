"""SimPy discrete-event simulator for PulseMesh vs Standard RPL."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import simpy

from .config import SimulationConfig
from .faults import ScheduledFault, inject_fault
from .mri import MRISnapshot, compute_fiedler_value, compute_mri_snapshot
from .routing import build_dodag, maintain_routing_tick
from .storage import SQLiteStateStore
from .topology import WaterPipeGrid


@dataclass
class SimulationResult:
    """Full output from a PulseMesh or Standard RPL simulation run."""

    protocol: str
    scenario: str
    run_id: Optional[int]
    grid: WaterPipeGrid
    telemetry_df: pd.DataFrame
    alerts: List[Dict[str, Any]] = field(default_factory=list)
    summary: Dict[str, Any] = field(default_factory=dict)


def _forward_packet(
    grid: WaterPipeGrid,
    src_id: int,
    cfg: SimulationConfig,
    rng: np.random.Generator,
    max_hops: int = 16,
) -> bool:
    """Attempt multi-hop packet delivery from src_id to an Edge Gateway along primary parents."""
    current = src_id
    visited = {current}

    for _ in range(max_hops):
        node = grid.nodes[current]
        if node.is_gateway:
            return True
        if not node.alive or node.primary_parent is None:
            return False

        parent_id = node.primary_parent
        if parent_id in visited:
            return False
        visited.add(parent_id)

        ok, p_link, _ = grid.link_metrics(current, parent_id)
        if not ok:
            return False

        # 802.15.4 link-layer up to 3 attempts
        tx_cost = (cfg.tx_boost_cost_mah if node.tx_boosted else cfg.tx_cost_mah) * cfg.demo_drain_multiplier
        delivered_hop = False
        for _attempt in range(3):
            node.battery_mah = max(0.0, node.battery_mah - tx_cost)
            parent = grid.nodes[parent_id]
            if not parent.is_gateway:
                parent.battery_mah = max(0.0, parent.battery_mah - cfg.rx_cost_mah * cfg.demo_drain_multiplier)
            if rng.random() <= p_link:
                delivered_hop = True
                break

        if not delivered_hop:
            return False

        if not grid.nodes[parent_id].is_gateway:
            grid.nodes[parent_id].packets_forwarded += 1
        current = parent_id

    return False


class MeshSimEngine:
    """Coordinates SimPy processes for telemetry, faults, routing, and MRI scoring."""

    def __init__(
        self,
        cfg: SimulationConfig,
        protocol: str = "pulsemesh",
        faults: Optional[List[ScheduledFault]] = None,
        scenario_name: str = "baseline",
        store: Optional[SQLiteStateStore] = None,
    ) -> None:
        self.cfg = cfg
        self.protocol = protocol.lower()
        self.faults = faults or []
        self.scenario_name = scenario_name
        self.store = store
        self.rng = np.random.default_rng(cfg.seed + (0 if self.protocol == "pulsemesh" else 1000))

        self.grid = WaterPipeGrid(cfg)
        build_dodag(self.grid, protocol=self.protocol, cfg=cfg)
        self.baseline_lambda2 = compute_fiedler_value(self.grid.build_active_graph())

        self.env = simpy.Environment()
        self.tick_records: List[Dict[str, Any]] = []
        self.alerts: List[Dict[str, Any]] = []
        self.run_id: Optional[int] = None
        if self.store is not None:
            kill_pct = max((f.severity for f in self.faults if f.fault_type == "random_kill"), default=0.0)
            self.run_id = self.store.start_run(self.protocol, self.scenario_name, cfg.num_sensors, kill_pct)

        # Track recovery duration after a fault degrades PDR
        self._degraded_since_tick: Optional[int] = None
        self._last_recovery_time_s: float = 0.0

    def _emit_alert(self, tick: int, severity: str, alert_type: str, node_id: Optional[int], message: str) -> None:
        alert = {
            "tick": tick,
            "severity": severity,
            "alert_type": alert_type,
            "node_id": node_id,
            "message": message,
        }
        self.alerts.append(alert)
        if self.store is not None and self.run_id is not None:
            self.store.log_alert(self.run_id, tick, severity, alert_type, node_id, message)

    def _fault_process(self) -> simpy.events.Event:
        """SimPy process injecting scheduled faults at exact simulation timestamps."""
        faults_by_tick: Dict[int, List[ScheduledFault]] = {}
        for f in self.faults:
            faults_by_tick.setdefault(f.tick, []).append(f)

        for tick in range(self.cfg.num_ticks):
            yield self.env.timeout(self.cfg.telemetry_interval_s)
            for fault in faults_by_tick.get(tick, []):
                affected = inject_fault(self.grid, fault, self.rng)
                self._emit_alert(
                    tick,
                    "WARNING",
                    f"FAULT_{fault.fault_type.upper()}",
                    affected[0] if affected else None,
                    f"Injected {fault.fault_type} affecting {len(affected)} nodes ({fault.detail}).",
                )

    def _telemetry_and_mri_process(self) -> simpy.events.Event:
        """SimPy 60s periodic telemetry, routing maintenance, and MRI evaluation loop."""
        cfg = self.cfg
        for tick in range(cfg.num_ticks):
            # Advance to end of tick window (slightly after fault injection within same tick)
            yield self.env.timeout(cfg.telemetry_interval_s)

            # 1. Idle battery drain & natural battery blackout check
            for node in self.grid.nodes.values():
                if not node.is_gateway and node.alive:
                    node.battery_mah = max(0.0, node.battery_mah - cfg.idle_cost_per_tick_mah * cfg.demo_drain_multiplier)
                    if node.battery_mah <= 0.0:
                        node.alive = False

            # 2. Control-plane maintenance (Dying-gasp pre-handoff / RPL storm / TX boost)
            routing_events = maintain_routing_tick(self.grid, self.protocol, cfg, tick)
            ctrl_pkts_tick = sum(ev.control_packets for ev in routing_events)
            for ev in routing_events:
                sev = "INFO" if ev.event_type in ("DYING_GASP_BEACON", "STANDBY_HANDOFF", "LOCAL_FAILOVER") else "WARNING"
                self._emit_alert(tick, sev, ev.event_type, ev.node_id, ev.detail)

            # 3. 60s sensor telemetry generation & multi-hop forwarding
            generated = 0
            delivered = 0
            buffered_total = 0

            for nid in self.grid.alive_sensor_ids():
                node = self.grid.nodes[nid]
                node.packets_generated += 1
                generated += 1
                pkt = {"src": nid, "tick": tick, "type": "pressure"}

                # Try flushing buffered alerts first if PulseMesh recovered connectivity
                if self.protocol == "pulsemesh" and node.packet_buffer:
                    flushed = []
                    for bpkt in node.packet_buffer:
                        if _forward_packet(self.grid, nid, cfg, self.rng):
                            delivered += 1
                            generated += 1
                            flushed.append(bpkt)
                        else:
                            break
                    if flushed:
                        node.packet_buffer = node.packet_buffer[len(flushed):]

                if _forward_packet(self.grid, nid, cfg, self.rng):
                    delivered += 1
                else:
                    if self.protocol == "pulsemesh" and len(node.packet_buffer) < cfg.max_buffer_size:
                        node.packet_buffer.append(pkt)
                    else:
                        node.packets_dropped += 1

                buffered_total += len(node.packet_buffer)

            pdr = delivered / max(1, generated)

            # Track recovery time when PDR dips below 0.90 and returns >= 0.90
            if pdr < 0.90:
                if self._degraded_since_tick is None:
                    self._degraded_since_tick = tick
                self._last_recovery_time_s = (tick - self._degraded_since_tick + 1) * cfg.telemetry_interval_s
            else:
                if self._degraded_since_tick is not None:
                    self._last_recovery_time_s = (tick - self._degraded_since_tick) * cfg.telemetry_interval_s
                    self._degraded_since_tick = None
                else:
                    self._last_recovery_time_s = 0.0

            # 4. Evaluate MRI (PDR + Fiedler lambda_2 + recovery score)
            mri: MRISnapshot = compute_mri_snapshot(
                self.grid,
                cfg,
                baseline_lambda2=self.baseline_lambda2,
                pdr=pdr,
                recovery_time_s=self._last_recovery_time_s,
            )

            if mri.partition_alert:
                self._emit_alert(
                    tick,
                    "CRITICAL",
                    "BRIDGE_PARTITION_DISPATCH",
                    mri.articulation_bridges[0] if mri.articulation_bridges else None,
                    f"Fiedler lambda_2 dropped to {mri.lambda2_raw:.4f} (connected={mri.connected_ratio*100:.1f}%). Crew dispatch alerted!",
                )

            alive_sensors = [self.grid.nodes[nid] for nid in self.grid.alive_sensor_ids()]
            avg_soc = float(np.mean([n.soc for n in alive_sensors])) if alive_sensors else 0.0
            min_relay_soc = float(min((n.soc for n in alive_sensors), default=0.0))

            row = {
                "tick": tick,
                "sim_time_s": float(self.env.now),
                "alive_nodes": len(alive_sensors),
                "delivered_packets": delivered,
                "generated_packets": generated,
                "buffered_packets": buffered_total,
                "control_packets": ctrl_pkts_tick,
                "pdr": round(mri.pdr, 4),
                "lambda2_raw": round(mri.lambda2_raw, 5),
                "lambda2_norm": round(mri.lambda2_norm, 4),
                "recovery_time_s": round(mri.recovery_time_s, 1),
                "mri_score": mri.mri_score,
                "avg_soc": round(avg_soc, 4),
                "min_relay_soc": round(min_relay_soc, 4),
                "gateway_hole_risk": mri.gateway_hole_risk,
                "connected_ratio": mri.connected_ratio,
                "num_bridges": len(mri.articulation_bridges),
            }
            self.tick_records.append(row)
            if self.store is not None and self.run_id is not None:
                self.store.log_tick(self.run_id, row)

    def run(self) -> SimulationResult:
        """Execute the SimPy simulation and return telemetry DataFrame + summary."""
        self.env.process(self._fault_process())
        self.env.process(self._telemetry_and_mri_process())
        self.env.run(until=self.cfg.num_ticks * self.cfg.telemetry_interval_s + 1.0)

        df = pd.DataFrame(self.tick_records)
        final_mri = float(df["mri_score"].iloc[-1]) if not df.empty else 0.0
        avg_pdr = float(df["pdr"].mean()) if not df.empty else 0.0
        final_lambda2 = float(df["lambda2_raw"].iloc[-1]) if not df.empty else 0.0
        total_ctrl = int(df["control_packets"].sum()) if not df.empty else 0

        if self.store is not None and self.run_id is not None:
            self.store.finish_run(self.run_id, final_mri, avg_pdr, final_lambda2)

        summary = {
            "protocol": self.protocol,
            "scenario": self.scenario_name,
            "final_mri": round(final_mri, 2),
            "avg_mri": round(float(df["mri_score"].mean()), 2) if not df.empty else 0.0,
            "avg_pdr": round(avg_pdr, 4),
            "final_pdr": round(float(df["pdr"].iloc[-1]), 4) if not df.empty else 0.0,
            "final_lambda2": round(final_lambda2, 5),
            "total_control_packets": total_ctrl,
            "final_avg_soc": round(float(df["avg_soc"].iloc[-1]), 4) if not df.empty else 0.0,
            "final_alive_nodes": int(df["alive_nodes"].iloc[-1]) if not df.empty else 0,
            "max_buffered_packets": int(df["buffered_packets"].max()) if not df.empty else 0,
        }
        return SimulationResult(
            protocol=self.protocol,
            scenario=self.scenario_name,
            run_id=self.run_id,
            grid=self.grid,
            telemetry_df=df,
            alerts=self.alerts,
            summary=summary,
        )


def build_scenario_faults(
    scenario: str,
    kill_pct: float = 0.20,
    fault_tick: int = 8,
) -> List[ScheduledFault]:
    """Construct standard fault schedules for the 4 core scenarios."""
    if scenario == "relay_depletion":
        return [
            ScheduledFault(
                tick=fault_tick,
                fault_type="deplete_relays",
                severity=10,
                detail="Gateway-adjacent relays hit <10% SoC",
            ),
            ScheduledFault(
                tick=fault_tick + 2,
                fault_type="deplete_relays_blackout",
                severity=10,
                detail="Depleted relays reach 0% SoC blackout",
            ),
        ]
    if scenario == "flood_cluster":
        return [
            ScheduledFault(
                tick=fault_tick,
                fault_type="flood_cluster",
                severity=15,
                center_ward=0,
                detail="Pipe burst floods 15-node cluster in Ward 0",
            )
        ]
    if scenario == "bridge_partition":
        return [
            ScheduledFault(
                tick=fault_tick,
                fault_type="bridge_partition",
                severity=1,
                center_ward=0,
                detail="Bridge failure partitions Ward 0",
            )
        ]
    if scenario == "node_kill":
        return [
            ScheduledFault(
                tick=fault_tick,
                fault_type="random_kill",
                severity=kill_pct,
                detail=f"{kill_pct*100:.0f}% random node kill stress test",
            )
        ]
    return []


def run_simulation(
    cfg: Optional[SimulationConfig] = None,
    protocol: str = "pulsemesh",
    scenario: str = "node_kill",
    kill_pct: float = 0.20,
    fault_tick: int = 8,
    persist_sqlite: bool = False,
) -> SimulationResult:
    """Run a single protocol simulation."""
    cfg = cfg or SimulationConfig()
    faults = build_scenario_faults(scenario=scenario, kill_pct=kill_pct, fault_tick=fault_tick)
    store = SQLiteStateStore(cfg.sqlite_path) if persist_sqlite else None
    try:
        engine = MeshSimEngine(
            cfg=cfg,
            protocol=protocol,
            faults=faults,
            scenario_name=scenario,
            store=store,
        )
        return engine.run()
    finally:
        if store is not None:
            store.close()


def run_ab_comparison(
    cfg: Optional[SimulationConfig] = None,
    scenario: str = "node_kill",
    kill_pct: float = 0.20,
    fault_tick: int = 8,
    persist_sqlite: bool = False,
) -> Dict[str, SimulationResult]:
    """Run head-to-head comparison: PulseMesh vs Standard RPL on identical grid & faults."""
    cfg = cfg or SimulationConfig()
    pulsemesh_res = run_simulation(
        cfg=cfg,
        protocol="pulsemesh",
        scenario=scenario,
        kill_pct=kill_pct,
        fault_tick=fault_tick,
        persist_sqlite=persist_sqlite,
    )
    rpl_res = run_simulation(
        cfg=cfg,
        protocol="rpl",
        scenario=scenario,
        kill_pct=kill_pct,
        fault_tick=fault_tick,
        persist_sqlite=persist_sqlite,
    )
    return {"pulsemesh": pulsemesh_res, "rpl": rpl_res}
