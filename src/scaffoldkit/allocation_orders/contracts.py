"""M8 配货单（allocation order）领域契约：配货单行、配货单、交接事件与证据评估。

配货单是从既有扣件召回链路（M1-M7）产出的、可核验的舞台调拨凭证：
- 单号服务端单调签发，不同桁架断面/配货上限即使选中同批扣件也分别编号；
- 单据内容只追加、不覆盖，交接只追加事件并更新当前持有人；
- 交接时逐条件复核旧单仍能证明的配货条件（摘要完整性、目录存续、
  有效窗口、禁售/探伤约束、禁售规则指纹与四维世代绑定）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Tuple

#: 配货单生命周期状态
SCF_ORDER_STATUS_ISSUED = "ISSUED"
SCF_ORDER_STATUS_IN_TRANSIT = "IN_TRANSIT"
SCF_ORDER_STATUS_HANDED_OVER = "HANDED_OVER"
SCF_ORDER_STATUS_CLOSED = "CLOSED"
SCF_ORDER_STATUS_CANCELLED = "CANCELLED"

#: 交接事件结果
SCF_HANDOVER_TRANSFERRED = "TRANSFERRED"

#: 退货/故障报告类别
SCF_REPORT_RETURN = "return"
SCF_REPORT_FAULT = "fault"
SCF_REPORT_RETURN_FAULT = "return_fault"

#: 每个去重后的退货/故障事件对单件扣件的排序降权分值
SCF_FAULT_PENALTY_POINTS = 1.0


@dataclass(frozen=True)
class TrussKitAllocationLine:
    """配货单中的一行扣件批次（含签发时排序分与故障降权调整）。"""

    kit_id: str
    title: str
    truss_profile: str
    spec_code: str = ""
    quantity: int = 1
    rank: int = 0
    final_score: float = 0.0
    penalty_adjustment: float = 0.0
    decision_reason: str = ""
    safe_load_kn: float = 0.0
    tags: Tuple[str, ...] = field(default_factory=tuple)

    def serialize_scf_line(self) -> Dict[str, Any]:
        return {
            "kit_id": self.kit_id,
            "title": self.title,
            "truss_profile": self.truss_profile,
            "spec_code": self.spec_code,
            "quantity": int(self.quantity),
            "rank": int(self.rank),
            "final_score": round(float(self.final_score), 6),
            "penalty_adjustment": round(float(self.penalty_adjustment), 6),
            "decision_reason": self.decision_reason,
            "safe_load_kn": float(self.safe_load_kn),
            "tags": list(self.tags),
        }


@dataclass(frozen=True)
class TrussKitAllocationOrder:
    """一张不可覆盖的舞台配货单及其签发证据快照。"""

    scf_order_id: str
    scf_order_seq: int
    scf_stage: str
    scf_truss_profile: str
    scf_cap: int
    scf_query_text: str
    scf_issued_at: str
    scf_operator_id: str
    scf_status: str
    scf_receipt_id: str
    scf_edition_digest: str
    scf_editions: Dict[str, int]
    scf_lines: Tuple[TrussKitAllocationLine, ...]
    scf_item_ids: Tuple[str, ...]
    scf_order_digest: str
    scf_params: Dict[str, Any] = field(default_factory=dict)
    scf_provenance: Dict[str, Any] = field(default_factory=dict)
    scf_assignee_id: str = ""
    scf_handover_count: int = 0
    scf_created_at: str = ""
    scf_updated_at: str = ""

    def serialize_scf_order(self) -> Dict[str, Any]:
        lines = [ln.serialize_scf_line() for ln in self.scf_lines]
        holder = self.scf_assignee_id or self.scf_operator_id
        return {
            # 规范字段
            "id": self.scf_order_id,
            "order_id": self.scf_order_id,
            "allocation_order_id": self.scf_order_id,
            "allocation_order_no": self.scf_order_id,
            "picking_order_id": self.scf_order_id,
            "dispatch_order_id": self.scf_order_id,
            "document_no": self.scf_order_id,
            "order_no": self.scf_order_id,
            "order_number": self.scf_order_id,
            "po_number": self.scf_order_id,
            "order_seq": int(self.scf_order_seq),
            "stage": self.scf_stage,
            "stage_id": self.scf_stage,
            "truss_profile": self.scf_truss_profile,
            "profile": self.scf_truss_profile,
            "zone": self.scf_truss_profile,
            "cap": int(self.scf_cap),
            "allocation_cap": int(self.scf_cap),
            "limit": int(self.scf_cap),
            "query_text": self.scf_query_text,
            "issued_at": self.scf_issued_at,
            "created_at": self.scf_created_at or self.scf_issued_at,
            "updated_at": self.scf_updated_at or self.scf_issued_at,
            "operator_id": self.scf_operator_id,
            "issued_by": self.scf_operator_id,
            "status": self.scf_status,
            "order_state": self.scf_status,
            "lifecycle_status": self.scf_status,
            "in_transit": self.scf_status in (
                SCF_ORDER_STATUS_ISSUED,
                SCF_ORDER_STATUS_IN_TRANSIT,
                SCF_ORDER_STATUS_HANDED_OVER,
            ),
            "receipt_id": self.scf_receipt_id,
            "edition_digest": self.scf_edition_digest,
            "editions": dict(self.scf_editions),
            "order_digest": self.scf_order_digest,
            "lines": lines,
            "items": lines,
            "picking_lines": lines,
            "item_ids": list(self.scf_item_ids),
            "line_count": len(self.scf_lines),
            "total_quantity": sum(int(ln.quantity) for ln in self.scf_lines),
            "params": dict(self.scf_params),
            "provenance": dict(self.scf_provenance),
            "assignee_id": self.scf_assignee_id,
            "current_holder_id": holder,
            "holder_id": holder,
            "handover_count": int(self.scf_handover_count),
            "handover_state": "HANDED_OVER" if self.scf_handover_count > 0 else "PENDING_HANDOVER",
        }


@dataclass(frozen=True)
class ScfConditionCheck:
    """旧单在交接/核验时点仍能证明的单项配货条件。"""

    scf_code: str
    scf_label: str
    scf_held: bool
    scf_detail: str = ""

    def serialize_scf_check(self) -> Dict[str, Any]:
        return {
            "code": self.scf_code,
            "condition": self.scf_code,
            "label": self.scf_label,
            "held": bool(self.scf_held),
            "valid": bool(self.scf_held),
            "detail": self.scf_detail,
        }


@dataclass(frozen=True)
class TrussKitOrderAssessment:
    """配货单可核验性与换人交接证据评估结果。"""

    scf_order_id: str
    scf_at: str
    scf_valid: bool
    scf_transferable: bool
    scf_block_reason: str
    scf_conditions: Tuple[ScfConditionCheck, ...] = field(default_factory=tuple)
    scf_bound_editions: Dict[str, int] = field(default_factory=dict)
    scf_live_editions: Dict[str, int] = field(default_factory=dict)
    scf_drifted_slots: Tuple[str, ...] = field(default_factory=tuple)

    def serialize_scf_assessment(self) -> Dict[str, Any]:
        checks = [c.serialize_scf_check() for c in self.scf_conditions]
        proven = [
            {"code": c.scf_code, "label": c.scf_label, "detail": c.scf_detail}
            for c in self.scf_conditions
            if c.scf_held
        ]
        return {
            "order_id": self.scf_order_id,
            "checked_at": self.scf_at,
            "valid": self.scf_valid,
            "transferable": self.scf_transferable,
            "block_reason": self.scf_block_reason,
            "reason_code": self.scf_block_reason,
            "conditions": checks,
            "proven_conditions": proven,
            "bound_editions": dict(self.scf_bound_editions),
            "live_editions": dict(self.scf_live_editions),
            "drifted_slots": list(self.scf_drifted_slots),
        }


@dataclass(frozen=True)
class TrussKitHandoverEvent:
    """一次换人交接的不可变事件记录。"""

    scf_handover_id: str
    scf_order_id: str
    scf_from_operator_id: str
    scf_to_operator_id: str
    scf_handed_at: str
    scf_note: str
    scf_decision: TrussKitOrderAssessment
    scf_created_at: str

    def serialize_scf_event(self) -> Dict[str, Any]:
        return {
            "handover_id": self.scf_handover_id,
            "handover_no": self.scf_handover_id,
            "transfer_id": self.scf_handover_id,
            "event_id": self.scf_handover_id,
            "order_id": self.scf_order_id,
            "from_operator_id": self.scf_from_operator_id,
            "previous_holder_id": self.scf_from_operator_id,
            "to_operator_id": self.scf_to_operator_id,
            "new_holder_id": self.scf_to_operator_id,
            "operator_id": self.scf_to_operator_id,
            "handed_at": self.scf_handed_at,
            "at": self.scf_handed_at,
            "note": self.scf_note,
            "result": SCF_HANDOVER_TRANSFERRED,
            "decision": self.scf_decision.serialize_scf_assessment(),
            "assessment": self.scf_decision.serialize_scf_assessment(),
            "created_at": self.scf_created_at,
        }


@dataclass(frozen=True)
class TrussKitPenaltyRecord:
    """一条去重后的退货/故障降权记录。"""

    scf_penalty_id: str
    scf_event_key: str
    kit_id: str
    scf_receipt_id: str
    scf_report_kind: str
    scf_penalty_points: float
    scf_reason: str
    scf_reported_at: str

    def serialize_scf_penalty(self) -> Dict[str, Any]:
        return {
            "penalty_id": self.scf_penalty_id,
            "event_key": self.scf_event_key,
            "kit_id": self.kit_id,
            "receipt_id": self.scf_receipt_id,
            "report_kind": self.scf_report_kind,
            "penalty_points": float(self.scf_penalty_points),
            "reason": self.scf_reason,
            "reported_at": self.scf_reported_at,
        }
