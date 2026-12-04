"""演艺桁架安全扣件召回主业务编排管道：串联 7 个独立子包并维护四维版本同步。"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from scaffoldkit.db_store import StageRigLedger
from scaffoldkit.rigging_parser.service import TrussKitLexiconService
from scaffoldkit.truss_registry.service import TrussKitCatalogConflictError, TrussKitCatalogService
from scaffoldkit.load_interlock.service import TrussKitRestrictionService
from scaffoldkit.kit_candidates.service import TrussKitRecallService
from scaffoldkit.fatigue_metrics.service import TrussKitTelemetryService
from scaffoldkit.bundle_ranker.service import TrussKitRankerService
from scaffoldkit.handover_log.service import TrussKitAuditService, TrussKitStaleReceiptError


class KitDispatchPipeline:
    """负责演艺桁架安全扣件召回的在线检索、暂存发布、回滚、禁售更新与回执核验。"""

    def __init__(self, store: StageRigLedger) -> None:
        self.scf_store = store
        self.scf_lock = threading.RLock()
        conn = store.connection
        self.scf_lexicon = TrussKitLexiconService(conn)
        self.scf_catalog = TrussKitCatalogService(conn)
        self.scf_restriction = TrussKitRestrictionService(conn)
        self.scf_recall = TrussKitRecallService()
        self.scf_telemetry = TrussKitTelemetryService(conn)
        self.scf_ranker = TrussKitRankerService(conn)
        self.scf_audit = TrussKitAuditService(conn)

    def read_scf_status(self) -> Dict[str, Any]:
        """汇总数据库模式、表记录数、四维世代与熔断状态。"""
        with self.scf_lock:
            editions = self.scf_audit.read_scf_editions()
            return {
                "service": "scaffoldkit",
                "title": "演艺桁架安全扣件召回",
                "mode": "fulfillment",
                "db_path": str(self.scf_store.scf_db_path),
                "journal_mode": self.scf_store.read_scf_journal_mode(),
                "editions": editions.serialize_scf_editions(),
                "active_schema": self.scf_telemetry.active_scf_schema(),
                "breaker_tripped": self.scf_ranker.is_scf_breaker_tripped(),
                "counts": self.scf_store.fetch_scf_counts(),
            }

    def execute_scf_query(
        self,
        query_text: str,
        at: str = "2026-12-02T10:00:00Z",
        zone: str = "",
        limit: int = 5,
        user_id: Optional[str] = None,
        subject_id: str = "",
        layer: str = "",
        history: Optional[Sequence[str]] = None,
        export_receipt_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """执行从词典解析、禁售过滤、双路召回、双时点遥测到重排与回执签发的完整链路。"""
        with self.scf_lock:
            parsed = self.scf_lexicon.parse_scf_request(
                query_text,
                at,
                history,
            )
            items = self.scf_catalog.list_scf_items()
            cat_gen = self.scf_catalog.current_scf_cat_gen()
            visibility = self.scf_restriction.evaluate_scf_items(
                items,
                at,
                user_id,
            )
            recall_res = self.scf_recall.retrieve_scf_candidates(
                parsed,
                items,
                visibility,
                zone,
            )
            bundle = self.scf_telemetry.resolve_scf_bundle(items, at)
            plan = self.scf_ranker.rank_scf_candidates(
                recall_res,
                items,
                bundle,
                limit,
                subject_id,
                layer,
                at,
            )
            slip = self.scf_audit.issue_scf_receipt(
                parsed,
                visibility,
                plan,
                cat_gen,
                bundle.scf_tel_gen,
                at,
                export_receipt_path,
            )
            plan_data = plan.serialize_scf_plan()
            return {
                "service": "scaffoldkit",
                "evaluated_at": at,
                "outcome_code": plan_data["outcome_code"],
                "approved_kits": plan_data["approved_kits"],
                "quota_allocation": plan_data["quota_allocation"],
                "experiment_arm": plan_data["experiment_arm"],
                "breaker_tripped": plan_data["breaker_tripped"],
                "breaker_reason": plan_data["breaker_reason"],
                "grounded_answer": plan_data["grounded_answer"],
                "query_analysis": parsed.serialize_scf_query(),
                "visibility": visibility.serialize_scf_visibility(),
                "recall": recall_res.serialize_scf_recall(),
                "telemetry": bundle.serialize_scf_bundle(),
                "receipt": slip.serialize_scf_receipt(),
            }

    def upsert_scf_lexicon_rule(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.scf_lock:
            return self.scf_lexicon.upsert_scf_rule(payload, at)

    def list_scf_lexicon_rules(self) -> List[Dict[str, Any]]:
        with self.scf_lock:
            return [r.serialize_scf_rule() for r in self.scf_lexicon.list_scf_rules()]

    def stage_scf_catalog_batch(
        self,
        batch_id: str,
        rows: Sequence[Dict[str, Any]],
        at: str,
    ) -> Dict[str, Any]:
        with self.scf_lock:
            summary = self.scf_catalog.stage_scf_batch(batch_id, rows, at)
            return summary.serialize_scf_stage()

    def publish_scf_catalog_batch(
        self,
        batch_id: str,
        expected_generation: int,
        at: str,
    ) -> Dict[str, Any]:
        with self.scf_lock:
            edition = self.scf_catalog.publish_scf_batch(batch_id, expected_generation, at)
            return edition.serialize_scf_edition()

    def restore_scf_catalog_generation(
        self,
        target_generation: int,
        expected_generation: int,
        at: str,
    ) -> Dict[str, Any]:
        with self.scf_lock:
            edition = self.scf_catalog.restore_scf_generation(target_generation, expected_generation, at)
            return edition.serialize_scf_edition()

    def list_scf_catalog_items(self) -> List[Dict[str, Any]]:
        with self.scf_lock:
            return [it.serialize_scf_item() for it in self.scf_catalog.list_scf_items()]

    def set_scf_restriction(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.scf_lock:
            return self.scf_restriction.set_scf_restriction(payload, at)

    def upsert_scf_grant(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.scf_lock:
            return self.scf_restriction.upsert_scf_grant(payload, at)

    def ingest_scf_telemetry(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.scf_lock:
            return self.scf_telemetry.ingest_scf_point(payload, at)

    def trip_scf_breaker(self, reason: str, at: str) -> Dict[str, Any]:
        with self.scf_lock:
            return self.scf_ranker.trip_scf_breaker(reason, at)

    def reset_scf_breaker(self, at: str) -> Dict[str, Any]:
        with self.scf_lock:
            return self.scf_ranker.reset_scf_breaker(at)

    def verify_scf_receipt(self, receipt_id: str) -> Dict[str, Any]:
        with self.scf_lock:
            chk = self.scf_audit.verify_scf_receipt(receipt_id)
            return chk.serialize_scf_check()

    def submit_scf_feedback(self, receipt_id: str, note: str, at: str) -> Dict[str, Any]:
        with self.scf_lock:
            return self.scf_audit.submit_scf_feedback(receipt_id, note, at)


TrussKitPipelineConflictError = TrussKitCatalogConflictError
TrussKitPipelineStaleReceiptError = TrussKitStaleReceiptError
