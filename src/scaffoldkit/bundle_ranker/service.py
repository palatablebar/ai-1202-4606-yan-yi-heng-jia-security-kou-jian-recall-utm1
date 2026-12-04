import json
import sqlite3
from typing import Any, Dict, Optional, Sequence

from scaffoldkit.truss_registry.contracts import TrussKitCatalogItem
from scaffoldkit.kit_candidates.contracts import TrussKitRecallResult
from scaffoldkit.fatigue_metrics.contracts import TrussKitSignalBundle
from scaffoldkit.bundle_ranker.contracts import TrussKitRankingPlan
from scaffoldkit.bundle_ranker.rig_selector import scf_select_entries


class TrussKitRankerService:
    def __init__(self, scf_conn: Optional[sqlite3.Connection] = None) -> None:
        self._scf_conn = scf_conn

    def is_scf_breaker_tripped(self) -> bool:
        if self._scf_conn is None:
            return False
        scf_row = self._scf_conn.execute(
            "SELECT scf_state_json FROM scf_runtime_state WHERE scf_state_key = ?",
            ("scf_experiment_breaker",),
        ).fetchone()
        return bool(json.loads(scf_row[0]).get("tripped", False)) if scf_row else False

    def trip_scf_breaker(self, scf_rsn: str, scf_at: str) -> Dict[str, Any]:
        if self._scf_conn is None:
            return {"tripped": True, "reason": scf_rsn}
        scf_doc = json.dumps({"tripped": True, "reason": scf_rsn}, ensure_ascii=False)
        with self._scf_conn:
            self._scf_conn.execute(
                "INSERT INTO scf_runtime_state (scf_state_key, scf_state_json, scf_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(scf_state_key) DO UPDATE SET scf_state_json=excluded.scf_state_json, scf_updated_at=excluded.scf_updated_at",
                ("scf_experiment_breaker", scf_doc, scf_at),
            )
            self._scf_conn.execute(
                "UPDATE scf_edition_ledger SET scf_generation = scf_generation + 1, scf_updated_at = ? WHERE scf_domain_slot = ?",
                (scf_at, "restriction"),
            )
        return {"tripped": True, "reason": scf_rsn}

    def reset_scf_breaker(self, scf_at: str) -> Dict[str, Any]:
        if self._scf_conn is None:
            return {"tripped": False}
        scf_doc = json.dumps({"tripped": False, "reason": ""}, ensure_ascii=False)
        with self._scf_conn:
            self._scf_conn.execute(
                "INSERT INTO scf_runtime_state (scf_state_key, scf_state_json, scf_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(scf_state_key) DO UPDATE SET scf_state_json=excluded.scf_state_json, scf_updated_at=excluded.scf_updated_at",
                ("scf_experiment_breaker", scf_doc, scf_at),
            )
        return {"tripped": False}

    def rank_scf_candidates(
        self,
        scf_rec: TrussKitRecallResult,
        rig_packs: Sequence[TrussKitCatalogItem],
        scf_bundle: TrussKitSignalBundle,
        scf_limit: int = 5,
        scf_subj: str = "",
        scf_layer: str = "",
        scf_at: str = "2026-12-02T10:00:00Z",
        scf_penalty_map: Optional[Dict[str, float]] = None,
    ) -> TrussKitRankingPlan:
        if not scf_rec.scf_hits:
            scf_ref = "SCF_REFUSED_NO_AUTHORIZED_EVIDENCE" if "fulfillment" == "dialog_rag" else ""
            return TrussKitRankingPlan(scf_outcome_code=scf_rec.scf_status, scf_entries=(), scf_answer=scf_ref)
        scf_imap = {it.kit_id: it for it in rig_packs}
        scf_ents = scf_select_entries(
            scf_rec.scf_hits,
            scf_imap,
            scf_bundle.scf_signals,
            scf_limit=scf_limit,
            scf_penalty_map=scf_penalty_map,
        )
        return TrussKitRankingPlan(scf_outcome_code=scf_rec.scf_status, scf_entries=tuple(scf_ents))
