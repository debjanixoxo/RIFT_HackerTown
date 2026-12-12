"""Simulation and protocol configuration for PulseMesh."""

from dataclasses import dataclass


@dataclass
class SimulationConfig:
    """Configuration for the 300-node 4-ward water-pipe sensor mesh."""

    # Grid & topology (Slide 2 & Slide 4)
    num_sensors: int = 300
    num_wards: int = 4
    grid_width_m: float = 1000.0
    grid_height_m: float = 1000.0
    radio_range_m: float = 135.0
    boosted_radio_range_m: float = 220.0
    seed: int = 42

    # Timing & telemetry (Slide 4: 60s telemetry)
    telemetry_interval_s: float = 60.0
    num_ticks: int = 40  # 40 * 60s = 40 minutes simulated window (fast interactive demo)

    # Battery model (12-month target baseline, with optional accelerated drain for demo)
    battery_capacity_mah: float = 2400.0
    # 1.0 = realistic coin-cell drain (~12 mo); >1.0 accelerates drain so dying-gasp triggers in minutes
    demo_drain_multiplier: float = 4500.0
    tx_cost_mah: float = 0.0022
    tx_boost_cost_mah: float = 0.0055
    rx_cost_mah: float = 0.0014
    idle_cost_per_tick_mah: float = 0.0004
    control_tx_cost_mah: float = 0.0018
    dying_gasp_cost_mah: float = 0.0003  # 4-byte beacon

    # PulseMesh routing parameters (Slide 2 & Slide 3)
    dying_gasp_soc_threshold: float = 0.10  # <10% SoC triggers 4-byte dying-gasp beacon
    missed_heartbeats_threshold: int = 3    # 3 missed heartbeats triggers repair in RPL / boost
    etx_weight: float = 1.0
    energy_weight: float = 2.5
    max_etx: float = 8.0
    max_buffer_size: int = 64

    # MRI scoring weights (Slide 3)
    mri_weight_pdr: float = 0.45
    mri_weight_lambda2: float = 0.35
    mri_weight_recovery: float = 0.20

    # Fault defaults
    flood_cluster_size: int = 15
    sqlite_path: str = "pulsemesh_telemetry.db"
