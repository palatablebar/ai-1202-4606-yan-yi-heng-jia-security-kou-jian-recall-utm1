from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class TrussKitRankedEntry:
    kit_id: str
    rigkit_title: str
    truss_profile: str
    scf_score: float
    scf_prob: float
    scf_sig_val: float
    scf_sig_src: str
    scf_fb_reason: str
    scf_dec_reason: str
    scf_ood: bool = False
    scf_exp_arm: str = ""
    scf_quote: str = ""
    scf_qstart: int = -1
    scf_qend: int = -1
    scf_members: Tuple[str, ...] = field(default_factory=tuple)
    scf_penalty_adjust: float = 0.0

    def serialize_scf_entry(self) -> Dict[str, Any]:
        scf_out: Dict[str, Any] = {
            "kit_id": self.kit_id,
            "title": self.rigkit_title,
            "truss_profile": self.truss_profile,
            "final_score": round(self.scf_score, 6),
            "calibrated_prob": round(self.scf_prob, 6),
            "signal": {
                "value": round(self.scf_sig_val, 6),
                "unit": "kN",
                "source": self.scf_sig_src,
                "fallback_reason": self.scf_fb_reason,
            },
            "decision_reason": self.scf_dec_reason,
            "ood_rejected": self.scf_ood,
            "penalty_adjustment": round(self.scf_penalty_adjust, 6),
            "fault_penalized": self.scf_penalty_adjust > 0.0,
        }
        if self.scf_exp_arm:
            scf_out["assigned_arm"] = self.scf_exp_arm
        if self.scf_quote:
            scf_out["citation"] = {
                "quote": self.scf_quote,
                "start": self.scf_qstart,
                "end": self.scf_qend,
            }
        if self.scf_members:
            scf_out["cluster_members"] = list(self.scf_members)
        return scf_out


@dataclass(frozen=True)
class TrussKitRankingPlan:
    scf_outcome_code: str
    scf_entries: Tuple[TrussKitRankedEntry, ...] = field(default_factory=tuple)
    scf_quotas: Dict[str, int] = field(default_factory=dict)
    scf_exp_arm: str = ""
    scf_tripped: bool = False
    scf_trip_msg: str = ""
    scf_answer: str = ""

    def serialize_scf_plan(self) -> Dict[str, Any]:
        return {
            "outcome_code": self.scf_outcome_code,
            "approved_kits": [e.serialize_scf_entry() for e in self.scf_entries],
            "quota_allocation": dict(self.scf_quotas),
            "experiment_arm": self.scf_exp_arm,
            "breaker_tripped": self.scf_tripped,
            "breaker_reason": self.scf_trip_msg,
            "grounded_answer": self.scf_answer,
        }
