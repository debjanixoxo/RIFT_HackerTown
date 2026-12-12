"""PulseMesh MRI Console — Interactive Streamlit + Plotly Dashboard (Team RIFT)."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from pulsemesh.benchmark import run_node_kill_sweep
from pulsemesh.config import SimulationConfig
from pulsemesh.simulator import SimulationResult, run_ab_comparison
from pulsemesh.storage import SQLiteStateStore

st.set_page_config(
    page_title="PulseMesh MRI Console | Team RIFT",
    page_icon="💧",
    layout="wide",
)

# Subtle styling aligned with Team RIFT presentation palette
st.markdown(
    """
    <style>
    .stApp { background-color: #F7F4EF; color: #1A241E; }
    .rift-banner {
        background: linear-gradient(120deg, #1B3B2B 0%, #254D39 100%);
        color: #F7F4EF;
        padding: 1.1rem 1.5rem;
        border-radius: 10px;
        border-left: 6px solid #C24D2C;
        margin-bottom: 1rem;
    }
    .rift-banner h1 { margin: 0; font-size: 1.65rem; color: #F7F4EF; }
    .rift-banner p { margin: 0.25rem 0 0 0; opacity: 0.9; font-size: 0.92rem; }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    """
    <div class="rift-banner">
        <h1>PulseMesh · Mesh Resilience Index (MRI) Console</h1>
        <p>Team RIFT (BMSCE) · Dual-Parent Battery-Weighted Gradient Routing + Dying-Gasp Pre-Handoff vs Standard RPL</p>
    </div>
    """,
    unsafe_allow_html=True,
)


def _plot_topology(res: SimulationResult, show_standby: bool = False) -> go.Figure:
    grid = res.grid
    fig = go.Figure()

    # Ward quadrant dividers
    fig.add_shape(type="line", x0=500, y0=0, x1=500, y1=1000, line=dict(color="rgba(27,59,43,0.18)", dash="dot"))
    fig.add_shape(type="line", x0=0, y0=500, x1=1000, y1=500, line=dict(color="rgba(27,59,43,0.18)", dash="dot"))

    # Primary DODAG edges
    px_edges, py_edges = [], []
    sx_edges, sy_edges = [], []
    for nid, node in grid.nodes.items():
        if not node.alive or node.is_gateway:
            continue
        if node.primary_parent is not None and grid.nodes[node.primary_parent].alive:
            p = grid.nodes[node.primary_parent]
            px_edges.extend([node.x, p.x, None])
            py_edges.extend([node.y, p.y, None])
        if show_standby and node.standby_parent is not None and grid.nodes[node.standby_parent].alive:
            sp = grid.nodes[node.standby_parent]
            sx_edges.extend([node.x, sp.x, None])
            sy_edges.extend([node.y, sp.y, None])

    if px_edges:
        fig.add_trace(
            go.Scatter(
                x=px_edges,
                y=py_edges,
                mode="lines",
                line=dict(width=0.9, color="rgba(27, 59, 43, 0.30)"),
                name="Primary DODAG Link",
                hoverinfo="skip",
            )
        )
    if show_standby and sx_edges:
        fig.add_trace(
            go.Scatter(
                x=sx_edges,
                y=sy_edges,
                mode="lines",
                line=dict(width=0.7, color="rgba(194, 77, 44, 0.25)", dash="dot"),
                name="Standby Parent Link",
                hoverinfo="skip",
            )
        )

    # Categorize nodes
    groups = {
        "Healthy Sensor": {"x": [], "y": [], "text": [], "color": "#2A6F4E", "size": 7, "symbol": "circle"},
        "TX Boosted (Cluster Repair)": {"x": [], "y": [], "text": [], "color": "#E09F3E", "size": 9, "symbol": "triangle-up"},
        "Dying-Gasp (<10% SoC)": {"x": [], "y": [], "text": [], "color": "#C24D2C", "size": 10, "symbol": "circle-open-dot"},
        "Dead / Flooded": {"x": [], "y": [], "text": [], "color": "#7D8480", "size": 7, "symbol": "x"},
        "Edge Gateway (Ward Sink)": {"x": [], "y": [], "text": [], "color": "#1B3B2B", "size": 14, "symbol": "diamond"},
    }

    for nid, node in grid.nodes.items():
        hover = (
            f"Node {nid} (Ward {node.ward_id})<br>"
            f"Alive: {node.alive} | SoC: {node.soc*100:.1f}%<br>"
            f"Primary: {node.primary_parent} | Standby: {node.standby_parent}<br>"
            f"Buffered: {len(node.packet_buffer)} | Boosted: {node.tx_boosted}"
        )
        if node.is_gateway:
            key = "Edge Gateway (Ward Sink)"
        elif not node.alive:
            key = "Dead / Flooded"
        elif node.dying_gasp_sent or node.soc < 0.10:
            key = "Dying-Gasp (<10% SoC)"
        elif node.tx_boosted:
            key = "TX Boosted (Cluster Repair)"
        else:
            key = "Healthy Sensor"

        groups[key]["x"].append(node.x)
        groups[key]["y"].append(node.y)
        groups[key]["text"].append(hover)

    for label, g in groups.items():
        if not g["x"]:
            continue
        fig.add_trace(
            go.Scatter(
                x=g["x"],
                y=g["y"],
                mode="markers",
                name=f"{label} ({len(g['x'])})",
                text=g["text"],
                hoverinfo="text",
                marker=dict(color=g["color"], size=g["size"], symbol=g["symbol"]),
            )
        )

    fig.update_layout(
        title=f"{'PulseMesh' if res.protocol == 'pulsemesh' else 'Standard RPL'} — 4-Ward Water-Pipe Grid",
        xaxis=dict(range=[0, 1000], title="Meters (East-West)"),
        yaxis=dict(range=[0, 1000], title="Meters (North-South)", scaleanchor="x", scaleratio=1),
        height=560,
        margin=dict(l=20, r=20, t=45, b=20),
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#F7F4EF",
    )
    return fig


def _plot_comparison_curves(pm_df: pd.DataFrame, rpl_df: pd.DataFrame, fault_tick: int) -> go.Figure:
    fig = make_subplots(
        rows=2,
        cols=2,
        subplot_titles=(
            "Mesh Resilience Index (MRI, 0-100)",
            "Packet Delivery Ratio (PDR)",
            "Fiedler Algebraic Connectivity (lambda_2)",
            "Control Overhead (Packets / Tick)",
        ),
    )

    metrics = [
        ("mri_score", 1, 1),
        ("pdr", 1, 2),
        ("lambda2_raw", 2, 1),
        ("control_packets", 2, 2),
    ]

    for col_name, r, c in metrics:
        fig.add_trace(
            go.Scatter(
                x=pm_df["tick"],
                y=pm_df[col_name],
                mode="lines+markers",
                name="PulseMesh",
                line=dict(color="#1B3B2B", width=2.5),
                showlegend=(r == 1 and c == 1),
            ),
            row=r,
            col=c,
        )
        fig.add_trace(
            go.Scatter(
                x=rpl_df["tick"],
                y=rpl_df[col_name],
                mode="lines+markers",
                name="Standard RPL",
                line=dict(color="#C24D2C", width=2.2, dash="dash"),
                showlegend=(r == 1 and c == 1),
            ),
            row=r,
            col=c,
        )
        fig.add_vline(x=fault_tick, line_width=1, line_dash="dot", line_color="#555", row=r, col=c)

    fig.update_layout(
        height=620,
        margin=dict(l=20, r=20, t=50, b=20),
        paper_bgcolor="#F7F4EF",
        plot_bgcolor="#FFFFFF",
        legend=dict(orientation="h", yanchor="bottom", y=1.04, xanchor="right", x=1.0),
    )
    return fig


# Sidebar Controls
with st.sidebar:
    st.header("Simulation Controls")
    scenario_label = st.selectbox(
        "Failure / Stress Scenario",
        [
            "node_kill",
            "relay_depletion",
            "flood_cluster",
            "bridge_partition",
        ],
        format_func=lambda k: {
            "node_kill": "0-40% Node-Kill Stress Test",
            "relay_depletion": "Relay Battery Depletion (<10% SoC)",
            "flood_cluster": "Flood Kills 15-Node Cluster",
            "bridge_partition": "Bridge Node Partitions Ward",
        }[k],
    )
    kill_pct = st.slider("Node-Kill Percentage (%)", min_value=0, max_value=40, value=20, step=5) / 100.0
    num_sensors = st.slider("Pipe Sensor Count", min_value=120, max_value=360, value=300, step=20)
    num_ticks = st.slider("Simulated Ticks (60s each)", min_value=20, max_value=60, value=35, step=5)
    fault_tick = st.slider("Fault Injection Tick", min_value=3, max_value=max(4, num_ticks - 5), value=8)
    drain_mult = st.slider("Demo Battery Drain Multiplier", min_value=500, max_value=8000, value=4500, step=500)
    persist_db = st.checkbox("Persist Telemetry to SQLite", value=True)

    run_btn = st.button("Run PulseMesh vs Standard RPL", type="primary", use_container_width=True)
    sweep_btn = st.button("Run 0-40% Node-Kill Sweep", use_container_width=True)

cfg = SimulationConfig(
    num_sensors=num_sensors,
    num_ticks=num_ticks,
    demo_drain_multiplier=float(drain_mult),
)

if "ab_result" not in st.session_state or run_btn:
    with st.spinner("Running SimPy 300-node simulation (PulseMesh vs Standard RPL)..."):
        st.session_state["ab_result"] = run_ab_comparison(
            cfg=cfg,
            scenario=scenario_label,
            kill_pct=kill_pct,
            fault_tick=fault_tick,
            persist_sqlite=persist_db,
        )

if sweep_btn:
    with st.spinner("Running 0% - 40% node-kill stress sweep..."):
        st.session_state["sweep_df"] = run_node_kill_sweep(cfg=cfg)

ab = st.session_state["ab_result"]
pm_res: SimulationResult = ab["pulsemesh"]
rpl_res: SimulationResult = ab["rpl"]
pm_sum, rpl_sum = pm_res.summary, rpl_res.summary

# KPI Row
c1, c2, c3, c4 = st.columns(4)
c1.metric(
    "PulseMesh Final MRI",
    f"{pm_sum['final_mri']:.1f} / 100",
    f"{pm_sum['final_mri'] - rpl_sum['final_mri']:+.1f} vs RPL ({rpl_sum['final_mri']:.1f})",
)
c2.metric(
    "PulseMesh Avg PDR",
    f"{pm_sum['avg_pdr']*100:.1f}%",
    f"{(pm_sum['avg_pdr'] - rpl_sum['avg_pdr'])*100:+.1f}% vs RPL ({rpl_sum['avg_pdr']*100:.1f}%)",
)
c3.metric(
    "Fiedler Connectivity (lambda_2)",
    f"{pm_sum['final_lambda2']:.4f}",
    f"{pm_sum['final_lambda2'] - rpl_sum['final_lambda2']:+.4f} vs RPL",
)
c4.metric(
    "Control Overhead (Packets)",
    f"{pm_sum['total_control_packets']}",
    f"{pm_sum['total_control_packets'] - rpl_sum['total_control_packets']:+d} vs RPL ({rpl_sum['total_control_packets']})",
    delta_color="inverse",
)

tab_metrics, tab_map, tab_alerts, tab_db = st.tabs(
    ["MRI & Protocol Comparison", "4-Ward Mesh Topology", "Health Alerts & Crew Dispatch", "SQLite State Store"]
)

with tab_metrics:
    st.plotly_chart(
        _plot_comparison_curves(pm_res.telemetry_df, rpl_res.telemetry_df, fault_tick=fault_tick),
        use_container_width=True,
    )

    if "sweep_df" in st.session_state:
        st.subheader("0–40% Node-Kill Stress Test Summary")
        sdf = st.session_state["sweep_df"]
        fig_sweep = go.Figure()
        for proto_label, color, dash in [("PulseMesh", "#1B3B2B", "solid"), ("Standard RPL", "#C24D2C", "dash")]:
            sub = sdf[sdf["protocol"] == proto_label]
            fig_sweep.add_trace(
                go.Scatter(
                    x=sub["kill_pct"],
                    y=sub["final_mri"],
                    mode="lines+markers",
                    name=f"{proto_label} MRI",
                    line=dict(color=color, width=3, dash=dash),
                )
            )
        fig_sweep.update_layout(
            xaxis_title="Killed Nodes (%)",
            yaxis_title="Final MRI Score (0-100)",
            height=340,
            paper_bgcolor="#F7F4EF",
            plot_bgcolor="#FFFFFF",
        )
        st.plotly_chart(fig_sweep, use_container_width=True)
        st.dataframe(sdf, use_container_width=True)

with tab_map:
    col_opt1, col_opt2 = st.columns([1, 2])
    with col_opt1:
        view_proto = st.radio("Mesh View", ["PulseMesh", "Standard RPL"], horizontal=True)
    with col_opt2:
        show_standby = st.checkbox("Overlay Cached Standby Parent Links (PulseMesh)", value=True)

    target_res = pm_res if view_proto == "PulseMesh" else rpl_res
    st.plotly_chart(_plot_topology(target_res, show_standby=show_standby and view_proto == "PulseMesh"), use_container_width=True)

with tab_alerts:
    st.subheader("Live MRI Console Alerts (PulseMesh)")
    if pm_res.alerts:
        alerts_df = pd.DataFrame(pm_res.alerts)
        sev_filter = st.multiselect(
            "Severity Filter",
            options=["CRITICAL", "WARNING", "INFO"],
            default=["CRITICAL", "WARNING", "INFO"],
        )
        filtered = alerts_df[alerts_df["severity"].isin(sev_filter)]
        st.dataframe(filtered.iloc[::-1], use_container_width=True, height=400)
    else:
        st.info("No alerts emitted during this run.")

with tab_db:
    st.subheader("SQLite Telemetry State Store")
    store = SQLiteStateStore(cfg.sqlite_path)
    try:
        runs = store.fetch_recent_runs(limit=15)
        if runs:
            st.dataframe(pd.DataFrame(runs), use_container_width=True)
        else:
            st.info("No persisted runs yet. Enable 'Persist Telemetry to SQLite' and run a simulation.")
    finally:
        store.close()
