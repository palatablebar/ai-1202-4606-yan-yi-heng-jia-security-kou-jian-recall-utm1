"""演艺桁架安全扣件召回 SQLite WAL 持久化存储层。"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Dict, Optional, Tuple

DEFAULT_SCF_DB_REL = Path("data/scaffoldkit_ledger.sqlite3")
SCF_EDITION_SLOTS: Tuple[str, ...] = ("lexicon", "catalog", "restriction", "telemetry")


def resolve_scf_db_path(explicit_path: Optional[str] = None) -> Path:
    """按参数与环境变量 SCAFFOLDKIT_DB_PATH 解析 SQLite 数据库文件路径。"""
    raw_path = explicit_path or os.environ.get("SCAFFOLDKIT_DB_PATH", "").strip()
    if raw_path:
        return Path(raw_path).expanduser()
    return DEFAULT_SCF_DB_REL


def _build_scf_schema_statements() -> Tuple[str, ...]:
    """构造演艺桁架安全扣件召回所需的 9 张业务与版本台账表 DDL。"""
    return (
        """
        CREATE TABLE IF NOT EXISTS scf_edition_ledger (
            scf_domain_slot TEXT PRIMARY KEY,
            scf_generation INTEGER NOT NULL,
            scf_updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scf_lexicon_rules (
            scf_rule_id TEXT PRIMARY KEY,
            scf_alias_src TEXT NOT NULL,
            scf_canon_dst TEXT NOT NULL,
            scf_rule_prio INTEGER NOT NULL,
            scf_equiv_grp TEXT NOT NULL,
            scf_eff_start TEXT NOT NULL,
            scf_eff_end TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scf_active_rigkits (
            kit_id TEXT PRIMARY KEY,
            rigkit_title TEXT NOT NULL,
            truss_profile TEXT NOT NULL,
            rigkit_code TEXT NOT NULL,
            rigkit_tags_json TEXT NOT NULL,
            safe_load_kn REAL NOT NULL,
            scf_base_score REAL NOT NULL,
            rigkit_exp_pos INTEGER NOT NULL,
            rigkit_is_new INTEGER NOT NULL,
            scf_win_start TEXT NOT NULL,
            scf_win_end TEXT NOT NULL,
            rigkit_meta_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scf_staged_rigkits (
            scf_batch_id TEXT NOT NULL,
            kit_id TEXT NOT NULL,
            scf_snapshot_json TEXT NOT NULL,
            scf_updated_at TEXT NOT NULL,
            PRIMARY KEY (scf_batch_id, kit_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scf_catalog_snapshots (
            scf_generation INTEGER PRIMARY KEY,
            scf_source_action TEXT NOT NULL,
            scf_updated_at TEXT NOT NULL,
            scf_snapshot_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scf_restriction_rules (
            kit_id TEXT NOT NULL,
            scf_block_reason TEXT NOT NULL,
            scf_win_start TEXT NOT NULL,
            scf_win_end TEXT NOT NULL,
            scf_is_blocked INTEGER NOT NULL,
            PRIMARY KEY (kit_id, scf_win_start)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scf_telemetry_feed (
            kit_id TEXT NOT NULL,
            scf_obs_val REAL NOT NULL,
            scf_obs_unit TEXT NOT NULL,
            scf_schema_ver TEXT NOT NULL,
            scf_sampled_at TEXT NOT NULL,
            scf_arrived_at TEXT NOT NULL,
            scf_exp_arm TEXT NOT NULL,
            scf_arm_impr INTEGER NOT NULL,
            scf_arm_fail INTEGER NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scf_issued_receipts (
            scf_receipt_id TEXT PRIMARY KEY,
            scf_issued_at TEXT NOT NULL,
            scf_query_text TEXT NOT NULL,
            scf_outcome_code TEXT NOT NULL,
            scf_editions_json TEXT NOT NULL,
            scf_edition_digest TEXT NOT NULL,
            scf_result_ids_json TEXT NOT NULL,
            scf_feedback_cnt INTEGER NOT NULL DEFAULT 0
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scf_runtime_state (
            scf_state_key TEXT PRIMARY KEY,
            scf_state_json TEXT NOT NULL,
            scf_updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scf_allocation_orders (
            scf_order_id TEXT PRIMARY KEY,
            scf_order_seq INTEGER NOT NULL UNIQUE,
            scf_stage TEXT NOT NULL DEFAULT '',
            scf_truss_profile TEXT NOT NULL DEFAULT '',
            scf_cap INTEGER NOT NULL,
            scf_query_text TEXT NOT NULL,
            scf_issued_at TEXT NOT NULL,
            scf_operator_id TEXT NOT NULL DEFAULT '',
            scf_status TEXT NOT NULL,
            scf_receipt_id TEXT NOT NULL DEFAULT '',
            scf_edition_digest TEXT NOT NULL DEFAULT '',
            scf_editions_json TEXT NOT NULL DEFAULT '{}',
            scf_lines_json TEXT NOT NULL,
            scf_item_ids_json TEXT NOT NULL,
            scf_order_digest TEXT NOT NULL,
            scf_params_json TEXT NOT NULL DEFAULT '{}',
            scf_provenance_json TEXT NOT NULL DEFAULT '{}',
            scf_assignee_id TEXT NOT NULL DEFAULT '',
            scf_handover_count INTEGER NOT NULL DEFAULT 0,
            scf_created_at TEXT NOT NULL,
            scf_updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scf_order_handover_events (
            scf_handover_id TEXT PRIMARY KEY,
            scf_order_id TEXT NOT NULL,
            scf_from_operator_id TEXT NOT NULL DEFAULT '',
            scf_to_operator_id TEXT NOT NULL,
            scf_handed_at TEXT NOT NULL,
            scf_note TEXT NOT NULL DEFAULT '',
            scf_decision_json TEXT NOT NULL,
            scf_created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scf_kit_penalties (
            scf_penalty_id TEXT PRIMARY KEY,
            scf_event_key TEXT NOT NULL UNIQUE,
            kit_id TEXT NOT NULL,
            scf_receipt_id TEXT NOT NULL,
            scf_report_kind TEXT NOT NULL,
            scf_penalty_points REAL NOT NULL DEFAULT 1.0,
            scf_reason TEXT NOT NULL DEFAULT '',
            scf_reported_at TEXT NOT NULL,
            scf_created_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_scf_tel_item ON scf_telemetry_feed (kit_id, scf_sampled_at)",
        "CREATE INDEX IF NOT EXISTS idx_scf_rest_item ON scf_restriction_rules (kit_id, scf_is_blocked)",
        "CREATE INDEX IF NOT EXISTS idx_scf_order_profile ON scf_allocation_orders (scf_truss_profile, scf_issued_at)",
        "CREATE INDEX IF NOT EXISTS idx_scf_order_operator ON scf_allocation_orders (scf_operator_id, scf_assignee_id)",
        "CREATE INDEX IF NOT EXISTS idx_scf_handover_order ON scf_order_handover_events (scf_order_id)",
        "CREATE INDEX IF NOT EXISTS idx_scf_penalty_kit ON scf_kit_penalties (kit_id)",
    )


class StageRigLedger:
    """管理演艺桁架安全扣件召回的 SQLite WAL 连接、表结构初始化与状态统计。"""

    def __init__(self, db_path: Path) -> None:
        self.scf_db_path = Path(db_path)
        self.scf_db_path.parent.mkdir(parents=True, exist_ok=True)
        self._scf_conn: sqlite3.Connection = sqlite3.connect(
            str(self.scf_db_path),
            check_same_thread=False,
            timeout=15.0,
        )
        self._scf_conn.execute("PRAGMA journal_mode=WAL")
        self._scf_conn.execute("PRAGMA synchronous=NORMAL")
        self._scf_conn.execute("PRAGMA foreign_keys=ON")
        self._scf_conn.execute("PRAGMA busy_timeout=5000")
        self.initialize_scf_schema()

    @property
    def connection(self) -> sqlite3.Connection:
        return self._scf_conn

    def initialize_scf_schema(self, init_at: str = "2026-12-01T00:00:00Z") -> None:
        with self._scf_conn:
            for ddl_sql in _build_scf_schema_statements():
                self._scf_conn.execute(ddl_sql)
            for slot_name in SCF_EDITION_SLOTS:
                self._scf_conn.execute(
                    "INSERT OR IGNORE INTO scf_edition_ledger (scf_domain_slot, scf_generation, scf_updated_at) VALUES (?, ?, ?)",
                    (slot_name, 1, init_at),
                )

    def fetch_scf_counts(self) -> Dict[str, int]:
        """返回关键表当前记录数，用于健康检查与运维巡检。"""
        table_map = {
            "lexicon_rules": "scf_lexicon_rules",
            "rigkits": "scf_active_rigkits",
            "staged_rows": "scf_staged_rigkits",
            "snapshots": "scf_catalog_snapshots",
            "restrictions": "scf_restriction_rules",
            "telemetry_points": "scf_telemetry_feed",
            "receipts": "scf_issued_receipts",
            "allocation_orders": "scf_allocation_orders",
            "handover_events": "scf_order_handover_events",
            "kit_penalties": "scf_kit_penalties",
        }
        counts: Dict[str, int] = {}
        for label, tbl_name in table_map.items():
            row = self._scf_conn.execute(f"SELECT COUNT(1) FROM {tbl_name}").fetchone()
            counts[label] = int(row[0]) if row else 0
        return counts

    def read_scf_journal_mode(self) -> str:
        row = self._scf_conn.execute("PRAGMA journal_mode").fetchone()
        return str(row[0]).lower() if row else "unknown"

    def close(self) -> None:
        if self._scf_conn is not None:
            self._scf_conn.close()
