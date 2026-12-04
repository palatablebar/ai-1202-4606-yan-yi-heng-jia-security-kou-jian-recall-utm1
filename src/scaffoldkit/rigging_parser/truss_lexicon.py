import re
import unicodedata
from typing import Dict, List, Sequence, Tuple

from scaffoldkit.rigging_parser.contracts import (
    TrussKitOverlapWarning,
    TrussKitTermRule,
    TrussKitTokenSpan,
)

_SCF_TOKEN_RE = re.compile(r"[0-9a-zA-Z\u4e00-\u9fff][0-9a-zA-Z\u4e00-\u9fff._/-]*")


def scf_project_nfkc_offsets(rigkit_query: str) -> Tuple[List[Tuple[int, int]], str, List[str]]:
    scf_spans: List[Tuple[int, int]] = []
    scf_chars: List[str] = []
    scf_pos = 0
    scf_len = len(rigkit_query)
    while scf_pos < scf_len:
        scf_end = scf_pos + 1
        while scf_end < scf_len and unicodedata.combining(rigkit_query[scf_end]):
            scf_end += 1
        scf_cluster = rigkit_query[scf_pos:scf_end]
        scf_nfkc = unicodedata.normalize("NFKC", scf_cluster)
        scf_bare = "".join(ch for ch in scf_nfkc if not unicodedata.combining(ch))
        scf_low = scf_bare.lower()
        for scf_ch in scf_low:
            scf_chars.append(scf_ch)
            scf_spans.append((scf_pos, scf_end))
        scf_pos = scf_end
    return scf_spans, "".join(scf_chars), scf_chars


def scf_detect_rule_overlaps(scf_rules: Sequence[TrussKitTermRule]) -> List[TrussKitOverlapWarning]:
    scf_grouped: Dict[str, List[TrussKitTermRule]] = {}
    for scf_rule in scf_rules:
        _, scf_k, _ = scf_project_nfkc_offsets(scf_rule.scf_alias_src)
        scf_grouped.setdefault(scf_k.strip(), []).append(scf_rule)
    scf_warns: List[TrussKitOverlapWarning] = []
    for scf_src in sorted(scf_grouped):
        scf_ord = sorted(scf_grouped[scf_src], key=lambda r: (r.scf_eff_start, r.scf_eff_end, r.scf_rule_id))
        for scf_i in range(len(scf_ord)):
            scf_l = scf_ord[scf_i]
            for scf_j in range(scf_i + 1, len(scf_ord)):
                scf_r = scf_ord[scf_j]
                if scf_r.scf_eff_start < scf_l.scf_eff_end and scf_l.scf_eff_start < scf_r.scf_eff_end:
                    if scf_l.scf_canon_dst != scf_r.scf_canon_dst:
                        scf_warns.append(
                            TrussKitOverlapWarning(
                                scf_alias_src=scf_src,
                                scf_first_rule=scf_l.scf_rule_id,
                                scf_second_rule=scf_r.scf_rule_id,
                                scf_ov_start=max(scf_l.scf_eff_start, scf_r.scf_eff_start),
                                scf_ov_end=min(scf_l.scf_eff_end, scf_r.scf_eff_end),
                            )
                        )
    return scf_warns


def scf_build_equivalence_classes(scf_rules: Sequence[TrussKitTermRule]) -> Dict[str, Tuple[str, ...]]:
    scf_parent: Dict[str, str] = {}

    def scf_find(scf_node: str) -> str:
        while scf_parent[scf_node] != scf_node:
            scf_parent[scf_node] = scf_parent[scf_parent[scf_node]]
            scf_node = scf_parent[scf_node]
        return scf_node

    def scf_unite(scf_a: str, scf_b: str) -> None:
        scf_parent.setdefault(scf_a, scf_a)
        scf_parent.setdefault(scf_b, scf_b)
        scf_ra, scf_rb = scf_find(scf_a), scf_find(scf_b)
        if scf_ra != scf_rb:
            if scf_ra < scf_rb:
                scf_parent[scf_rb] = scf_ra
            else:
                scf_parent[scf_ra] = scf_rb

    for scf_rule in sorted(scf_rules, key=lambda r: r.scf_rule_id):
        _, scf_sn, _ = scf_project_nfkc_offsets(scf_rule.scf_alias_src)
        _, scf_cn, _ = scf_project_nfkc_offsets(scf_rule.scf_canon_dst)
        scf_sc, scf_cc = scf_sn.strip(), scf_cn.strip()
        if scf_sc and scf_cc:
            scf_unite(scf_sc, scf_cc)
            if scf_rule.scf_equiv_grp:
                scf_unite(scf_rule.scf_equiv_grp.lower(), scf_cc)

    scf_buckets: Dict[str, List[str]] = {}
    for scf_node in sorted(scf_parent):
        scf_buckets.setdefault(scf_find(scf_node), []).append(scf_node)
    scf_classes: Dict[str, Tuple[str, ...]] = {}
    for scf_members in scf_buckets.values():
        scf_sorted_m = tuple(sorted(set(scf_members)))
        scf_classes[scf_sorted_m[0]] = scf_sorted_m
    return scf_classes


def scf_select_best_rules(scf_rules: Sequence[TrussKitTermRule], scf_at: str) -> Dict[str, TrussKitTermRule]:
    scf_active: Dict[str, List[TrussKitTermRule]] = {}
    for scf_rule in scf_rules:
        if scf_rule.scf_eff_start <= scf_at < scf_rule.scf_eff_end:
            _, scf_ns, _ = scf_project_nfkc_offsets(scf_rule.scf_alias_src)
            scf_key = scf_ns.strip()
            if scf_key:
                scf_active.setdefault(scf_key, []).append(scf_rule)
    scf_chosen: Dict[str, TrussKitTermRule] = {}
    for scf_key, scf_cands in scf_active.items():
        scf_ranked = sorted(scf_cands, key=lambda r: (-r.scf_rule_prio, r.scf_rule_id))
        scf_chosen[scf_key] = scf_ranked[0]
    return scf_chosen


def scf_rewrite_with_spans(
    rigkit_query: str,
    scf_active_map: Dict[str, TrussKitTermRule],
) -> Tuple[str, str, List[TrussKitTokenSpan], List[str]]:
    scf_cspans, scf_norm_txt, _ = scf_project_nfkc_offsets(rigkit_query)
    scf_tok_spans: List[TrussKitTokenSpan] = []
    scf_parts: List[str] = []
    scf_exp: List[str] = []
    scf_seen = set()

    for scf_m in _SCF_TOKEN_RE.finditer(scf_norm_txt):
        scf_ns, scf_ne = scf_m.start(), scf_m.end()
        if scf_ns >= len(scf_cspans) or scf_ne - 1 >= len(scf_cspans):
            continue
        scf_os = scf_cspans[scf_ns][0]
        scf_oe = scf_cspans[scf_ne - 1][1]
        scf_surf = rigkit_query[scf_os:scf_oe]
        scf_tn = scf_m.group(0)
        scf_hit_rule = scf_active_map.get(scf_tn)
        if scf_hit_rule is None:
            for scf_sk in sorted(scf_active_map, key=lambda k: (-len(k), k)):
                if scf_sk in scf_tn:
                    scf_hit_rule = scf_active_map[scf_sk]
                    break
        if scf_hit_rule is not None:
            _, scf_cn, _ = scf_project_nfkc_offsets(scf_hit_rule.scf_canon_dst)
            scf_rw = scf_cn.strip()
            scf_rid = scf_hit_rule.scf_rule_id
        else:
            scf_rw = scf_tn
            scf_rid = ""
        scf_tok_spans.append(
            TrussKitTokenSpan(
                scf_surface=scf_surf,
                scf_normalized=scf_tn,
                scf_orig_start=scf_os,
                scf_orig_end=scf_oe,
                scf_rewritten=scf_rw,
                scf_rule_id=scf_rid,
            )
        )
        scf_parts.append(scf_rw)
        for scf_w in scf_rw.split():
            if scf_w and scf_w not in scf_seen:
                scf_seen.add(scf_w)
                scf_exp.append(scf_w)
        if scf_tn and scf_tn not in scf_seen:
            scf_seen.add(scf_tn)
            scf_exp.append(scf_tn)

    return scf_norm_txt, " ".join(scf_parts), scf_tok_spans, scf_exp


def scf_merge_dialog_context(scf_cur_terms: List[str], scf_history: List[str]) -> Tuple[str, ...]:
    scf_extra: List[str] = []
    for scf_hint in scf_history[:2]:
        scf_clean = scf_hint.strip()
        if scf_clean and scf_clean not in scf_cur_terms:
            scf_extra.append(scf_clean)
    return tuple(scf_extra)

