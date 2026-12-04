import math
import re
from typing import Dict, List, Sequence, Tuple

from scaffoldkit.truss_registry.contracts import TrussKitCatalogItem
from scaffoldkit.kit_candidates.contracts import TrussKitRecallHit, TrussKitRecallResult

_SCF_DOC_TOK_RE = re.compile(r"[0-9a-zA-Z\u4e00-\u9fff]+")


def scf_doc_tokens(rig_pack: TrussKitCatalogItem) -> List[str]:
    scf_pass = str(rig_pack.scf_meta.get("passage", ""))
    scf_comb = f"{rig_pack.rigkit_title} {rig_pack.rigkit_code} {' '.join(rig_pack.scf_tags)} {scf_pass}".lower()
    scf_base = _SCF_DOC_TOK_RE.findall(scf_comb)
    scf_pcs = list(scf_base)
    for scf_tk in scf_base:
        if any("\u4e00" <= ch <= "\u9fff" for ch in scf_tk) and len(scf_tk) >= 2:
            for scf_bi in range(len(scf_tk) - 1):
                scf_pcs.append(scf_tk[scf_bi:scf_bi + 2])
    return scf_pcs


def scf_query_subterms(scf_terms: Sequence[str]) -> List[str]:
    scf_out: List[str] = []
    scf_seen = set()
    for scf_tm in scf_terms:
        scf_cl = scf_tm.lower().strip()
        if scf_cl and scf_cl not in scf_seen:
            scf_seen.add(scf_cl)
            scf_out.append(scf_cl)
        if any("\u4e00" <= ch <= "\u9fff" for ch in scf_cl) and len(scf_cl) >= 2:
            for scf_bi in range(len(scf_cl) - 1):
                scf_bg = scf_cl[scf_bi:scf_bi + 2]
                if scf_bg not in scf_seen:
                    scf_seen.add(scf_bg)
                    scf_out.append(scf_bg)
    return scf_out


def scf_bm25_scores(
    rig_packs: Sequence[TrussKitCatalogItem],
    scf_qterms: Sequence[str],
    scf_bscale: float = 1.0,
) -> Tuple[Dict[str, float], Dict[str, Tuple[str, ...]]]:
    scf_ndocs = len(rig_packs)
    if scf_ndocs == 0:
        return {}, {}
    scf_exp_q = scf_query_subterms(scf_qterms)
    scf_tok_map = {it.kit_id: scf_doc_tokens(it) for it in rig_packs}
    scf_avg = sum(len(t) for t in scf_tok_map.values()) / float(scf_ndocs)
    if scf_avg <= 0.0:
        return {}, {}
    scf_df: Dict[str, int] = {}
    for scf_tlist in scf_tok_map.values():
        for scf_ut in set(scf_tlist):
            scf_df[scf_ut] = scf_df.get(scf_ut, 0) + 1

    scf_scores: Dict[str, float] = {}
    scf_m_map: Dict[str, Tuple[str, ...]] = {}
    for rig_pack in rig_packs:
        scf_dtoks = scf_tok_map[rig_pack.kit_id]
        scf_dlen = len(scf_dtoks)
        scf_tf: Dict[str, int] = {}
        for scf_t in scf_dtoks:
            scf_tf[scf_t] = scf_tf.get(scf_t, 0) + 1
        scf_tot = 0.0
        scf_matched: List[str] = []
        scf_blob = f"{rig_pack.rigkit_title} {rig_pack.rigkit_code} {' '.join(rig_pack.scf_tags)} {rig_pack.scf_meta.get('passage', '')}".lower()
        for scf_qt in scf_exp_q:
            scf_fr = scf_tf.get(scf_qt, 0)
            if scf_fr == 0 and scf_qt in scf_blob:
                scf_fr = 1
            if scf_fr > 0:
                scf_matched.append(scf_qt)
                scf_dfv = scf_df.get(scf_qt, 1)
                scf_idf = math.log(1.0 + (scf_ndocs - scf_dfv + 0.5) / (scf_dfv + 0.5))
                scf_den = scf_fr + 1.5 * (0.25 + 0.75 * (scf_dlen / scf_avg))
                scf_tot += scf_idf * (scf_fr * 2.5) / scf_den
        if scf_tot > 0.0:
            scf_scores[rig_pack.kit_id] = scf_tot * scf_bscale
            scf_m_map[rig_pack.kit_id] = tuple(sorted(set(scf_matched)))
    return scf_scores, scf_m_map


def scf_secondary_channel_score(
    rig_pack: TrussKitCatalogItem,
    scf_qterms: Sequence[str],
    scf_tzone: str,
    scf_sscale: float = 1.0,
) -> Tuple[float, str]:
    scf_cl = rig_pack.rigkit_code.lower()
    scf_tt = " ".join(rig_pack.scf_tags).lower()
    scf_ph = 0.50 if any(t and (t in scf_cl or scf_cl.startswith(t)) for t in scf_qterms) else 0.0
    scf_th = sum(1 for t in scf_qterms if t and t in scf_tt)
    scf_co = scf_th / float(max(1, len(scf_qterms)))
    scf_zb = 0.35 if (scf_tzone and rig_pack.truss_profile == scf_tzone) else 0.0
    return (scf_ph + 0.5 * scf_co + scf_zb) * scf_sscale, "scf_fulfillment_channel"


def scf_ips_weight(scf_exp_pos: int) -> float:
    scf_p = max(1, int(scf_exp_pos))
    scf_prop = 1.0 / math.log2(scf_p + 1.0)
    return min(2.0, 1.0 / scf_prop)


def _scf_dual_pass(
    scf_vis_items: Sequence[TrussKitCatalogItem],
    scf_qterms: Sequence[str],
    scf_tzone: str,
    scf_bscale: float,
    scf_sscale: float,
    scf_tier: int,
) -> List[TrussKitRecallHit]:
    scf_pool = [it for it in scf_vis_items if not scf_tzone or it.truss_profile == scf_tzone]
    if not scf_pool:
        return []
    scf_bmap, scf_mmap = scf_bm25_scores(scf_pool, scf_qterms, scf_bscale=scf_bscale)
    if not scf_bmap:
        return []
    scf_smap: Dict[str, float] = {}
    scf_nmap: Dict[str, str] = {}
    for rig_pack in scf_pool:
        if rig_pack.kit_id in scf_bmap:
            scf_sv, scf_nt = scf_secondary_channel_score(rig_pack, scf_qterms, scf_tzone, scf_sscale=scf_sscale)
            scf_smap[rig_pack.kit_id] = scf_sv
            scf_nmap[rig_pack.kit_id] = scf_nt

    scf_bord = sorted(scf_bmap, key=lambda iid: (-scf_bmap[iid], iid))
    scf_sord = sorted(scf_smap, key=lambda iid: (-scf_smap[iid], iid))
    scf_brk = {iid: idx + 1 for idx, iid in enumerate(scf_bord)}
    scf_srk = {iid: idx + 1 for idx, iid in enumerate(scf_sord)}
    scf_imap = {it.kit_id: it for it in scf_pool}

    scf_out: List[TrussKitRecallHit] = []
    for scf_iid in scf_bord:
        scf_ra = scf_brk[scf_iid]
        scf_rb = scf_srk.get(scf_iid, len(scf_sord) + 1)
        scf_rrf = (1.0 / (60.0 + scf_ra)) + (1.0 / (60.0 + scf_rb))
        scf_iw = scf_ips_weight(scf_imap[scf_iid].rigkit_exp_pos)
        scf_out.append(
            TrussKitRecallHit(
                kit_id=scf_iid,
                scf_bm25=scf_bmap[scf_iid],
                scf_sec_raw=scf_smap.get(scf_iid, 0.0),
                scf_rrf=scf_rrf * (0.85 + 0.15 * scf_iw),
                scf_ips=scf_iw,
                scf_matched=scf_mmap.get(scf_iid, ()),
                scf_ch_note=scf_nmap.get(scf_iid, "scf_rrf"),
                scf_tier=scf_tier,
            )
        )
    scf_out.sort(key=lambda h: (-h.scf_rrf, h.kit_id))
    return scf_out


def scf_execute_recall(
    scf_vis_items: Sequence[TrussKitCatalogItem],
    scf_qterms: Sequence[str],
    scf_tzone: str = "",
    scf_all_masked: bool = False,
    scf_mreason: str = "",
    scf_bscale: float = 1.0,
    scf_sscale: float = 1.0,
) -> TrussKitRecallResult:
    if scf_all_masked:
        return TrussKitRecallResult(
            scf_status=scf_mreason or "SCF_ALL_MASKED",
            scf_tier_used=0,
            scf_trace=("scf:all_candidates_masked",),
            scf_hits=(),
        )
    if not scf_vis_items:
        return TrussKitRecallResult(
            scf_status="SCF_CORPUS_EMPTY",
            scf_tier_used=0,
            scf_trace=("scf:visible_corpus_empty",),
            scf_hits=(),
        )
    scf_trc: List[str] = ["scf:tier0_strict_visible_recall"]
    scf_rhits = _scf_dual_pass(scf_vis_items, scf_qterms, scf_tzone, scf_bscale, scf_sscale, scf_tier=0)

    if not scf_rhits and scf_tzone:
        scf_rhits = _scf_dual_pass(scf_vis_items, scf_qterms, "", scf_bscale, scf_sscale, scf_tier=0)

    if not scf_rhits:
        scf_trc.append("scf:zero_relevant_hits")
        return TrussKitRecallResult(
            scf_status="SCF_ZERO_RELEVANT_HITS",
            scf_tier_used=0,
            scf_trace=tuple(scf_trc),
            scf_hits=(),
        )
    scf_tu = scf_rhits[0].scf_tier
    scf_code = "SCF_RELAXED_OK" if scf_tu > 0 else "SCF_OK"
    return TrussKitRecallResult(
        scf_status=scf_code,
        scf_tier_used=scf_tu,
        scf_trace=tuple(scf_trc),
        scf_hits=tuple(scf_rhits),
    )
