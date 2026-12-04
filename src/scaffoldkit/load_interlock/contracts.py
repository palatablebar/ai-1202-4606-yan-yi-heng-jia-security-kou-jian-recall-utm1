from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class TrussKitRestrictionRule:
    kit_id: str
    scf_block_reason: str
    scf_win_start: str
    scf_win_end: str
    scf_is_blocked: bool

    def serialize_scf_restriction(self) -> Dict[str, Any]:
        return {
            "kit_id": self.kit_id,
            "reason_code": self.scf_block_reason,
            "win_start": self.scf_win_start,
            "win_end": self.scf_win_end,
            "suspended": self.scf_is_blocked,
        }


@dataclass(frozen=True)
class TrussKitAccessGrant:
    scf_user_id: str
    scf_tenant: str
    scf_role: str
    scf_win_start: str
    scf_win_end: str
    scf_revoked: bool

    def serialize_scf_grant(self) -> Dict[str, Any]:
        return {
            "user_id": self.scf_user_id,
            "tenant": self.scf_tenant,
            "role": self.scf_role,
            "win_start": self.scf_win_start,
            "win_end": self.scf_win_end,
            "revoked": self.scf_revoked,
        }


@dataclass(frozen=True)
class TrussKitGateDecision:
    kit_id: str
    scf_allowed: bool
    scf_block_reason: str

    def serialize_scf_decision(self) -> Dict[str, Any]:
        return {
            "kit_id": self.kit_id,
            "allowed": self.scf_allowed,
            "reason_code": self.scf_block_reason,
        }


@dataclass(frozen=True)
class TrussKitVisibilitySnapshot:
    scf_rest_gen: int
    scf_visible_ids: Tuple[str, ...] = field(default_factory=tuple)
    scf_blocked: Tuple[TrussKitGateDecision, ...] = field(default_factory=tuple)
    scf_all_masked: bool = False
    scf_mask_reason: str = ""

    def serialize_scf_visibility(self) -> Dict[str, Any]:
        return {
            "restriction_generation": self.scf_rest_gen,
            "visible_ids": list(self.scf_visible_ids),
            "blocked": [b.serialize_scf_decision() for b in self.scf_blocked],
            "all_masked": self.scf_all_masked,
            "mask_reason": self.scf_mask_reason,
        }
