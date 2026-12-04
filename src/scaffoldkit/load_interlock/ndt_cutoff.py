from typing import Dict, List, Optional, Sequence, Tuple

from scaffoldkit.truss_registry.contracts import TrussKitCatalogItem
from scaffoldkit.load_interlock.contracts import (
    TrussKitAccessGrant,
    TrussKitGateDecision,
    TrussKitRestrictionRule,
)
from scaffoldkit.operator_auth import (
    SCF_AUTH_EXPIRED,
    SCF_AUTH_NOT_STARTED,
    scf_grant_is_active,
)


def scf_in_half_open(scf_at: str, scf_start: str, scf_end: str) -> bool:
    return scf_start <= scf_at < scf_end


def scf_verify_user_acl(
    rig_pack: TrussKitCatalogItem,
    scf_grant: Optional[TrussKitAccessGrant],
    scf_at: str,
) -> Optional[str]:
    """器材员授权闸门：撤销、超期或未到生效起点都按拒入处理。"""
    if scf_grant is not None and scf_grant.scf_revoked:
        return "SCF_OPERATOR_SUSPENDED"
    if scf_grant is not None and scf_at and scf_grant.scf_win_start and scf_grant.scf_win_end:
        if scf_at < scf_grant.scf_win_start:
            return SCF_AUTH_NOT_STARTED
        if not scf_grant_is_active(scf_at, scf_grant.scf_win_start, scf_grant.scf_win_end):
            return SCF_AUTH_EXPIRED
    return None


def scf_evaluate_visibility(
    rig_packs: Sequence[TrussKitCatalogItem],
    scf_rules: Sequence[TrussKitRestrictionRule],
    scf_at: str,
    scf_grant: Optional[TrussKitAccessGrant] = None,
) -> Tuple[List[str], List[TrussKitGateDecision], bool, str]:
    scf_by_id: Dict[str, List[TrussKitRestrictionRule]] = {}
    for scf_rule in scf_rules:
        scf_by_id.setdefault(scf_rule.kit_id, []).append(scf_rule)

    scf_vis: List[str] = []
    scf_blk: List[TrussKitGateDecision] = []

    for rig_pack in sorted(rig_packs, key=lambda x: x.kit_id):
        scf_irules = sorted(scf_by_id.get(rig_pack.kit_id, []), key=lambda r: (r.scf_win_start, r.scf_block_reason))
        scf_hit_reason: Optional[str] = None
        for scf_rule in scf_irules:
            if scf_rule.scf_is_blocked and scf_in_half_open(scf_at, scf_rule.scf_win_start, scf_rule.scf_win_end):
                scf_hit_reason = scf_rule.scf_block_reason
                break
        if scf_hit_reason is not None:
            scf_blk.append(TrussKitGateDecision(rig_pack.kit_id, False, scf_hit_reason))
            continue

        if not scf_in_half_open(scf_at, rig_pack.scf_win_start, rig_pack.scf_win_end):
            scf_blk.append(TrussKitGateDecision(rig_pack.kit_id, False, "SCF_OUTSIDE_EFFECTIVE_WINDOW"))
            continue

        scf_acl_err = scf_verify_user_acl(rig_pack, scf_grant, scf_at)
        if scf_acl_err is not None:
            scf_blk.append(TrussKitGateDecision(rig_pack.kit_id, False, scf_acl_err))
            continue

        scf_vis.append(rig_pack.kit_id)

    if not rig_packs:
        return [], scf_blk, False, "SCF_CORPUS_EMPTY"
    if not scf_vis:
        scf_top = scf_blk[0].scf_block_reason if scf_blk else "SCF_ALL_MASKED"
        return [], scf_blk, True, scf_top
    return scf_vis, scf_blk, False, ""
