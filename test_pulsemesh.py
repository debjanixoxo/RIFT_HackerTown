"""Unit tests for PulseMesh prototype (routing, MRI, faults, SQLite store)."""

from __future__ import annotations

import os
import tempfile

from pulsemesh.config import SimulationConfig
from pulsemesh.mri import compute_fiedler_value
from pulsemesh.routing import build_dodag
from pulsemesh.simulator import run_ab_comparison, run_simulation
from pulsemesh.storage import SQLiteStateStore
from pulsemesh.topology import WaterPipeGrid


def test_grid_300_nodes_and_4_gateways() -> None:
    cfg = SimulationConfig(num_sensors=300, num_wards=4)
    grid = WaterPipeGrid(cfg)
    assert len(grid.gateway_ids) == 4
    assert len(grid.sensor_ids()) == 300
    assert len(grid.nodes) == 304

    build_dodag(grid, protocol="pulsemesh", cfg=cfg)
    assigned_primary = sum(1 for nid in grid.sensor_ids() if grid.nodes[nid].primary_parent is not None)
    assigned_standby = sum(1 for nid in grid.sensor_ids() if grid.nodes[nid].standby_parent is not None)
    assert assigned_primary >= 285
    assert assigned_standby >= 250


def test_dying_gasp_pre_handoff_outperforms_rpl() -> None:
    cfg = SimulationConfig(num_sensors=160, num_ticks=20, demo_drain_multiplier=500.0)
    res = run_ab_comparison(cfg=cfg, scenario="relay_depletion", fault_tick=5, persist_sqlite=False)
    pm = res["pulsemesh"]
    rpl = res["rpl"]

    alert_types = {a["alert_type"] for a in pm.alerts}
    assert "DYING_GASP_BEACON" in alert_types
    assert pm.summary["avg_pdr"] >= rpl.summary["avg_pdr"]
    assert pm.summary["total_control_packets"] <= rpl.summary["total_control_packets"]


def test_flood_cluster_triggers_tx_boost() -> None:
    cfg = SimulationConfig(num_sensors=200, num_ticks=20, demo_drain_multiplier=500.0)
    pm = run_simulation(cfg=cfg, protocol="pulsemesh", scenario="flood_cluster", fault_tick=5)
    assert pm.summary["final_alive_nodes"] < 200
    assert pm.summary["final_mri"] > 0.0


def test_bridge_partition_drops_fiedler_and_dispatches_alert() -> None:
    cfg = SimulationConfig(num_sensors=160, num_ticks=15, demo_drain_multiplier=200.0)
    grid = WaterPipeGrid(cfg)
    initial_l2 = compute_fiedler_value(grid.build_active_graph())
    assert initial_l2 > 0.0

    pm = run_simulation(cfg=cfg, protocol="pulsemesh", scenario="bridge_partition", fault_tick=4)
    assert pm.summary["final_lambda2"] < initial_l2
    alert_types = {a["alert_type"] for a in pm.alerts}
    assert "BRIDGE_PARTITION_DISPATCH" in alert_types


def test_sqlite_state_store_persistence() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test_telemetry.db")
        cfg = SimulationConfig(num_sensors=120, num_ticks=10, sqlite_path=db_path)
        res = run_simulation(cfg=cfg, protocol="pulsemesh", scenario="node_kill", kill_pct=0.20, fault_tick=4, persist_sqlite=True)
        assert res.run_id is not None

        store = SQLiteStateStore(db_path)
        try:
            runs = store.fetch_recent_runs()
            assert len(runs) == 1
            assert runs[0]["protocol"] == "pulsemesh"
            assert runs[0]["final_mri"] is not None
        finally:
            store.close()
