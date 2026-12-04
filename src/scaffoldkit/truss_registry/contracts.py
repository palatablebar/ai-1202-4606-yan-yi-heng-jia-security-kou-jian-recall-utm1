from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class TrussKitCatalogItem:
    kit_id: str
    rigkit_title: str
    truss_profile: str
    rigkit_code: str
    scf_tags: Tuple[str, ...]
    safe_load_kn: float
    scf_base_score: float
    rigkit_exp_pos: int
    rigkit_is_new: bool
    scf_win_start: str
    scf_win_end: str
    scf_meta: Dict[str, Any] = field(default_factory=dict)

    def serialize_scf_item(self) -> Dict[str, Any]:
        return {
            "kit_id": self.kit_id,
            "title": self.rigkit_title,
            "truss_profile": self.truss_profile,
            "spec_code": self.rigkit_code,
            "tags": list(self.scf_tags),
            "safe_load_kn": self.safe_load_kn,
            "scf_base_score": self.scf_base_score,
            "exposure_pos": self.rigkit_exp_pos,
            "is_new": self.rigkit_is_new,
            "window_start": self.scf_win_start,
            "window_end": self.scf_win_end,
            "extra_meta": dict(self.scf_meta),
        }


@dataclass(frozen=True)
class TrussKitRejectedRow:
    scf_row_idx: int
    scf_cand_id: str
    scf_block_reason: str
    scf_detail: str

    def serialize_scf_rejected(self) -> Dict[str, Any]:
        return {
            "row_index": self.scf_row_idx,
            "candidate_id": self.scf_cand_id,
            "reason_code": self.scf_block_reason,
            "detail": self.scf_detail,
        }


@dataclass(frozen=True)
class TrussKitStageSummary:
    scf_batch_id: str
    scf_accepted_n: int
    scf_rejected_rows: Tuple[TrussKitRejectedRow, ...]

    def serialize_scf_stage(self) -> Dict[str, Any]:
        return {
            "batch_id": self.scf_batch_id,
            "accepted_count": self.scf_accepted_n,
            "rejected": [r.serialize_scf_rejected() for r in self.scf_rejected_rows],
        }


@dataclass(frozen=True)
class TrussKitEditionRecord:
    scf_generation: int
    scf_item_n: int
    scf_source_action: str
    scf_pub_at: str

    def serialize_scf_edition(self) -> Dict[str, Any]:
        return {
            "generation": self.scf_generation,
            "item_count": self.scf_item_n,
            "source_action": self.scf_source_action,
            "published_at": self.scf_pub_at,
        }
