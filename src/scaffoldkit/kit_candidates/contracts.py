from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class TrussKitRecallHit:
    kit_id: str
    scf_bm25: float
    scf_sec_raw: float
    scf_rrf: float
    scf_ips: float
    scf_matched: Tuple[str, ...]
    scf_ch_note: str
    scf_tier: int = 0

    def serialize_scf_hit(self) -> Dict[str, Any]:
        return {
            "kit_id": self.kit_id,
            "bm25_raw": round(self.scf_bm25, 6),
            "secondary_raw": round(self.scf_sec_raw, 6),
            "rrf_score": round(self.scf_rrf, 6),
            "ips_weight": round(self.scf_ips, 6),
            "matched_terms": list(self.scf_matched),
            "channel_note": self.scf_ch_note,
            "relaxation_tier": self.scf_tier,
        }


@dataclass(frozen=True)
class TrussKitRecallResult:
    scf_status: str
    scf_tier_used: int
    scf_trace: Tuple[str, ...] = field(default_factory=tuple)
    scf_hits: Tuple[TrussKitRecallHit, ...] = field(default_factory=tuple)

    def serialize_scf_recall(self) -> Dict[str, Any]:
        return {
            "status_code": self.scf_status,
            "relaxation_tier": self.scf_tier_used,
            "relaxation_trace": list(self.scf_trace),
            "hits": [h.serialize_scf_hit() for h in self.scf_hits],
        }
