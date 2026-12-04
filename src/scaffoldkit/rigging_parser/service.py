import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from scaffoldkit.rigging_parser.contracts import TrussKitParsedQuery, TrussKitTermRule
from scaffoldkit.rigging_parser.truss_lexicon import (
    scf_build_equivalence_classes,
    scf_detect_rule_overlaps,
    scf_merge_dialog_context,
    scf_rewrite_with_spans,
    scf_select_best_rules,
)


class TrussKitLexiconService:
    def __init__(self, scf_conn: sqlite3.Connection) -> None:
        self._scf_conn = scf_conn

    def current_scf_lex_gen(self) -> int:
        scf_row = self._scf_conn.execute(
            "SELECT scf_generation FROM scf_edition_ledger WHERE scf_domain_slot = ?",
            ("lexicon",),
        ).fetchone()
        return int(scf_row[0]) if scf_row else 1

    def list_scf_rules(self) -> List[TrussKitTermRule]:
        scf_rows = self._scf_conn.execute(
            "SELECT scf_rule_id, scf_alias_src, scf_canon_dst, scf_rule_prio, scf_equiv_grp, scf_eff_start, scf_eff_end "
            "FROM scf_lexicon_rules ORDER BY scf_rule_prio DESC, scf_rule_id ASC"
        ).fetchall()
        return [
            TrussKitTermRule(
                scf_rule_id=r[0],
                scf_alias_src=r[1],
                scf_canon_dst=r[2],
                scf_rule_prio=int(r[3]),
                scf_equiv_grp=r[4],
                scf_eff_start=r[5],
                scf_eff_end=r[6],
            )
            for r in scf_rows
        ]

    def upsert_scf_rule(self, scf_payload: Dict[str, Any], scf_at: str) -> Dict[str, Any]:
        scf_rid = str(scf_payload.get("rule_id", "")).strip()
        scf_src = str(scf_payload.get("source", scf_payload.get("source_phrase", ""))).strip()
        scf_dst = str(scf_payload.get("canonical", scf_payload.get("canonical_phrase", ""))).strip()
        if not scf_rid or not scf_src or not scf_dst:
            raise ValueError("SCF_INVALID_LEXICON_RULE")
        scf_prio = int(scf_payload.get("priority", 10))
        scf_grp = str(scf_payload.get("equiv_group", "")).strip()
        scf_es = str(scf_payload.get("eff_start", "2026-01-01T00:00:00Z")).strip()
        scf_ee = str(scf_payload.get("eff_end", "2027-01-01T00:00:00Z")).strip()
        if scf_ee <= scf_es:
            raise ValueError("SCF_INVALID_EFFECTIVE_WINDOW")
        with self._scf_conn:
            self._scf_conn.execute(
                "INSERT INTO scf_lexicon_rules "
                "(scf_rule_id, scf_alias_src, scf_canon_dst, scf_rule_prio, scf_equiv_grp, scf_eff_start, scf_eff_end) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(scf_rule_id) DO UPDATE SET "
                "scf_alias_src=excluded.scf_alias_src, scf_canon_dst=excluded.scf_canon_dst, "
                "scf_rule_prio=excluded.scf_rule_prio, scf_equiv_grp=excluded.scf_equiv_grp, "
                "scf_eff_start=excluded.scf_eff_start, scf_eff_end=excluded.scf_eff_end",
                (scf_rid, scf_src, scf_dst, scf_prio, scf_grp, scf_es, scf_ee),
            )
            self._scf_conn.execute(
                "UPDATE scf_edition_ledger SET scf_generation = scf_generation + 1, scf_updated_at = ? WHERE scf_domain_slot = ?",
                (scf_at, "lexicon"),
            )
        scf_gen = self.current_scf_lex_gen()
        scf_ovs = scf_detect_rule_overlaps(self.list_scf_rules())
        return {
            "rule_id": scf_rid,
            "lexicon_generation": scf_gen,
            "overlap_count": len(scf_ovs),
            "overlaps": [o.serialize_scf_overlap() for o in scf_ovs],
        }

    def parse_scf_request(
        self,
        rigkit_query: str,
        scf_at: str,
        scf_history: Optional[Sequence[str]] = None,
    ) -> TrussKitParsedQuery:
        scf_rules = self.list_scf_rules()
        scf_amap = scf_select_best_rules(scf_rules, scf_at)
        scf_ntxt, scf_rtxt, scf_sp, scf_exp = scf_rewrite_with_spans(rigkit_query, scf_amap)
        scf_carry = scf_merge_dialog_context(scf_exp, list(scf_history or ()))
        for scf_ct in scf_carry:
            if scf_ct not in scf_exp:
                scf_exp.append(scf_ct)
        scf_eq = scf_build_equivalence_classes(scf_rules)
        scf_ovs = scf_detect_rule_overlaps(scf_rules)
        return TrussKitParsedQuery(
            rigkit_query=rigkit_query,
            scf_norm_query=scf_ntxt,
            scf_rewritten_query=scf_rtxt,
            scf_lex_gen=self.current_scf_lex_gen(),
            scf_spans=tuple(scf_sp),
            scf_terms=tuple(scf_exp),
            scf_equiv_map=scf_eq,
            scf_overlaps=tuple(scf_ovs),
            scf_carryover=scf_carry,
        )
