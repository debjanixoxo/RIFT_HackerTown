"""Mesh Resilience Index (MRI) scoring via PDR, Fiedler lambda_2, and recovery time."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Set

import networkx as nx
import numpy as np
from scipy.linalg import eigvalsh

from .config import SimulationConfig
from .topology import WaterPipeGrid


@dataclass
class MRISnapshot:
    """Structural and delivery resilience snapshot at a simulation tick."""

    pdr: float
    lambda2_raw: float
    lambda2_norm: float
    recovery_time_s: float
    recovery_score: float
    mri_score: float
    articulation_bridges: List[int]
    gateway_hole_risk: float
    connected_ratio: float
    partition_alert: bool


def compute_fiedler_value(graph: nx.Graph) -> float:
    """Compute the Fiedler algebraic connectivity (second smallest Laplacian eigenvalue lambda_2).

    If the graph is disconnected or has < 2 nodes, returns 0.0 (indicating a structural partition).
    """
    n = graph.number_of_nodes()
    if n < 2:
        return 0.0
    if not nx.is_connected(graph):
        return 0.0

    laplacian = nx.laplacian_matrix(graph, weight="weight").toarray().astype(float)
    evals = eigvalsh(laplacian)
    if len(evals) < 2:
        return 0.0
    return float(max(0.0, evals[1]))


def compute_mri_snapshot(
    grid: WaterPipeGrid,
    cfg: SimulationConfig,
    baseline_lambda2: float,
    pdr: float,
    recovery_time_s: float,
) -> MRISnapshot:
    """Evaluate MRI, Fiedler lambda_2, bridge bottlenecks, and gateway energy hole risk."""
    active_graph = grid.build_active_graph()
    alive_nodes = active_graph.number_of_nodes()

    # Check connectivity to at least one Edge Gateway
    gw_reachable: Set[int] = set()
    for gw_id in grid.gateway_ids:
        if gw_id in active_graph:
            gw_reachable |= nx.node_connected_component(active_graph, gw_id)

    connected_ratio = len(gw_reachable) / max(1, alive_nodes)

    # Fiedler lambda_2 on the active mesh graph
    lambda2_raw = compute_fiedler_value(active_graph)
    if baseline_lambda2 > 1e-9:
        lambda2_norm = min(1.0, lambda2_raw / baseline_lambda2)
    else:
        lambda2_norm = 0.0

    # Also evaluate average component-level algebraic connectivity for diagnostic insight
    # while keeping global lambda2_raw == 0.0 when partitioned (Slide 4: "Fiedler lambda_2 drops near zero")
    partition_alert = lambda2_raw < 1e-4 or connected_ratio < 0.92

    # Identify structural single-bridge bottlenecks (articulation points)
    articulation_bridges: List[int] = []
    if alive_nodes >= 3:
        for comp in nx.connected_components(active_graph):
            if len(comp) >= 3:
                sub = active_graph.subgraph(comp)
                articulation_bridges.extend(
                    nid for nid in nx.articulation_points(sub) if not grid.nodes[nid].is_gateway
                )

    # Gateway Energy Hole Risk: fraction of 1-hop gateway neighbors below 25% SoC
    gw_neighbors: Set[int] = set()
    for gw_id in grid.gateway_ids:
        if gw_id in active_graph:
            gw_neighbors.update(active_graph.neighbors(gw_id))
    if gw_neighbors:
        low_gw_nbrs = sum(1 for nid in gw_neighbors if grid.nodes[nid].soc < 0.25)
        gateway_hole_risk = low_gw_nbrs / len(gw_neighbors)
    else:
        gateway_hole_risk = 1.0

    # Recovery score maps 0s recovery -> 1.0, >= 300s (5 ticks) -> 0.0
    recovery_score = float(np.clip(1.0 - (recovery_time_s / 300.0), 0.0, 1.0))

    mri_0_to_1 = (
        cfg.mri_weight_pdr * float(np.clip(pdr, 0.0, 1.0))
        + cfg.mri_weight_lambda2 * float(np.clip(lambda2_norm, 0.0, 1.0))
        + cfg.mri_weight_recovery * recovery_score
    )

    return MRISnapshot(
        pdr=float(pdr),
        lambda2_raw=lambda2_raw,
        lambda2_norm=lambda2_norm,
        recovery_time_s=recovery_time_s,
        recovery_score=recovery_score,
        mri_score=round(100.0 * mri_0_to_1, 2),
        articulation_bridges=sorted(articulation_bridges),
        gateway_hole_risk=round(gateway_hole_risk, 3),
        connected_ratio=round(connected_ratio, 4),
        partition_alert=partition_alert,
    )
