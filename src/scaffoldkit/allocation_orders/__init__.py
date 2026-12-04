"""M8 舞台配货单台账与撤权换人交接（allocation orders）。"""

from scaffoldkit.allocation_orders.contracts import (
    SCF_FAULT_PENALTY_POINTS,
    SCF_HANDOVER_TRANSFERRED,
    SCF_ORDER_STATUS_CANCELLED,
    SCF_ORDER_STATUS_CLOSED,
    SCF_ORDER_STATUS_HANDED_OVER,
    SCF_ORDER_STATUS_IN_TRANSIT,
    SCF_ORDER_STATUS_ISSUED,
    SCF_REPORT_FAULT,
    SCF_REPORT_RETURN,
    SCF_REPORT_RETURN_FAULT,
    ScfConditionCheck,
    TrussKitAllocationLine,
    TrussKitAllocationOrder,
    TrussKitHandoverEvent,
    TrussKitOrderAssessment,
    TrussKitPenaltyRecord,
)
from scaffoldkit.allocation_orders.order_book import (
    scf_build_handover_id,
    scf_build_order_id,
    scf_build_penalty_id,
    scf_canonical_json,
    scf_classify_report_text,
    scf_compute_order_digest,
    scf_extract_fault_reports,
    scf_extract_kit_ids_from_text,
    scf_build_order_assessment,
    scf_rules_fingerprint,
)
from scaffoldkit.allocation_orders.penalty_ledger import TrussKitPenaltyLedger
from scaffoldkit.allocation_orders.service import (
    TrussKitAllocationOrderNotFoundError,
    TrussKitAllocationOrderService,
    TrussKitOrderNotTransferableError,
)

#: 便于按参考命名习惯直接导入的别名
TrussKitAllocationDeskService = TrussKitAllocationOrderService
TrussKitPickingOrderService = TrussKitAllocationOrderService
TrussKitDispatchOrderService = TrussKitAllocationOrderService
ScfAllocationOrderService = TrussKitAllocationOrderService

__all__ = [
    "SCF_FAULT_PENALTY_POINTS",
    "SCF_HANDOVER_TRANSFERRED",
    "SCF_ORDER_STATUS_CANCELLED",
    "SCF_ORDER_STATUS_CLOSED",
    "SCF_ORDER_STATUS_HANDED_OVER",
    "SCF_ORDER_STATUS_IN_TRANSIT",
    "SCF_ORDER_STATUS_ISSUED",
    "SCF_REPORT_FAULT",
    "SCF_REPORT_RETURN",
    "SCF_REPORT_RETURN_FAULT",
    "ScfConditionCheck",
    "TrussKitAllocationLine",
    "TrussKitAllocationOrder",
    "TrussKitAllocationOrderService",
    "TrussKitAllocationDeskService",
    "TrussKitPickingOrderService",
    "TrussKitDispatchOrderService",
    "ScfAllocationOrderService",
    "TrussKitHandoverEvent",
    "TrussKitOrderAssessment",
    "TrussKitOrderNotTransferableError",
    "TrussKitAllocationOrderNotFoundError",
    "TrussKitPenaltyLedger",
    "TrussKitPenaltyRecord",
    "scf_build_handover_id",
    "scf_build_order_id",
    "scf_build_penalty_id",
    "scf_canonical_json",
    "scf_classify_report_text",
    "scf_compute_order_digest",
    "scf_extract_fault_reports",
    "scf_extract_kit_ids_from_text",
    "scf_build_order_assessment",
    "scf_rules_fingerprint",
]
