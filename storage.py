"""SQLite State Store for PulseMesh telemetry and live health alerts (Slide 2)."""

from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List, Optional


class SQLiteStateStore:
    """Persists simulation runs, per-tick telemetry, and health alerts in SQLite."""

    def __init__(self, db_path: str = "pulsemesh_telemetry.db") -> None:
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS simulation_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at REAL NOT NULL,
                protocol TEXT NOT NULL,
                scenario TEXT NOT NULL,
                num_sensors INTEGER NOT NULL,
                kill_pct REAL NOT NULL,
                final_mri REAL,
                avg_pdr REAL,
                final_lambda2 REAL
            );

            CREATE TABLE IF NOT EXISTS telemetry_ticks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                tick INTEGER NOT NULL,
                sim_time_s REAL NOT NULL,
                alive_nodes INTEGER NOT NULL,
                delivered_packets INTEGER NOT NULL,
                generated_packets INTEGER NOT NULL,
                buffered_packets INTEGER NOT NULL,
                control_packets INTEGER NOT NULL,
                pdr REAL NOT NULL,
                lambda2_raw REAL NOT NULL,
                lambda2_norm REAL NOT NULL,
                recovery_time_s REAL NOT NULL,
                mri_score REAL NOT NULL,
                avg_soc REAL NOT NULL,
                min_relay_soc REAL NOT NULL,
                gateway_hole_risk REAL NOT NULL,
                FOREIGN KEY (run_id) REFERENCES simulation_runs(run_id)
            );

            CREATE TABLE IF NOT EXISTS health_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                tick INTEGER NOT NULL,
                severity TEXT NOT NULL,
                alert_type TEXT NOT NULL,
                node_id INTEGER,
                message TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES simulation_runs(run_id)
            );
            """
        )
        self.conn.commit()

    def start_run(self, protocol: str, scenario: str, num_sensors: int, kill_pct: float) -> int:
        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT INTO simulation_runs (created_at, protocol, scenario, num_sensors, kill_pct)
            VALUES (?, ?, ?, ?, ?)
            """,
            (time.time(), protocol, scenario, num_sensors, kill_pct),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def log_tick(self, run_id: int, row: Dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO telemetry_ticks (
                run_id, tick, sim_time_s, alive_nodes, delivered_packets,
                generated_packets, buffered_packets, control_packets, pdr,
                lambda2_raw, lambda2_norm, recovery_time_s, mri_score,
                avg_soc, min_relay_soc, gateway_hole_risk
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                row["tick"],
                row["sim_time_s"],
                row["alive_nodes"],
                row["delivered_packets"],
                row["generated_packets"],
                row["buffered_packets"],
                row["control_packets"],
                row["pdr"],
                row["lambda2_raw"],
                row["lambda2_norm"],
                row["recovery_time_s"],
                row["mri_score"],
                row["avg_soc"],
                row["min_relay_soc"],
                row["gateway_hole_risk"],
            ),
        )
        self.conn.commit()

    def log_alert(
        self,
        run_id: int,
        tick: int,
        severity: str,
        alert_type: str,
        node_id: Optional[int],
        message: str,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO health_alerts (run_id, tick, severity, alert_type, node_id, message)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (run_id, tick, severity, alert_type, node_id, message),
        )
        self.conn.commit()

    def finish_run(self, run_id: int, final_mri: float, avg_pdr: float, final_lambda2: float) -> None:
        self.conn.execute(
            """
            UPDATE simulation_runs
            SET final_mri = ?, avg_pdr = ?, final_lambda2 = ?
            WHERE run_id = ?
            """,
            (final_mri, avg_pdr, final_lambda2, run_id),
        )
        self.conn.commit()

    def fetch_recent_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM simulation_runs ORDER BY run_id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def fetch_alerts(self, run_id: int, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM health_alerts WHERE run_id = ? ORDER BY id DESC LIMIT ?",
            (run_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        self.conn.close()
