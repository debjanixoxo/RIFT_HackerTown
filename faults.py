"""Fault injection scenarios for PulseMesh stress testing (Slide 4 & Slide 5)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import numpy as np

from .topology import WaterPipeGrid


@dataclass
class ScheduledFault:
    """A fault event scheduled to occur at a given simulation tick."""

    tick: int
    fault_type: str  # "deplete_relays" | "flood_cluster" | "bridge_partition" | "random_kill"
    severity: float = 0.2  # used by random_kill (0.0 - 0.4) or cluster size
    center_ward: int = 0
    detail: str = ""


def _gateway_relays(grid: WaterPipeGrid, top_k: int = 12) -> List[int]:
    """Identify high-load 1-hop/2-hop relay nodes near gateways."""
    candidates: List[tuple[float, int]] = []
    for nid, node in grid.nodes.items():
        if node.is_gateway or not node.alive:
            continue
        min_gw_dist = min(grid.distance(nid, gw) for gw in grid.gateway_ids)
        # Relays close to gateways carry the heaviest forwarding traffic
        if min_gw_dist <= grid.config.radio_range_m * 1.1:
            candidates.append((min_gw_dist, nid))
    candidates.sort(key=lambda x: x[0])
    return [nid for _, nid in candidates[:top_k]]


def inject_fault(
    grid: WaterPipeGrid,
    fault: ScheduledFault,
    rng: np.random.Generator,
) -> List[int]:
    """Apply a fault to the WaterPipeGrid and return the list of affected node IDs."""
    affected: List[int] = []

    if fault.fault_type == "deplete_relays":
        # Drop selected gateway-adjacent relays below 10% SoC so Dying-Gasp triggers
        targets = _gateway_relays(grid, top_k=max(4, int(fault.severity) if fault.severity >= 1 else 8))
        for nid in targets:
            node = grid.nodes[nid]
            node.battery_mah = node.max_battery_mah * 0.06  # 6% SoC (<10% threshold)
            affected.append(nid)

    elif fault.fault_type == "deplete_relays_blackout":
        # Second phase: relays that entered <10% SoC finally black out
        for nid, node in grid.nodes.items():
            if not node.is_gateway and node.alive and node.soc < 0.08:
                node.battery_mah = 0.0
                node.alive = False
                affected.append(nid)

    elif fault.fault_type == "flood_cluster":
        # Correlated 15-node cluster failure from a pipe burst/flood
        cluster_size = max(1, int(fault.severity) if fault.severity >= 1 else grid.config.flood_cluster_size)
        ward_sensors = [
            nid for nid, n in grid.nodes.items()
            if not n.is_gateway and n.alive and n.ward_id == fault.center_ward
        ]
        if ward_sensors:
            # Pick a central pipe junction node (not the gateway itself) and kill its k nearest neighbors
            gw = grid.nodes[fault.center_ward]
            ward_sensors.sort(key=lambda nid: abs(grid.distance(nid, gw.node_id) - 110.0))
            epicenter = grid.nodes[ward_sensors[0]]
            ward_sensors.sort(key=lambda nid: grid.distance(nid, epicenter.node_id))
            for nid in ward_sensors[:cluster_size]:
                grid.nodes[nid].alive = False
                grid.nodes[nid].battery_mah = 0.0
                affected.append(nid)

    elif fault.fault_type == "bridge_partition":
        # Kill bridge nodes + nearby cross-ward links so Fiedler lambda_2 drops near zero
        targets = [nid for nid in grid.bridge_node_ids if grid.nodes[nid].alive]
        if not targets:
            # Fallback: kill nodes closest to ward boundary x=500 or y=500
            sensors = grid.alive_sensor_ids()
            sensors.sort(key=lambda nid: min(abs(grid.nodes[nid].x - 500.0), abs(grid.nodes[nid].y - 500.0)))
            targets = sensors[:4]
        for nid in targets:
            grid.nodes[nid].alive = False
            grid.nodes[nid].battery_mah = 0.0
            affected.append(nid)

        # Optionally isolate a small ward corner branch to exercise local alert buffering
        ward_sensors = [
            nid for nid, n in grid.nodes.items()
            if not n.is_gateway and n.alive and n.ward_id == fault.center_ward
        ]
        if ward_sensors:
            # Kill 2 bottleneck nodes separating outer corner sensors from their ward gateway
            gw = grid.nodes[fault.center_ward]
            mid_ring = [
                nid for nid in ward_sensors
                if 130.0 <= grid.distance(nid, gw.node_id) <= 210.0
            ]
            for nid in mid_ring[:3]:
                grid.nodes[nid].alive = False
                grid.nodes[nid].battery_mah = 0.0
                affected.append(nid)

    elif fault.fault_type == "random_kill":
        # Kill 0 - 40% of sensor nodes (Slide 5 stress test)
        kill_frac = float(np.clip(fault.severity, 0.0, 0.40))
        alive_sensors = grid.alive_sensor_ids()
        n_kill = int(round(len(alive_sensors) * kill_frac))
        if n_kill > 0 and alive_sensors:
            chosen = rng.choice(alive_sensors, size=min(n_kill, len(alive_sensors)), replace=False)
            for nid in chosen.tolist():
                grid.nodes[nid].alive = False
                grid.nodes[nid].battery_mah = 0.0
                affected.append(nid)

    return affected
