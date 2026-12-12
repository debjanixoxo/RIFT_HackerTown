"""CLI benchmark comparing PulseMesh vs Standard RPL across 0-40% node kills and fault scenarios."""

from __future__ import annotations

import pandas as pd

from .config import SimulationConfig
from .simulator import run_ab_comparison


def run_node_kill_sweep(cfg: SimulationConfig | None = None) -> pd.DataFrame:
    """Run 0% to 40% node-kill stress test comparing PulseMesh vs Standard RPL."""
    cfg = cfg or SimulationConfig()
    rows = []
    for pct in [0.0, 0.10, 0.20, 0.30, 0.40]:
        res = run_ab_comparison(cfg=cfg, scenario="node_kill", kill_pct=pct, fault_tick=8, persist_sqlite=False)
        for proto in ("pulsemesh", "rpl"):
            s = res[proto].summary
            rows.append(
                {
                    "kill_pct": int(pct * 100),
                    "protocol": "PulseMesh" if proto == "pulsemesh" else "Standard RPL",
                    "final_mri": s["final_mri"],
                    "avg_pdr": round(s["avg_pdr"] * 100, 2),
                    "final_pdr": round(s["final_pdr"] * 100, 2),
                    "final_lambda2": s["final_lambda2"],
                    "control_packets": s["total_control_packets"],
                    "final_soc_pct": round(s["final_avg_soc"] * 100, 2),
                }
            )
    return pd.DataFrame(rows)


def run_failure_scenarios(cfg: SimulationConfig | None = None) -> pd.DataFrame:
    """Run the 3 targeted failure scenarios from Slide 4."""
    cfg = cfg or SimulationConfig()
    rows = []
    for scenario in ("relay_depletion", "flood_cluster", "bridge_partition"):
        res = run_ab_comparison(cfg=cfg, scenario=scenario, fault_tick=8, persist_sqlite=False)
        for proto in ("pulsemesh", "rpl"):
            s = res[proto].summary
            rows.append(
                {
                    "scenario": scenario,
                    "protocol": "PulseMesh" if proto == "pulsemesh" else "Standard RPL",
                    "final_mri": s["final_mri"],
                    "avg_pdr": round(s["avg_pdr"] * 100, 2),
                    "final_lambda2": s["final_lambda2"],
                    "control_packets": s["total_control_packets"],
                    "max_buffered": s["max_buffered_packets"],
                }
            )
    return pd.DataFrame(rows)


def main() -> None:
    cfg = SimulationConfig()
    print("=== PulseMesh vs Standard RPL: 0-40% Node-Kill Stress Test ===")
    sweep_df = run_node_kill_sweep(cfg)
    print(sweep_df.to_string(index=False))

    print("\n=== Failure Scenarios (Relay Depletion / Flood 15-Node Cluster / Bridge Partition) ===")
    scen_df = run_failure_scenarios(cfg)
    print(scen_df.to_string(index=False))


if __name__ == "__main__":
    main()
