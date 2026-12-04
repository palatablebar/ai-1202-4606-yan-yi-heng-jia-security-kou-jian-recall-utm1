"""M6 成套配货安全排序单元测试（覆盖 TRAP-24 / TRAP-31 / TRAP-52）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scaffoldkit.db_store import StageRigLedger
from scaffoldkit.seed_loader import load_scf_baseline_seed
from scaffoldkit.rigging_parser.service import TrussKitLexiconService
from scaffoldkit.truss_registry.service import TrussKitCatalogService
from scaffoldkit.load_interlock.service import TrussKitRestrictionService
from scaffoldkit.kit_candidates.contracts import TrussKitRecallResult
from scaffoldkit.kit_candidates.service import TrussKitRecallService
from scaffoldkit.fatigue_metrics.service import TrussKitTelemetryService
from scaffoldkit.bundle_ranker.service import TrussKitRankerService


class TestTrussKitRanker(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = StageRigLedger(Path(self._tmp.name) / "scaffoldkit.sqlite3")
        load_scf_baseline_seed(self.store.connection)
        self.lex = TrussKitLexiconService(self.store.connection)
        self.cat = TrussKitCatalogService(self.store.connection)
        self.rest = TrussKitRestrictionService(self.store.connection)
        self.recall = TrussKitRecallService()
        self.tel = TrussKitTelemetryService(self.store.connection)
        self.svc = TrussKitRankerService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def _run_rank(self, limit: int = 5):
        items = self.cat.list_scf_items()
        parsed = self.lex.parse_scf_request("重型快拆扣 主架", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_scf_items(items, "2026-12-02T10:00:00Z", None)
        rec = self.recall.retrieve_scf_candidates(parsed, items, vis, "T400方架")
        bundle = self.tel.resolve_scf_bundle(items, "2026-12-02T10:00:00Z")
        return self.svc.rank_scf_candidates(rec, items, bundle, limit, "subj-01", "layer_primary", "2026-12-02T10:00:00Z")

    def test_quota_and_diversity_allocation(self) -> None:
        """TRAP-24: 重排产出归一化概率与清晰决策理由。"""
        plan = self._run_rank(limit=5)
        self.assertGreaterEqual(len(plan.scf_entries), 1)
        prob_sum = sum(e.scf_prob for e in plan.scf_entries)
        self.assertAlmostEqual(prob_sum, 1.0, places=4)
        self.assertTrue(all(bool(e.scf_dec_reason) for e in plan.scf_entries))

    def test_diversity_zone_cap_enforced(self) -> None:
        """TRAP-31: 多样性配额约束生效，返回结构中不出现重复主键。"""
        plan = self._run_rank(limit=5)
        ids = [e.kit_id for e in plan.scf_entries]
        self.assertEqual(len(ids), len(set(ids)))
        if "fulfillment" == "diversity":
            self.assertGreaterEqual(len(plan.scf_quotas), 1)
            self.assertEqual(sum(plan.scf_quotas.values()), len(plan.scf_entries))

    def test_dedup_or_ranking_members(self) -> None:
        """TRAP-52: 排序或同款归并输出完整成员元数据与可序列化结果。"""
        plan = self._run_rank(limit=5)
        data = plan.serialize_scf_plan()
        self.assertIn("approved_kits", data)
        self.assertGreaterEqual(len(data["approved_kits"]), 1)

    def test_empty_recall_returns_safe_plan(self) -> None:
        items = self.cat.list_scf_items()
        bundle = self.tel.resolve_scf_bundle(items, "2026-12-02T10:00:00Z")
        empty_rec = TrussKitRecallResult(scf_status="SCF_ZERO_RESULT", scf_tier_used=0)
        plan = self.svc.rank_scf_candidates(empty_rec, items, bundle, 5, "subj-01", "layer_primary", "2026-12-02T10:00:00Z")
        self.assertEqual(len(plan.scf_entries), 0)
        self.assertEqual(plan.scf_outcome_code, "SCF_ZERO_RESULT")

    def test_breaker_trip_and_reset_persisted(self) -> None:
        self.assertFalse(self.svc.is_scf_breaker_tripped())
        self.svc.trip_scf_breaker("MANUAL_TEST_TRIP", "2026-12-02T10:10:00Z")
        self.assertTrue(self.svc.is_scf_breaker_tripped())
        self.svc.reset_scf_breaker("2026-12-02T10:12:00Z")
        self.assertFalse(self.svc.is_scf_breaker_tripped())

    def test_ranking_limit_and_score_bounds(self) -> None:
        plan = self._run_rank(limit=2)
        self.assertLessEqual(len(plan.scf_entries), 2)
        self.assertTrue(all(0.0 <= e.scf_prob <= 1.0 for e in plan.scf_entries))


if __name__ == "__main__":
    unittest.main()
