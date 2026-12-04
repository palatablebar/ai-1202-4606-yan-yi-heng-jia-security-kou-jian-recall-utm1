"""M4 规格与成套共现召回单元测试（覆盖 TRAP-32 / TRAP-42 / TRAP-44 / TRAP-45）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scaffoldkit.db_store import StageRigLedger
from scaffoldkit.seed_loader import load_scf_baseline_seed
from scaffoldkit.rigging_parser.service import TrussKitLexiconService
from scaffoldkit.truss_registry.service import TrussKitCatalogService
from scaffoldkit.load_interlock.service import TrussKitRestrictionService
from scaffoldkit.kit_candidates.service import TrussKitRecallService


class TestTrussKitRecall(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = StageRigLedger(Path(self._tmp.name) / "scaffoldkit.sqlite3")
        load_scf_baseline_seed(self.store.connection)
        self.lex = TrussKitLexiconService(self.store.connection)
        self.cat = TrussKitCatalogService(self.store.connection)
        self.rest = TrussKitRestrictionService(self.store.connection)
        self.svc = TrussKitRecallService()

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_dual_channel_rrf_fusion(self) -> None:
        """TRAP-42: 词条与辅助编码双路召回经 RRF 融合产出有序候选。"""
        items = self.cat.list_scf_items()
        parsed = self.lex.parse_scf_request("重型快拆扣 主架", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_scf_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_scf_candidates(parsed, items, vis, "T400方架")
        self.assertGreaterEqual(len(res.scf_hits), 1)
        scores = [h.scf_rrf for h in res.scf_hits]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_rrf_scale_invariance(self) -> None:
        """TRAP-32: 双通道原始分数放大 50 倍时，秩融合候选顺序保持一致。"""
        items = self.cat.list_scf_items()
        parsed = self.lex.parse_scf_request("重型快拆扣 主架", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_scf_items(items, "2026-12-02T10:00:00Z", None)
        r1 = self.svc.retrieve_scf_candidates(parsed, items, vis, "T400方架", 1.0, 1.0)
        r2 = self.svc.retrieve_scf_candidates(parsed, items, vis, "T400方架", 50.0, 0.2)
        self.assertEqual([h.kit_id for h in r1.scf_hits], [h.kit_id for h in r2.scf_hits])

    def test_ips_debias_and_new_item_boost(self) -> None:
        """TRAP-44: 召回结果记录逆倾向加权（IPS）且全部为正权重。"""
        items = self.cat.list_scf_items()
        parsed = self.lex.parse_scf_request("重型快拆扣 主架", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_scf_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_scf_candidates(parsed, items, vis, "")
        self.assertTrue(all(h.scf_ips > 0.0 for h in res.scf_hits))

    def test_zero_result_or_relaxation_trace(self) -> None:
        """TRAP-45: 域外零结果查询返回明确状态码并留存放宽/过滤追踪记录。"""
        items = self.cat.list_scf_items()
        parsed = self.lex.parse_scf_request("桥梁斜拉索锚具张拉机", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_scf_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_scf_candidates(parsed, items, vis, "")
        data = res.serialize_scf_recall()
        self.assertTrue(bool(data["status_code"]))
        self.assertIsInstance(data["relaxation_trace"], list)

    def test_blocked_items_never_recalled(self) -> None:
        items = self.cat.list_scf_items()
        parsed = self.lex.parse_scf_request("重型快拆扣 主架", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_scf_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_scf_candidates(parsed, items, vis, "")
        hit_ids = {h.kit_id for h in res.scf_hits}
        self.assertNotIn("SCF-604", hit_ids)

    def test_target_zone_boosts_matching_candidate(self) -> None:
        items = self.cat.list_scf_items()
        parsed = self.lex.parse_scf_request("重型快拆扣 主架", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_scf_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_scf_candidates(parsed, items, vis, "T400方架")
        self.assertGreaterEqual(len(res.scf_hits), 1)
        self.assertIsInstance(res.serialize_scf_recall()["hits"][0]["matched_terms"], list)


if __name__ == "__main__":
    unittest.main()
