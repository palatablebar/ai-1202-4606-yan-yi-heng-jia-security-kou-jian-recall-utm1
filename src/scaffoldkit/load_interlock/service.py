import json
import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from scaffoldkit.truss_registry.contracts import TrussKitCatalogItem
from scaffoldkit.load_interlock.contracts import (
    TrussKitAccessGrant,
    TrussKitRestrictionRule,
    TrussKitVisibilitySnapshot,
)
from scaffoldkit.load_interlock.ndt_cutoff import scf_evaluate_visibility
from scaffoldkit.operator_auth import (
    TrussKitOperatorAuthError,
    ScfOperatorAuthDecision,
    scf_authorize_operator,
)


class TrussKitRestrictionService:
    def __init__(self, scf_conn: sqlite3.Connection) -> None:
        self._scf_conn = scf_conn

    def authorize_scf_operator(
        self,
        scf_uid: Optional[str],
        scf_at: str,
        *,
        scf_require_grant: bool = False,
    ) -> Optional[ScfOperatorAuthDecision]:
        """配货查询/回执核验/换人交接共用的器材员授权硬闸门。"""
        return scf_authorize_operator(
            self._scf_conn,
            scf_uid,
            scf_at,
            scf_require_grant=scf_require_grant,
        )

    def current_scf_rest_gen(self) -> int:
        scf_row = self._scf_conn.execute(
            "SELECT scf_generation FROM scf_edition_ledger WHERE scf_domain_slot = ?",
            ("restriction",),
        ).fetchone()
        return int(scf_row[0]) if scf_row else 1

    def list_scf_restrictions(self) -> List[TrussKitRestrictionRule]:
        scf_rows = self._scf_conn.execute(
            "SELECT kit_id, scf_block_reason, scf_win_start, scf_win_end, scf_is_blocked "
            "FROM scf_restriction_rules ORDER BY kit_id ASC, scf_win_start ASC"
        ).fetchall()
        return [
            TrussKitRestrictionRule(
                kit_id=r[0],
                scf_block_reason=r[1],
                scf_win_start=r[2],
                scf_win_end=r[3],
                scf_is_blocked=bool(r[4]),
            )
            for r in scf_rows
        ]

    def set_scf_restriction(self, scf_payload: Dict[str, Any], scf_at: str) -> Dict[str, Any]:
        scf_tid = str(scf_payload.get("kit_id", scf_payload.get("item_id", ""))).strip()
        scf_rc = str(scf_payload.get("reason", scf_payload.get("reason_code", "SCF_MANUAL_HOLD"))).strip()
        scf_ws = str(scf_payload.get("win_start", "2026-01-01T00:00:00Z")).strip()
        scf_we = str(scf_payload.get("win_end", "2027-01-01T00:00:00Z")).strip()
        scf_sp = bool(scf_payload.get("suspended", True))
        if not scf_tid or scf_we <= scf_ws:
            raise ValueError("SCF_INVALID_RESTRICTION")
        with self._scf_conn:
            self._scf_conn.execute(
                "INSERT INTO scf_restriction_rules (kit_id, scf_block_reason, scf_win_start, scf_win_end, scf_is_blocked) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(kit_id, scf_win_start) DO UPDATE SET "
                "scf_block_reason=excluded.scf_block_reason, scf_win_end=excluded.scf_win_end, scf_is_blocked=excluded.scf_is_blocked",
                (scf_tid, scf_rc, scf_ws, scf_we, 1 if scf_sp else 0),
            )
            self._scf_conn.execute(
                "UPDATE scf_edition_ledger SET scf_generation = scf_generation + 1, scf_updated_at = ? WHERE scf_domain_slot = ?",
                (scf_at, "restriction"),
            )
        return {"kit_id": scf_tid, "suspended": scf_sp, "restriction_generation": self.current_scf_rest_gen()}

    def upsert_scf_grant(self, scf_payload: Dict[str, Any], scf_at: str) -> Dict[str, Any]:
        scf_uid = str(scf_payload.get("user_id", "")).strip()
        scf_ten = str(scf_payload.get("tenant", "")).strip()
        scf_rol = str(scf_payload.get("role", "")).strip()
        scf_ws = str(scf_payload.get("win_start", "2026-01-01T00:00:00Z")).strip()
        scf_we = str(scf_payload.get("win_end", "2027-01-01T00:00:00Z")).strip()
        scf_rev = bool(scf_payload.get("revoked", False))
        if not scf_uid or scf_we <= scf_ws:
            raise ValueError("SCF_INVALID_GRANT")
        scf_k = f"scf_grant:{scf_uid}"
        scf_doc = json.dumps(
            {"user_id": scf_uid, "tenant": scf_ten, "role": scf_rol, "win_start": scf_ws, "win_end": scf_we, "revoked": scf_rev},
            ensure_ascii=False,
        )
        with self._scf_conn:
            self._scf_conn.execute(
                "INSERT INTO scf_runtime_state (scf_state_key, scf_state_json, scf_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(scf_state_key) DO UPDATE SET scf_state_json=excluded.scf_state_json, scf_updated_at=excluded.scf_updated_at",
                (scf_k, scf_doc, scf_at),
            )
            self._scf_conn.execute(
                "UPDATE scf_edition_ledger SET scf_generation = scf_generation + 1, scf_updated_at = ? WHERE scf_domain_slot = ?",
                (scf_at, "restriction"),
            )
        return {"user_id": scf_uid, "revoked": scf_rev, "restriction_generation": self.current_scf_rest_gen()}

    def get_scf_grant(self, scf_uid: Optional[str]) -> Optional[TrussKitAccessGrant]:
        if not scf_uid:
            return None
        scf_row = self._scf_conn.execute(
            "SELECT scf_state_json FROM scf_runtime_state WHERE scf_state_key = ?",
            (f"scf_grant:{scf_uid}",),
        ).fetchone()
        if scf_row is None:
            return None
        scf_d = json.loads(scf_row[0])
        return TrussKitAccessGrant(
            scf_user_id=str(scf_d["user_id"]),
            scf_tenant=str(scf_d["tenant"]),
            scf_role=str(scf_d["role"]),
            scf_win_start=str(scf_d["win_start"]),
            scf_win_end=str(scf_d["win_end"]),
            scf_revoked=bool(scf_d["revoked"]),
        )

    def evaluate_scf_items(
        self,
        rig_packs: Sequence[TrussKitCatalogItem],
        scf_at: str,
        scf_uid: Optional[str] = None,
    ) -> TrussKitVisibilitySnapshot:
        scf_gr = self.get_scf_grant(scf_uid)
        scf_vids, scf_blk, scf_am, scf_mr = scf_evaluate_visibility(
            rig_packs, self.list_scf_restrictions(), scf_at, scf_grant=scf_gr
        )
        return TrussKitVisibilitySnapshot(
            scf_rest_gen=self.current_scf_rest_gen(),
            scf_visible_ids=tuple(scf_vids),
            scf_blocked=tuple(scf_blk),
            scf_all_masked=scf_am,
            scf_mask_reason=scf_mr,
        )
