from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class TrussKitEditionVector:
    scf_lex_g: int
    scf_cat_g: int
    scf_res_g: int
    scf_tel_g: int

    def serialize_scf_editions(self) -> Dict[str, int]:
        return {
            "lexicon": self.scf_lex_g,
            "catalog": self.scf_cat_g,
            "restriction": self.scf_res_g,
            "telemetry": self.scf_tel_g,
        }


@dataclass(frozen=True)
class HandoverReceipt:
    scf_receipt_id: str
    scf_issued_at: str
    scf_query_text: str
    scf_outcome_code: str
    scf_editions: TrussKitEditionVector
    scf_edition_digest: str
    scf_item_ids: Tuple[str, ...] = field(default_factory=tuple)
    scf_feedback_cnt: int = 0

    def serialize_scf_receipt(self) -> Dict[str, Any]:
        return {
            "receipt_id": self.scf_receipt_id,
            "issued_at": self.scf_issued_at,
            "query_text": self.scf_query_text,
            "outcome_code": self.scf_outcome_code,
            "editions": self.scf_editions.serialize_scf_editions(),
            "edition_digest": self.scf_edition_digest,
            "item_ids": list(self.scf_item_ids),
            "feedback_count": self.scf_feedback_cnt,
        }


@dataclass(frozen=True)
class TrussKitReceiptCheck:
    scf_receipt_id: str
    scf_valid: bool
    scf_block_reason: str
    scf_mismatched: Tuple[str, ...] = field(default_factory=tuple)
    scf_bound_ed: Dict[str, int] = field(default_factory=dict)
    scf_live_ed: Dict[str, int] = field(default_factory=dict)

    def serialize_scf_check(self) -> Dict[str, Any]:
        return {
            "receipt_id": self.scf_receipt_id,
            "valid": self.scf_valid,
            "reason_code": self.scf_block_reason,
            "mismatched_slots": list(self.scf_mismatched),
            "bound_editions": dict(self.scf_bound_ed),
            "live_editions": dict(self.scf_live_ed),
        }
