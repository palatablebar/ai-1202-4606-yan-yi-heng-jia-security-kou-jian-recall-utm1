"""M8 配货单台账服务：不可覆盖出单、回读核验与撤权后的换人交接。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Mapping, Optional, Sequence

from scaffoldkit.operator_auth import scf_authorize_operator
from scaffoldkit.allocation_orders.contracts import (
    SCF_ORDER_STATUS_HANDED_OVER,
    SCF_ORDER_STATUS_IN_TRANSIT,
    TrussKitAllocationLine,
    TrussKitAllocationOrder,
    TrussKitHandoverEvent,
    TrussKitOrderAssessment,
)
from scaffoldkit.allocation_orders.order_book import (
    scf_build_handover_id,
    scf_build_order_id,
    scf_compute_order_digest,
    scf_rules_fingerprint,
    scf_build_order_assessment,
)


class TrussKitAllocationOrderNotFoundError(RuntimeError):
    def __init__(self, scf_order_id: str) -> None:
        super().__init__(f"SCF_ALLOCATION_ORDER_NOT_FOUND:{scf_order_id}")
        self.scf_order_id = scf_order_id


class TrussKitOrderNotTransferableError(RuntimeError):
    """旧单已无法证明必要配货条件，换人交接被拦截。"""

    def __init__(self, scf_assessment: TrussKitOrderAssessment) -> None:
        super().__init__(scf_assessment.scf_block_reason)
        self.scf_assessment = scf_assessment


class TrussKitAllocationOrderService:
    """配货单签发、追加式持久化、证据核验与交接事件台账。"""

    def __init__(self, scf_conn: sqlite3.Connection) -> None:
        self._scf_conn = scf_conn

    # ------------------------------------------------------------------ 出单
    def persist_scf_order(
        self,
        *,
        scf_at: str,
        scf_query_text: str,
        scf_stage: str,
        scf_truss_profile: str,
        scf_cap: int,
        scf_operator_id: str,
        scf_plan: Any,
        scf_parsed: Any,
        scf_visibility: Any,
        scf_receipt: Any,
        scf_cat_gen: int,
        scf_rig_packs: Sequence[Any],
        scf_quantities: Optional[Mapping[str, int]] = None,
        scf_note: str = "",
        scf_params: Optional[Mapping[str, Any]] = None,
        scf_penalty_map: Optional[Mapping[str, float]] = None,
    ) -> TrussKitAllocationOrder:
        """把召回排序计划固化为一张独立编号、不可覆盖的配货单。"""
        scf_qty_map = {str(k): int(v) for k, v in (scf_quantities or {}).items() if int(v) > 0}
        scf_item_map = {it.kit_id: it for it in scf_rig_packs}
        scf_editions = dict(scf_receipt.scf_editions.serialize_scf_editions())
        scf_editions["catalog"] = int(scf_cat_gen)
        scf_editions["restriction"] = int(scf_visibility.scf_rest_gen)

        scf_lines: List[TrussKitAllocationLine] = []
        scf_line_payload: List[Dict[str, Any]] = []
        for scf_rank, scf_entry in enumerate(scf_plan.scf_entries, start=1):
            scf_pack = scf_item_map.get(scf_entry.kit_id)
            scf_qty = max(1, scf_qty_map.get(scf_entry.kit_id, 1))
            scf_line = TrussKitAllocationLine(
                kit_id=scf_entry.kit_id,
                title=scf_entry.rigkit_title,
                truss_profile=scf_entry.truss_profile,
                spec_code=getattr(scf_pack, "rigkit_code", ""),
                quantity=scf_qty,
                rank=scf_rank,
                final_score=float(scf_entry.scf_score),
                penalty_adjustment=float(getattr(scf_entry, "scf_penalty_adjust", 0.0) or 0.0),
                decision_reason=scf_entry.scf_dec_reason,
                safe_load_kn=float(getattr(scf_pack, "safe_load_kn", 0.0) or 0.0),
                tags=tuple(getattr(scf_pack, "scf_tags", ()) or ()),
            )
            scf_lines.append(scf_line)
            scf_line_payload.append(scf_line.serialize_scf_line())

        scf_item_ids = tuple(ln.kit_id for ln in scf_lines)
        scf_rules = self._load_rule_dicts()
        scf_fp = scf_rules_fingerprint(scf_rules, list(scf_item_ids))
        scf_digest = scf_compute_order_digest(
            scf_query_text=scf_query_text,
            scf_at=scf_at,
            scf_stage=scf_stage,
            scf_truss_profile=scf_truss_profile,
            scf_cap=int(scf_cap),
            scf_operator_id=scf_operator_id,
            scf_editions=scf_editions,
            scf_receipt_id=scf_receipt.scf_receipt_id,
            scf_edition_digest=scf_receipt.scf_edition_digest,
            scf_lines=scf_line_payload,
        )
        scf_provenance = {
            "restriction_rules_fingerprint": scf_fp,
            "penalty_map_snapshot": {k: round(float(v), 6) for k, v in (scf_penalty_map or {}).items()},
            "quantities": scf_qty_map,
            "note": scf_note,
            "digest_verified": True,
            "receipt_edition_digest": scf_receipt.scf_edition_digest,
        }
        scf_params_doc = dict(scf_params or {})
        scf_params_doc.update(
            {
                "query": scf_query_text,
                "at": scf_at,
                "stage": scf_stage,
                "truss_profile": scf_truss_profile,
                "cap": int(scf_cap),
            }
        )

        # 序号与单号在事务内分配；UNIQUE 冲突时重试，保证并发并发出单不重号、不覆盖。
        scf_order: Optional[TrussKitAllocationOrder] = None
        for _scf_attempt in range(8):
            scf_row = self._scf_conn.execute(
                "SELECT COALESCE(MAX(scf_order_seq), 0) + 1 FROM scf_allocation_orders"
            ).fetchone()
            scf_seq = int(scf_row[0])
            scf_order_id = scf_build_order_id(scf_at, scf_seq)
            try:
                with self._scf_conn:
                    self._scf_conn.execute(
                        "INSERT INTO scf_allocation_orders "
                        "(scf_order_id, scf_order_seq, scf_stage, scf_truss_profile, scf_cap, "
                        "scf_query_text, scf_issued_at, scf_operator_id, scf_status, scf_receipt_id, "
                        "scf_edition_digest, scf_editions_json, scf_lines_json, scf_item_ids_json, "
                        "scf_order_digest, scf_params_json, scf_provenance_json, scf_assignee_id, "
                        "scf_handover_count, scf_created_at, scf_updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
                        (
                            scf_order_id,
                            scf_seq,
                            scf_stage,
                            scf_truss_profile,
                            int(scf_cap),
                            scf_query_text,
                            scf_at,
                            scf_operator_id,
                            SCF_ORDER_STATUS_IN_TRANSIT,
                            scf_receipt.scf_receipt_id,
                            scf_receipt.scf_edition_digest,
                            json.dumps(scf_editions, sort_keys=True, ensure_ascii=False),
                            json.dumps(scf_line_payload, ensure_ascii=False),
                            json.dumps(list(scf_item_ids), ensure_ascii=False),
                            scf_digest,
                            json.dumps(scf_params_doc, sort_keys=True, ensure_ascii=False),
                            json.dumps(scf_provenance, sort_keys=True, ensure_ascii=False),
                            "",
                            scf_at,
                            scf_at,
                        ),
                    )
                scf_order = TrussKitAllocationOrder(
                    scf_order_id=scf_order_id,
                    scf_order_seq=scf_seq,
                    scf_stage=scf_stage,
                    scf_truss_profile=scf_truss_profile,
                    scf_cap=int(scf_cap),
                    scf_query_text=scf_query_text,
                    scf_issued_at=scf_at,
                    scf_operator_id=scf_operator_id,
                    scf_status=SCF_ORDER_STATUS_IN_TRANSIT,
                    scf_receipt_id=scf_receipt.scf_receipt_id,
                    scf_edition_digest=scf_receipt.scf_edition_digest,
                    scf_editions=scf_editions,
                    scf_lines=tuple(scf_lines),
                    scf_item_ids=scf_item_ids,
                    scf_order_digest=scf_digest,
                    scf_params=scf_params_doc,
                    scf_provenance=scf_provenance,
                    scf_assignee_id="",
                    scf_handover_count=0,
                    scf_created_at=scf_at,
                    scf_updated_at=scf_at,
                )
                break
            except sqlite3.IntegrityError:
                continue
        if scf_order is None:
            raise RuntimeError("SCF_ORDER_NUMBER_ALLOCATION_FAILED")
        return scf_order

    # ------------------------------------------------------------------ 回读
    def load_scf_order(self, scf_order_id: str) -> Optional[TrussKitAllocationOrder]:
        scf_row = self._scf_conn.execute(
            "SELECT scf_order_id, scf_order_seq, scf_stage, scf_truss_profile, scf_cap, "
            "scf_query_text, scf_issued_at, scf_operator_id, scf_status, scf_receipt_id, "
            "scf_edition_digest, scf_editions_json, scf_lines_json, scf_item_ids_json, "
            "scf_order_digest, scf_params_json, scf_provenance_json, scf_assignee_id, "
            "scf_handover_count, scf_created_at, scf_updated_at "
            "FROM scf_allocation_orders WHERE scf_order_id = ?",
            (scf_order_id,),
        ).fetchone()
        if scf_row is None:
            return None
        return self._hydrate_order(scf_row)

    def list_scf_orders(
        self,
        *,
        scf_stage: str = "",
        scf_truss_profile: str = "",
        scf_operator_id: str = "",
        scf_status: str = "",
        scf_limit: int = 100,
    ) -> List[TrussKitAllocationOrder]:
        scf_where = []
        scf_args: List[Any] = []
        if scf_stage:
            scf_where.append("scf_stage = ?")
            scf_args.append(scf_stage)
        if scf_truss_profile:
            scf_where.append("scf_truss_profile = ?")
            scf_args.append(scf_truss_profile)
        if scf_operator_id:
            scf_where.append("(scf_operator_id = ? OR scf_assignee_id = ?)")
            scf_args.extend([scf_operator_id, scf_operator_id])
        if scf_status:
            scf_where.append("scf_status = ?")
            scf_args.append(scf_status)
        scf_sql = (
            "SELECT scf_order_id, scf_order_seq, scf_stage, scf_truss_profile, scf_cap, "
            "scf_query_text, scf_issued_at, scf_operator_id, scf_status, scf_receipt_id, "
            "scf_edition_digest, scf_editions_json, scf_lines_json, scf_item_ids_json, "
            "scf_order_digest, scf_params_json, scf_provenance_json, scf_assignee_id, "
            "scf_handover_count, scf_created_at, scf_updated_at "
            "FROM scf_allocation_orders"
        )
        if scf_where:
            scf_sql += " WHERE " + " AND ".join(scf_where)
        scf_sql += " ORDER BY scf_order_seq DESC LIMIT ?"
        scf_args.append(max(1, min(500, int(scf_limit))))
        return [self._hydrate_order(r) for r in self._scf_conn.execute(scf_sql, scf_args).fetchall()]

    def list_handover_events(self, scf_order_id: str) -> List[TrussKitHandoverEvent]:
        scf_rows = self._scf_conn.execute(
            "SELECT scf_handover_id, scf_order_id, scf_from_operator_id, scf_to_operator_id, "
            "scf_handed_at, scf_note, scf_decision_json, scf_created_at "
            "FROM scf_order_handover_events WHERE scf_order_id = ? ORDER BY scf_created_at ASC",
            (scf_order_id,),
        ).fetchall()
        events: List[TrussKitHandoverEvent] = []
        for r in scf_rows:
            scf_dec_doc = json.loads(r[6])
            assessment = TrussKitOrderAssessment(
                scf_order_id=r[1],
                scf_at=r[4],
                scf_valid=bool(scf_dec_doc.get("valid")),
                scf_transferable=bool(scf_dec_doc.get("transferable")),
                scf_block_reason=str(scf_dec_doc.get("block_reason", "")),
                scf_bound_editions=dict(scf_dec_doc.get("bound_editions", {})),
                scf_live_editions=dict(scf_dec_doc.get("live_editions", {})),
                scf_drifted_slots=tuple(scf_dec_doc.get("drifted_slots", [])),
            )
            events.append(
                TrussKitHandoverEvent(
                    scf_handover_id=r[0],
                    scf_order_id=r[1],
                    scf_from_operator_id=r[2],
                    scf_to_operator_id=r[3],
                    scf_handed_at=r[4],
                    scf_note=r[5] or "",
                    scf_decision=assessment,
                    scf_created_at=r[7],
                )
            )
        return events

    # ------------------------------------------------------------------ 核验
    def assess_scf_order(
        self,
        scf_order: TrussKitAllocationOrder,
        scf_at: Optional[str] = None,
    ) -> TrussKitOrderAssessment:
        scf_check_at = scf_at or scf_order.scf_issued_at
        # 重算摘要，验证持久化内容未被篡改/覆盖。
        scf_recomputed = scf_compute_order_digest(
            scf_query_text=scf_order.scf_query_text,
            scf_at=scf_order.scf_issued_at,
            scf_stage=scf_order.scf_stage,
            scf_truss_profile=scf_order.scf_truss_profile,
            scf_cap=scf_order.scf_cap,
            scf_operator_id=scf_order.scf_operator_id,
            scf_editions=scf_order.scf_editions,
            scf_receipt_id=scf_order.scf_receipt_id,
            scf_edition_digest=scf_order.scf_edition_digest,
            scf_lines=[ln.serialize_scf_line() for ln in scf_order.scf_lines],
        )
        scf_order.scf_provenance["digest_verified"] = scf_recomputed == scf_order.scf_order_digest

        scf_items = self._load_item_dicts()
        scf_rules = self._load_rule_dicts()
        scf_live_editions = self._load_edition_map()
        scf_receipt_editions = self._load_receipt_editions(scf_order.scf_receipt_id)
        return scf_build_order_assessment(
            scf_order,
            scf_at=scf_check_at,
            scf_items_by_id=scf_items,
            scf_rules=scf_rules,
            scf_live_editions=scf_live_editions,
            scf_receipt_editions=scf_receipt_editions,
            scf_stored_rules_fingerprint=str(scf_order.scf_provenance.get("restriction_rules_fingerprint", "")),
        )

    def verify_scf_order(
        self,
        scf_order_id: str,
        scf_at: Optional[str] = None,
    ) -> TrussKitOrderAssessment:
        scf_order = self.load_scf_order(scf_order_id)
        if scf_order is None:
            raise TrussKitAllocationOrderNotFoundError(scf_order_id)
        return self.assess_scf_order(scf_order, scf_at)

    # ------------------------------------------------------------------ 交接
    def handover_scf_order(
        self,
        scf_order_id: str,
        scf_to_operator_id: str,
        scf_at: str,
        scf_note: str = "",
        scf_from_operator_id: str = "",
    ) -> Dict[str, Any]:
        """把在途配货单交接给新器材员；旧单证据条件不成立则拒绝且不写事件。"""
        scf_to = (scf_to_operator_id or "").strip()
        if not scf_to:
            raise ValueError("SCF_HANDOVER_TARGET_OPERATOR_REQUIRED")
        # 接收人必须持有效授权（超期/撤销/无凭据一律 403）。
        scf_authorize_operator(self._scf_conn, scf_to, scf_at, scf_require_grant=True)

        scf_order = self.load_scf_order(scf_order_id)
        if scf_order is None:
            raise TrussKitAllocationOrderNotFoundError(scf_order_id)

        scf_assessment = self.assess_scf_order(scf_order, scf_at)
        if not scf_assessment.scf_transferable:
            raise TrussKitOrderNotTransferableError(scf_assessment)

        scf_from = scf_from_operator_id or scf_order.scf_assignee_id or scf_order.scf_operator_id
        scf_event_id = scf_build_handover_id(scf_order_id, scf_to, scf_at)
        scf_decision_doc = scf_assessment.serialize_scf_assessment()
        with self._scf_conn:
            self._scf_conn.execute(
                "INSERT INTO scf_order_handover_events "
                "(scf_handover_id, scf_order_id, scf_from_operator_id, scf_to_operator_id, "
                "scf_handed_at, scf_note, scf_decision_json, scf_created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    scf_event_id,
                    scf_order_id,
                    scf_from,
                    scf_to,
                    scf_at,
                    scf_note,
                    json.dumps(scf_decision_doc, sort_keys=True, ensure_ascii=False),
                    scf_at,
                ),
            )
            self._scf_conn.execute(
                "UPDATE scf_allocation_orders SET scf_assignee_id = ?, scf_handover_count = "
                "scf_handover_count + 1, scf_status = ?, scf_updated_at = ? WHERE scf_order_id = ?",
                (scf_to, SCF_ORDER_STATUS_HANDED_OVER, scf_at, scf_order_id),
            )
        scf_reloaded = self.load_scf_order(scf_order_id)
        scf_event = TrussKitHandoverEvent(
            scf_handover_id=scf_event_id,
            scf_order_id=scf_order_id,
            scf_from_operator_id=scf_from,
            scf_to_operator_id=scf_to,
            scf_handed_at=scf_at,
            scf_note=scf_note,
            scf_decision=scf_assessment,
            scf_created_at=scf_at,
        )
        return {"event": scf_event, "order": scf_reloaded or scf_order, "assessment": scf_assessment}

    # ------------------------------------------------------------------ 内部
    def _hydrate_order(self, scf_row: sqlite3.Row | tuple) -> TrussKitAllocationOrder:
        scf_editions = json.loads(scf_row[11])
        scf_lines_raw = json.loads(scf_row[12])
        scf_lines = tuple(
            TrussKitAllocationLine(
                kit_id=str(ln["kit_id"]),
                title=str(ln.get("title", "")),
                truss_profile=str(ln.get("truss_profile", "")),
                spec_code=str(ln.get("spec_code", "")),
                quantity=int(ln.get("quantity", 1) or 1),
                rank=int(ln.get("rank", 0) or 0),
                final_score=float(ln.get("final_score", 0.0) or 0.0),
                penalty_adjustment=float(ln.get("penalty_adjustment", 0.0) or 0.0),
                decision_reason=str(ln.get("decision_reason", "")),
                safe_load_kn=float(ln.get("safe_load_kn", 0.0) or 0.0),
                tags=tuple(ln.get("tags", ()) or ()),
            )
            for ln in scf_lines_raw
        )
        return TrussKitAllocationOrder(
            scf_order_id=str(scf_row[0]),
            scf_order_seq=int(scf_row[1]),
            scf_stage=str(scf_row[2] or ""),
            scf_truss_profile=str(scf_row[3] or ""),
            scf_cap=int(scf_row[4]),
            scf_query_text=str(scf_row[5]),
            scf_issued_at=str(scf_row[6]),
            scf_operator_id=str(scf_row[7] or ""),
            scf_status=str(scf_row[8]),
            scf_receipt_id=str(scf_row[9] or ""),
            scf_edition_digest=str(scf_row[10] or ""),
            scf_editions={str(k): int(v) for k, v in scf_editions.items()},
            scf_lines=scf_lines,
            scf_item_ids=tuple(json.loads(scf_row[13])),
            scf_order_digest=str(scf_row[14]),
            scf_params=json.loads(scf_row[15] or "{}"),
            scf_provenance=json.loads(scf_row[16] or "{}"),
            scf_assignee_id=str(scf_row[17] or ""),
            scf_handover_count=int(scf_row[18]),
            scf_created_at=str(scf_row[19] or ""),
            scf_updated_at=str(scf_row[20] or ""),
        )

    def _load_edition_map(self) -> Dict[str, int]:
        scf_rows = self._scf_conn.execute(
            "SELECT scf_domain_slot, scf_generation FROM scf_edition_ledger"
        ).fetchall()
        return {str(sl): int(gn) for sl, gn in scf_rows}

    def _load_receipt_editions(self, scf_receipt_id: str) -> Dict[str, int]:
        if not scf_receipt_id:
            return {}
        scf_row = self._scf_conn.execute(
            "SELECT scf_editions_json FROM scf_issued_receipts WHERE scf_receipt_id = ?",
            (scf_receipt_id,),
        ).fetchone()
        if scf_row is None:
            return {}
        scf_doc = json.loads(scf_row[0])
        return {str(k): int(v) for k, v in scf_doc.items()}

    def _load_item_dicts(self) -> Dict[str, Dict[str, Any]]:
        scf_rows = self._scf_conn.execute(
            "SELECT kit_id, scf_win_start, scf_win_end FROM scf_active_rigkits"
        ).fetchall()
        return {
            str(r[0]): {"kit_id": str(r[0]), "scf_win_start": str(r[1]), "scf_win_end": str(r[2])}
            for r in scf_rows
        }

    def _load_rule_dicts(self) -> List[Dict[str, Any]]:
        scf_rows = self._scf_conn.execute(
            "SELECT kit_id, scf_block_reason, scf_win_start, scf_win_end, scf_is_blocked "
            "FROM scf_restriction_rules"
        ).fetchall()
        return [
            {
                "kit_id": str(r[0]),
                "scf_block_reason": str(r[1]),
                "scf_win_start": str(r[2]),
                "scf_win_end": str(r[3]),
                "scf_is_blocked": bool(r[4]),
            }
            for r in scf_rows
        ]
