"""Routing engines: PulseMesh (Dual-Parent Battery-Weighted + Dying-Gasp) vs Standard RPL."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .config import SimulationConfig
from .topology import NodeState, WaterPipeGrid


@dataclass
class RoutingEvent:
    """Diagnostic routing/self-healing event for alerts and metrics."""

    tick: int
    event_type: str
    node_id: int
    detail: str
    control_packets: int = 0


def _parent_cost(
    grid: WaterPipeGrid,
    child: NodeState,
    candidate: NodeState,
    etx: float,
    protocol: str,
    cfg: SimulationConfig,
) -> float:
    """Compute gradient cost through candidate parent."""
    if protocol == "rpl":
        # Standard RPL: pure rank + ETX, blind to battery depletion
        return candidate.rank + etx

    # PulseMesh: Dual-parent battery-weighted gradient cost
    # Penalizes low-SoC relays smoothly and strongly avoids nodes in dying-gasp (<10% SoC)
    if candidate.is_gateway:
        energy_penalty = 0.0
    elif candidate.soc < cfg.dying_gasp_soc_threshold or candidate.dying_gasp_sent:
        energy_penalty = 1e4  # Do not select fading nodes as new parents
    else:
        energy_penalty = cfg.energy_weight * (1.0 / max(candidate.soc, 0.05) - 1.0)

    return candidate.rank + cfg.etx_weight * etx + energy_penalty


def build_dodag(
    grid: WaterPipeGrid,
    protocol: str,
    cfg: SimulationConfig,
    max_iters: int = 12,
) -> None:
    """Compute DODAG ranks and assign primary (+ standby for PulseMesh) parents."""
    for node in grid.nodes.values():
        if not node.alive:
            node.rank = math.inf
            node.primary_parent = None
            node.standby_parent = None
        elif node.is_gateway:
            node.rank = 0.0
            node.primary_parent = None
            node.standby_parent = None
        else:
            node.rank = math.inf
            node.primary_parent = None
            node.standby_parent = None

    # Iterative Bellman-Ford / RPL DODAG convergence from the 4 edge gateways
    for _ in range(max_iters):
        changed = False
        for nid, node in grid.nodes.items():
            if node.is_gateway or not node.alive:
                continue

            candidates: List[Tuple[float, int]] = []
            for nbr_id in grid.neighbors(nid):
                nbr = grid.nodes[nbr_id]
                if not nbr.alive or math.isinf(nbr.rank):
                    continue
                ok, _, etx = grid.link_metrics(nid, nbr_id)
                if not ok:
                    continue
                cost = _parent_cost(grid, node, nbr, etx, protocol, cfg)
                candidates.append((cost, nbr_id))

            candidates.sort(key=lambda item: item[0])
            if not candidates:
                continue

            best_cost, best_parent = candidates[0]
            standby_parent = candidates[1][1] if (protocol == "pulsemesh" and len(candidates) > 1) else None

            if (
                abs(best_cost - node.rank) > 1e-6
                or node.primary_parent != best_parent
                or node.standby_parent != standby_parent
            ):
                node.rank = best_cost
                node.primary_parent = best_parent
                node.standby_parent = standby_parent
                changed = True

        if not changed:
            break


def maintain_routing_tick(
    grid: WaterPipeGrid,
    protocol: str,
    cfg: SimulationConfig,
    tick: int,
) -> List[RoutingEvent]:
    """Run one control-plane maintenance step (dying-gasp pre-handoff, failover, local repair)."""
    events: List[RoutingEvent] = []

    if protocol == "pulsemesh":
        # 1. Dying-Gasp Pre-Handoff (<10% SoC -> 4-byte beacon before blackout)
        fading_ids: List[int] = []
        for nid, node in grid.nodes.items():
            if (
                node.alive
                and not node.is_gateway
                and not node.dying_gasp_sent
                and node.soc < cfg.dying_gasp_soc_threshold
            ):
                node.dying_gasp_sent = True
                node.control_packets_sent += 1
                node.battery_mah = max(0.0, node.battery_mah - cfg.dying_gasp_cost_mah * cfg.demo_drain_multiplier)
                fading_ids.append(nid)
                events.append(
                    RoutingEvent(
                        tick=tick,
                        event_type="DYING_GASP_BEACON",
                        node_id=nid,
                        detail=f"Node {nid} (Ward {node.ward_id}) SoC={node.soc*100:.1f}% emitted 4B dying-gasp beacon.",
                        control_packets=1,
                    )
                )

        # Attached children immediately shift to cached standby parent with zero packet loss
        if fading_ids:
            fading_set = set(fading_ids)
            for nid, node in grid.nodes.items():
                if not node.alive or node.is_gateway:
                    continue
                if node.primary_parent in fading_set:
                    standby = node.standby_parent
                    if standby is not None and grid.nodes[standby].alive and standby not in fading_set:
                        node.primary_parent = standby
                        node.standby_parent = None
                        events.append(
                            RoutingEvent(
                                tick=tick,
                                event_type="STANDBY_HANDOFF",
                                node_id=nid,
                                detail=f"Node {nid} pre-migrated to standby parent {standby} (0 packet loss).",
                                control_packets=0,
                            )
                        )
                    else:
                        node.primary_parent = None

        # 2. Check broken primary links (e.g. sudden flood cluster kill) -> instant standby or TX boost
        need_rebalance = bool(fading_ids)
        for nid, node in grid.nodes.items():
            if not node.alive or node.is_gateway:
                continue

            parent_dead = (
                node.primary_parent is None
                or not grid.nodes[node.primary_parent].alive
                or not grid.link_metrics(nid, node.primary_parent)[0]
            )
            if parent_dead:
                node.missed_heartbeats += 1
                # Instant local failover to cached standby if alive and reachable
                if (
                    node.standby_parent is not None
                    and grid.nodes[node.standby_parent].alive
                    and grid.link_metrics(nid, node.standby_parent)[0]
                ):
                    old_p = node.primary_parent
                    node.primary_parent = node.standby_parent
                    node.standby_parent = None
                    node.missed_heartbeats = 0
                    need_rebalance = True
                    events.append(
                        RoutingEvent(
                            tick=tick,
                            event_type="LOCAL_FAILOVER",
                            node_id=nid,
                            detail=f"Node {nid} failed over from {old_p} to standby {node.primary_parent}.",
                            control_packets=1,
                        )
                    )
                elif node.missed_heartbeats >= cfg.missed_heartbeats_threshold and not node.tx_boosted:
                    # 3 missed heartbeats + ETX spike -> Local gradient repair boosts TX power across gap
                    node.tx_boosted = True
                    node.control_packets_sent += 2
                    need_rebalance = True
                    events.append(
                        RoutingEvent(
                            tick=tick,
                            event_type="CLUSTER_REPAIR_TX_BOOST",
                            node_id=nid,
                            detail=f"Node {nid} boosted TX range to {cfg.boosted_radio_range_m:.0f}m to bridge cluster gap.",
                            control_packets=2,
                        )
                    )
            else:
                node.missed_heartbeats = 0

        if need_rebalance or tick % 5 == 0:
            # Periodic lightweight gradient refresh (energy-aware) or localized repair
            build_dodag(grid, protocol="pulsemesh", cfg=cfg, max_iters=6)

    else:
        # Standard RPL: reactive broadcast storm after 3 missed heartbeats, no standby, no TX boost
        broken_nodes: List[int] = []
        for nid, node in grid.nodes.items():
            if not node.alive or node.is_gateway:
                continue
            parent_dead = (
                node.primary_parent is None
                or not grid.nodes[node.primary_parent].alive
                or not grid.link_metrics(nid, node.primary_parent)[0]
            )
            if parent_dead:
                node.missed_heartbeats += 1
                if node.missed_heartbeats >= cfg.missed_heartbeats_threshold:
                    broken_nodes.append(nid)
            else:
                node.missed_heartbeats = 0

        if broken_nodes:
            # RPL DIS/DIO Trickle timer reset causes reactive broadcast storm across neighborhood
            storm_packets = 0
            for nid in broken_nodes:
                node = grid.nodes[nid]
                # DIS broadcast + neighbors respond with DIO floods
                nbrs = grid.neighbors(nid)
                cost_pkts = 2 + len(nbrs)
                node.control_packets_sent += 2
                node.battery_mah = max(0.0, node.battery_mah - 2 * cfg.control_tx_cost_mah * cfg.demo_drain_multiplier)
                for nbr_id in nbrs:
                    nbr = grid.nodes[nbr_id]
                    if not nbr.is_gateway:
                        nbr.control_packets_sent += 1
                        nbr.battery_mah = max(
                            0.0, nbr.battery_mah - cfg.control_tx_cost_mah * cfg.demo_drain_multiplier
                        )
                storm_packets += cost_pkts

            events.append(
                RoutingEvent(
                    tick=tick,
                    event_type="RPL_BROADCAST_STORM",
                    node_id=broken_nodes[0],
                    detail=f"RPL reactive Trickle reset triggered by {len(broken_nodes)} orphaned nodes ({storm_packets} ctrl pkts).",
                    control_packets=storm_packets,
                )
            )
            build_dodag(grid, protocol="rpl", cfg=cfg, max_iters=6)

    return events
