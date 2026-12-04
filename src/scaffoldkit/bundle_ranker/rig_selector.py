import hashlib
import math
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from scaffoldkit.truss_registry.contracts import TrussKitCatalogItem
from scaffoldkit.kit_candidates.contracts import TrussKitRecallHit
from scaffoldkit.fatigue_metrics.contracts import TrussKitResolvedSignal
from scaffoldkit.bundle_ranker.contracts import TrussKitRankedEntry


def scf_stable_softmax(scf_logits: Sequence[float], scf_temp: float = 1.0) -> List[float]:
    if not scf_logits:
        return []
    scf_t = max(1e-6, float(scf_temp))
    scf_sc = [float(x) / scf_t for x in scf_logits]
    scf_pk = max(scf_sc)
    scf_ex = [math.exp(x - scf_pk) for x in scf_sc]
    scf_dn = sum(scf_ex)
    if scf_dn <= 0.0:
        return [1.0 / len(scf_logits) for _ in scf_logits]
    return [v / scf_dn for v in scf_ex]


def scf_select_entries(
    scf_hits: Sequence[TrussKitRecallHit],
    scf_imap: Dict[str, TrussKitCatalogItem],
    scf_smap: Dict[str, TrussKitResolvedSignal],
    scf_limit: int,
    scf_penalty_map: Optional[Mapping[str, float]] = None,
) -> List[TrussKitRankedEntry]:
    scf_pmap: Mapping[str, float] = scf_penalty_map or {}
    scf_sc: List[Tuple[float, TrussKitCatalogItem, TrussKitRecallHit, TrussKitResolvedSignal, float]] = []
    for scf_hit in scf_hits:
        rig_pack = scf_imap[scf_hit.kit_id]
        scf_sig = scf_smap[scf_hit.kit_id]
        scf_tp = scf_hit.scf_tier * 0.25
        scf_pen = max(0.0, float(scf_pmap.get(scf_hit.kit_id, 0.0) or 0.0))
        scf_val = (scf_hit.scf_rrf * 32.0) + (rig_pack.scf_base_score * 1.2) + max(-0.4, min(0.4, scf_sig.scf_zscore * 0.15)) - scf_tp - scf_pen
        scf_sc.append((scf_val, rig_pack, scf_hit, scf_sig, scf_pen))
    scf_sc.sort(key=lambda r: (-r[0], r[1].kit_id))
    scf_prs = scf_stable_softmax([r[0] for r in scf_sc], scf_temp=1.0)
    scf_res: List[TrussKitRankedEntry] = []
    for scf_idx, (scf_val, rig_pack, scf_hit, scf_sig, scf_pen) in enumerate(scf_sc[:scf_limit]):
        scf_rsn = "SCF_RELAXED_RANKED" if scf_hit.scf_tier > 0 else "SCF_DIRECT_RANKED"
        if scf_pen > 0.0:
            scf_rsn = f"{scf_rsn}+SCF_FAULT_RETURN_PENALIZED"
        scf_res.append(
            TrussKitRankedEntry(
                kit_id=rig_pack.kit_id,
                rigkit_title=rig_pack.rigkit_title,
                truss_profile=rig_pack.truss_profile,
                scf_score=scf_val,
                scf_prob=scf_prs[scf_idx],
                scf_sig_val=scf_sig.scf_canon_val,
                scf_sig_src=scf_sig.scf_src_kind,
                scf_fb_reason=scf_sig.scf_fb_reason,
                scf_dec_reason=scf_rsn,
                scf_penalty_adjust=scf_pen,
            )
        )
    return scf_res

