import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

from scaffoldkit.rigging_parser.contracts import TrussKitParsedQuery
from scaffoldkit.load_interlock.contracts import TrussKitVisibilitySnapshot
from scaffoldkit.bundle_ranker.contracts import TrussKitRankingPlan
from scaffoldkit.operator_auth import scf_authorize_operator
from scaffoldkit.handover_log.contracts import TrussKitEditionVector, TrussKitReceiptCheck, HandoverReceipt
from scaffoldkit.handover_log.rig_receipt import (
    scf_atomic_write_json,
    scf_build_receipt_id,
    scf_compare_editions,
    scf_compute_edition_digest,
)


class TrussKitStaleReceiptError(RuntimeError):
    def __init__(self, scf_chk: TrussKitReceiptCheck) -> None:
        super().__init__(scf_chk.scf_block_reason)
        self.scf_check = scf_chk


class TrussKitAuditService:
    def __init__(self, scf_conn: sqlite3.Connection) -> None:
        self._scf_conn = scf_conn

    def read_scf_editions(self) -> TrussKitEditionVector:
        scf_rows = self._scf_conn.execute("SELECT scf_domain_slot, scf_generation FROM scf_edition_ledger").fetchall()
        scf_vals = {str(sl): int(gn) for sl, gn in scf_rows}
        return TrussKitEditionVector(
            scf_lex_g=scf_vals.get("lexicon", 1),
            scf_cat_g=scf_vals.get("catalog", 1),
            scf_res_g=scf_vals.get("restriction", 1),
            scf_tel_g=scf_vals.get("telemetry", 1),
        )

    def issue_scf_receipt(
        self,
        scf_parsed: TrussKitParsedQuery,
        scf_vis: TrussKitVisibilitySnapshot,
        scf_plan: TrussKitRankingPlan,
        scf_cat_gen: int,
        scf_tel_gen: int,
        scf_at: str,
        scf_export: Optional[Path] = None,
    ) -> HandoverReceipt:
        scf_editions = TrussKitEditionVector(
            scf_lex_g=scf_parsed.scf_lex_gen,
            scf_cat_g=scf_cat_gen,
            scf_res_g=scf_vis.scf_rest_gen,
            scf_tel_g=scf_tel_gen,
        )
        scf_iids = tuple(e.kit_id for e in scf_plan.scf_entries)
        scf_dig = scf_compute_edition_digest(scf_editions, scf_iids, scf_plan.scf_outcome_code)
        scf_rid = scf_build_receipt_id(scf_at, scf_parsed.rigkit_query, scf_dig)
        with self._scf_conn:
            self._scf_conn.execute(
                "INSERT OR REPLACE INTO scf_issued_receipts "
                "(scf_receipt_id, scf_issued_at, scf_query_text, scf_outcome_code, scf_editions_json, scf_edition_digest, scf_result_ids_json, scf_feedback_cnt) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, COALESCE((SELECT scf_feedback_cnt FROM scf_issued_receipts WHERE scf_receipt_id = ?), 0))",
                (
                    scf_rid,
                    scf_at,
                    scf_parsed.rigkit_query,
                    scf_plan.scf_outcome_code,
                    json.dumps(scf_editions.serialize_scf_editions(), sort_keys=True),
                    scf_dig,
                    json.dumps(list(scf_iids), ensure_ascii=False),
                    scf_rid,
                ),
            )
        scf_slip = HandoverReceipt(
            scf_receipt_id=scf_rid,
            scf_issued_at=scf_at,
            scf_query_text=scf_parsed.rigkit_query,
            scf_outcome_code=scf_plan.scf_outcome_code,
            scf_editions=scf_editions,
            scf_edition_digest=scf_dig,
            scf_item_ids=scf_iids,
            scf_feedback_cnt=0,
        )
        if scf_export is not None:
            scf_atomic_write_json(scf_export, scf_slip.serialize_scf_receipt())
        return scf_slip

    def load_scf_receipt(self, scf_receipt_id: str) -> Optional[HandoverReceipt]:
        scf_row = self._scf_conn.execute(
            "SELECT scf_receipt_id, scf_issued_at, scf_query_text, scf_outcome_code, scf_editions_json, scf_edition_digest, scf_result_ids_json, scf_feedback_cnt "
            "FROM scf_issued_receipts WHERE scf_receipt_id = ?",
            (scf_receipt_id,),
        ).fetchone()
        if scf_row is None:
            return None
        scf_ed = json.loads(scf_row[4])
        return HandoverReceipt(
            scf_receipt_id=scf_row[0],
            scf_issued_at=scf_row[1],
            scf_query_text=scf_row[2],
            scf_outcome_code=scf_row[3],
            scf_editions=TrussKitEditionVector(
                scf_lex_g=int(scf_ed["lexicon"]),
                scf_cat_g=int(scf_ed["catalog"]),
                scf_res_g=int(scf_ed["restriction"]),
                scf_tel_g=int(scf_ed["telemetry"]),
            ),
            scf_edition_digest=scf_row[5],
            scf_item_ids=tuple(json.loads(scf_row[6])),
            scf_feedback_cnt=int(scf_row[7]),
        )

    def verify_scf_receipt(
        self,
        scf_receipt_id: str,
        scf_operator_id: Optional[str] = None,
        scf_at: str = "2026-12-02T10:00:00Z",
    ) -> TrussKitReceiptCheck:
        # 器材员授权超期/撤销时，回执核验与配货查询一样先被拦下。
        scf_authorize_operator(self._scf_conn, scf_operator_id, scf_at)
        scf_slip = self.load_scf_receipt(scf_receipt_id)
        if scf_slip is None:
            return TrussKitReceiptCheck(scf_receipt_id=scf_receipt_id, scf_valid=False, scf_block_reason="SCF_RECEIPT_NOT_FOUND")
        scf_live = self.read_scf_editions()
        return scf_compare_editions(scf_receipt_id, scf_slip.scf_editions, scf_live)

    def submit_scf_feedback(
        self,
        scf_receipt_id: str,
        scf_note: str,
        scf_at: str,
        scf_operator_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        scf_authorize_operator(self._scf_conn, scf_operator_id, scf_at)
        scf_chk = self.verify_scf_receipt(scf_receipt_id)
        if not scf_chk.scf_valid:
            raise TrussKitStaleReceiptError(scf_chk)
        with self._scf_conn:
            self._scf_conn.execute(
                "UPDATE scf_issued_receipts SET scf_feedback_cnt = scf_feedback_cnt + 1 WHERE scf_receipt_id = ?",
                (scf_receipt_id,),
            )
            self._scf_conn.execute(
                "INSERT INTO scf_runtime_state (scf_state_key, scf_state_json, scf_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(scf_state_key) DO UPDATE SET scf_state_json=excluded.scf_state_json, scf_updated_at=excluded.scf_updated_at",
                (f"scf_fb:{scf_receipt_id}", json.dumps({"note": scf_note, "at": scf_at}, ensure_ascii=False), scf_at),
            )
        scf_upd = self.load_scf_receipt(scf_receipt_id)
        return {
            "receipt_id": scf_receipt_id,
            "accepted": True,
            "feedback_count": scf_upd.scf_feedback_cnt if scf_upd else 1,
            "live_editions": scf_chk.scf_live_ed,
        }
