"""City water-pipe 4-ward sensor grid topology and 802.15.4 link model."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import networkx as nx
import numpy as np

from .config import SimulationConfig


@dataclass
class NodeState:
    """Runtime state of a sensor node or edge gateway."""

    node_id: int
    ward_id: int
    x: float
    y: float
    is_gateway: bool = False
    alive: bool = True
    battery_mah: float = 2400.0
    max_battery_mah: float = 2400.0
    tx_boosted: bool = False
    dying_gasp_sent: bool = False
    is_bridge: bool = False

    # Routing state
    rank: float = math.inf
    primary_parent: Optional[int] = None
    standby_parent: Optional[int] = None
    missed_heartbeats: int = 0
    packet_buffer: List[dict] = field(default_factory=list)

    # Telemetry counters
    packets_generated: int = 0
    packets_forwarded: int = 0
    packets_dropped: int = 0
    control_packets_sent: int = 0

    @property
    def soc(self) -> float:
        """State of charge in [0.0, 1.0]."""
        if self.is_gateway:
            return 1.0
        if self.max_battery_mah <= 0:
            return 0.0
        return max(0.0, min(1.0, self.battery_mah / self.max_battery_mah))


def _ward_bounds(ward_id: int) -> Tuple[float, float, float, float]:
    """Return (xmin, xmax, ymin, ymax) for one of the 4 wards."""
    col = ward_id % 2
    row = ward_id // 2
    xmin = 40.0 if col == 0 else 540.0
    xmax = 455.0 if col == 0 else 960.0
    ymin = 40.0 if row == 0 else 540.0
    ymax = 455.0 if row == 0 else 960.0
    return xmin, xmax, ymin, ymax


def compute_link_etx(
    distance_m: float,
    tx_range_m: float,
    interference_penalty: float = 0.0,
    max_etx: float = 8.0,
) -> Tuple[bool, float, float]:
    """Compute link feasibility, per-packet success probability, and ETX.

    Returns (reachable, success_prob, etx).
    """
    if distance_m > tx_range_m:
        return False, 0.0, math.inf

    ratio = distance_m / max(tx_range_m, 1.0)
    # Realistic 802.15.4 log-distance-inspired packet reception curve
    p_link = max(0.15, min(0.99, 0.99 - 0.62 * (ratio ** 2.2) - interference_penalty))
    etx = min(max_etx, 1.0 / (p_link * p_link))
    return True, p_link, etx


class WaterPipeGrid:
    """300-node underground water-pipe mesh across 4 wards and 4 edge gateways."""

    def __init__(self, config: SimulationConfig) -> None:
        self.config = config
        self.rng = np.random.default_rng(config.seed)
        self.nodes: Dict[int, NodeState] = {}
        self.gateway_ids: List[int] = []
        self.bridge_node_ids: List[int] = []
        self.link_noise: Dict[Tuple[int, int], float] = {}
        self._build_grid()

    def _build_grid(self) -> None:
        cfg = self.config
        num_wards = cfg.num_wards

        # 4 Edge Gateways (one sink per ward, placed near ward center)
        for ward_id in range(num_wards):
            xmin, xmax, ymin, ymax = _ward_bounds(ward_id)
            gx = 0.5 * (xmin + xmax)
            gy = 0.5 * (ymin + ymax)
            gw_id = ward_id
            self.nodes[gw_id] = NodeState(
                node_id=gw_id,
                ward_id=ward_id,
                x=gx,
                y=gy,
                is_gateway=True,
                alive=True,
                battery_mah=math.inf,
                max_battery_mah=math.inf,
                rank=0.0,
            )
            self.gateway_ids.append(gw_id)

        # Distribute sensors across the 4 wards along pipe corridors + feeders
        # Reserve 4 bridge nodes connecting wards across the central pipe cross-mains
        next_id = num_wards
        num_bridges = min(4, max(0, cfg.num_sensors // 40))
        num_regular = cfg.num_sensors - num_bridges
        per_ward_base = num_regular // num_wards
        remainder = num_regular % num_wards

        ward_anchors = {
            0: [(435.0, 250.0), (250.0, 435.0)],
            1: [(565.0, 250.0), (750.0, 435.0)],
            2: [(250.0, 565.0), (435.0, 750.0)],
            3: [(565.0, 750.0), (750.0, 565.0)],
        }

        for ward_id in range(num_wards):
            xmin, xmax, ymin, ymax = _ward_bounds(ward_id)
            count = per_ward_base + (1 if ward_id < remainder else 0)
            # Create structured pipe-grid lines (main trunks + perpendicular streets)
            grid_side = max(3, int(math.ceil(math.sqrt(count))))
            xs = np.linspace(xmin, xmax, grid_side)
            ys = np.linspace(ymin, ymax, grid_side)
            coords: List[Tuple[float, float]] = []
            for gx in xs:
                for gy in ys:
                    jx = float(np.clip(gx + self.rng.normal(0.0, 12.0), xmin - 10, xmax + 10))
                    jy = float(np.clip(gy + self.rng.normal(0.0, 12.0), ymin - 10, ymax + 10))
                    coords.append((jx, jy))
            self.rng.shuffle(coords)
            anchors = ward_anchors.get(ward_id, [])
            selected_coords = anchors + coords[: max(0, count - len(anchors))]

            for x, y in selected_coords[:count]:
                # Slight initial battery variance (85% - 100%)
                init_soc = float(self.rng.uniform(0.85, 1.0))
                self.nodes[next_id] = NodeState(
                    node_id=next_id,
                    ward_id=ward_id,
                    x=x,
                    y=y,
                    is_gateway=False,
                    battery_mah=cfg.battery_capacity_mah * init_soc,
                    max_battery_mah=cfg.battery_capacity_mah,
                )
                next_id += 1

        # Add inter-ward bridge nodes across the 460..540m ward boundaries
        bridge_coords = [
            (498.0, 250.0, 0),  # bridges Ward 0 <-> Ward 1
            (498.0, 750.0, 2),  # bridges Ward 2 <-> Ward 3
            (250.0, 498.0, 0),  # bridges Ward 0 <-> Ward 2
            (750.0, 498.0, 1),  # bridges Ward 1 <-> Ward 3
        ]
        for bx, by, ward_id in bridge_coords[:num_bridges]:
            self.nodes[next_id] = NodeState(
                node_id=next_id,
                ward_id=ward_id,
                x=bx,
                y=by,
                is_gateway=False,
                is_bridge=True,
                battery_mah=cfg.battery_capacity_mah * 0.95,
                max_battery_mah=cfg.battery_capacity_mah,
            )
            self.bridge_node_ids.append(next_id)
            next_id += 1

    def distance(self, a_id: int, b_id: int) -> float:
        na, nb = self.nodes[a_id], self.nodes[b_id]
        return math.hypot(na.x - nb.x, na.y - nb.y)

    def effective_range(self, node_id: int) -> float:
        node = self.nodes[node_id]
        if node.tx_boosted:
            return self.config.boosted_radio_range_m
        return self.config.radio_range_m

    def link_metrics(self, src_id: int, dst_id: int) -> Tuple[bool, float, float]:
        """Evaluate directional link from src_id -> dst_id."""
        src = self.nodes[src_id]
        dst = self.nodes[dst_id]
        if not src.alive or not dst.alive:
            return False, 0.0, math.inf
        d = self.distance(src_id, dst_id)
        tx_range = self.effective_range(src_id)
        noise = self.link_noise.get((min(src_id, dst_id), max(src_id, dst_id)), 0.0)
        return compute_link_etx(d, tx_range, noise, max_etx=self.config.max_etx)

    def neighbors(self, node_id: int) -> List[int]:
        """Return alive neighbors reachable from node_id."""
        if not self.nodes[node_id].alive:
            return []
        result: List[int] = []
        tx_range = self.effective_range(node_id)
        for other_id, other in self.nodes.items():
            if other_id == node_id or not other.alive:
                continue
            if self.distance(node_id, other_id) <= tx_range:
                result.append(other_id)
        return result

    def build_active_graph(self) -> nx.Graph:
        """Build an undirected NetworkX graph of currently alive nodes and active radio links."""
        g = nx.Graph()
        for nid, node in self.nodes.items():
            if node.alive:
                g.add_node(
                    nid,
                    ward_id=node.ward_id,
                    x=node.x,
                    y=node.y,
                    is_gateway=node.is_gateway,
                    soc=node.soc,
                    is_bridge=node.is_bridge,
                )

        alive_ids = list(g.nodes)
        for i in range(len(alive_ids)):
            u = alive_ids[i]
            for j in range(i + 1, len(alive_ids)):
                v = alive_ids[j]
                ok_uv, p_uv, etx_uv = self.link_metrics(u, v)
                ok_vu, p_vu, etx_vu = self.link_metrics(v, u)
                if ok_uv or ok_vu:
                    weight = max(0.05, min(p_uv if ok_uv else 0.2, p_vu if ok_vu else 0.2))
                    etx = min(etx_uv, etx_vu)
                    g.add_edge(u, v, weight=weight, etx=etx)
        return g

    def sensor_ids(self) -> List[int]:
        return [nid for nid, n in self.nodes.items() if not n.is_gateway]

    def alive_sensor_ids(self) -> List[int]:
        return [nid for nid, n in self.nodes.items() if not n.is_gateway and n.alive]
