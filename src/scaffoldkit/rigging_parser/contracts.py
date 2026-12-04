from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class TrussKitTermRule:
    scf_rule_id: str
    scf_alias_src: str
    scf_canon_dst: str
    scf_rule_prio: int
    scf_equiv_grp: str
    scf_eff_start: str
    scf_eff_end: str

    def serialize_scf_rule(self) -> Dict[str, Any]:
        return {
            "rule_id": self.scf_rule_id,
            "source_phrase": self.scf_alias_src,
            "canonical_phrase": self.scf_canon_dst,
            "priority": self.scf_rule_prio,
            "equiv_group": self.scf_equiv_grp,
            "eff_start": self.scf_eff_start,
            "eff_end": self.scf_eff_end,
        }


@dataclass(frozen=True)
class TrussKitTokenSpan:
    scf_surface: str
    scf_normalized: str
    scf_orig_start: int
    scf_orig_end: int
    scf_rewritten: str
    scf_rule_id: str = ""

    def serialize_scf_span(self) -> Dict[str, Any]:
        return {
            "surface": self.scf_surface,
            "normalized": self.scf_normalized,
            "orig_start": self.scf_orig_start,
            "orig_end": self.scf_orig_end,
            "rewritten": self.scf_rewritten,
            "rule_id": self.scf_rule_id,
        }


@dataclass(frozen=True)
class TrussKitOverlapWarning:
    scf_alias_src: str
    scf_first_rule: str
    scf_second_rule: str
    scf_ov_start: str
    scf_ov_end: str

    def serialize_scf_overlap(self) -> Dict[str, Any]:
        return {
            "source_phrase": self.scf_alias_src,
            "first_rule_id": self.scf_first_rule,
            "second_rule_id": self.scf_second_rule,
            "overlap_start": self.scf_ov_start,
            "overlap_end": self.scf_ov_end,
        }


@dataclass(frozen=True)
class TrussKitParsedQuery:
    rigkit_query: str
    scf_norm_query: str
    scf_rewritten_query: str
    scf_lex_gen: int
    scf_spans: Tuple[TrussKitTokenSpan, ...] = field(default_factory=tuple)
    scf_terms: Tuple[str, ...] = field(default_factory=tuple)
    scf_equiv_map: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    scf_overlaps: Tuple[TrussKitOverlapWarning, ...] = field(default_factory=tuple)
    scf_carryover: Tuple[str, ...] = field(default_factory=tuple)

    def serialize_scf_query(self) -> Dict[str, Any]:
        return {
            "raw_text": self.rigkit_query,
            "normalized_text": self.scf_norm_query,
            "rewritten_text": self.scf_rewritten_query,
            "lexicon_generation": self.scf_lex_gen,
            "spans": [sp.serialize_scf_span() for sp in self.scf_spans],
            "expanded_terms": list(self.scf_terms),
            "equivalence_classes": {k: list(v) for k, v in self.scf_equiv_map.items()},
            "overlaps": [ow.serialize_scf_overlap() for ow in self.scf_overlaps],
            "context_carryover": list(self.scf_carryover),
        }
