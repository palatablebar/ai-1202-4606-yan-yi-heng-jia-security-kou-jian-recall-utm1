"""M7 出库交接与失效审计单元测试（覆盖 TRAP-26 / TRAP-35 / TRAP-53）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scaffoldkit.db_store import StageRigLedger
from scaffoldkit.seed_loader import load_scf_baseline_seed
from scaffoldkit.rigging_parser.service import TrussKitLexiconService
from scaffoldkit.truss_registry.service import TrussKitCatalogService
from scaffoldkit.load_interlock.service import TrussKitRestrictionService
from scaffoldkit.kit_candidates.service import TrussKitRecallService
from scaffoldkit.fatigue_metrics.service import TrussKitTelemetryService
from scaffoldkit.bundle_ranker.service import TrussKitRankerService
from scaffoldkit.handover_log.service import TrussKitAuditService, TrussKitStaleReceiptError


class TestTrussKitAudit(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "scaffoldkit.sqlite3"
        self.store = StageRigLedger(self.db_path)
        load_scf_baseline_seed(self.store.connection)
        self.lex = TrussKitLexiconService(self.store.connection)
        self.cat = TrussKitCatalogService(self.store.connection)
        self.rest = TrussKitRestrictionService(self.store.connection)
        self.recall = TrussKitRecallService()
        self.tel = TrussKitTelemetryService(self.store.connection)
        self.ranker = TrussKitRankerService(self.store.connection)
        self.svc = TrussKitAuditService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def _issue_sample(self, export_path: Path | None = None):
        items = self.cat.list_scf_items()
        parsed = self.lex.parse_scf_request("重型快拆扣 主架", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_scf_items(items, "2026-12-02T10:00:00Z", None)
        rec = self.recall.retrieve_scf_candidates(parsed, items, vis, "T400方架")
        bundle = self.tel.resolve_scf_bundle(items, "2026-12-02T10:00:00Z")
        plan = self.ranker.rank_scf_candidates(rec, items, bundle, 5, "subj-audit", "layer_a", "2026-12-02T10:00:00Z")
        return self.svc.issue_scf_receipt(
            parsed, vis, plan, self.cat.current_scf_cat_gen(), bundle.scf_tel_gen, "2026-12-02T10:00:00Z", export_path
        )

    def test_atomic_receipt_export_and_reload(self) -> None:
        """TRAP-26: 原子 JSON 导出回执且重建数据库连接后可完整回读。"""
        out_file = Path(self._tmp.name) / "receipt_export.json"
        slip = self._issue_sample(export_path=out_file)
        self.assertTrue(out_file.is_file())
        exported = json.loads(out_file.read_text(encoding="utf-8"))
        self.assertEqual(exported["receipt_id"], slip.scf_receipt_id)
        reopened = StageRigLedger(self.db_path)
        try:
            reloaded = TrussKitAuditService(reopened.connection).load_scf_receipt(slip.scf_receipt_id)
            self.assertIsNotNone(reloaded)
            self.assertEqual(reloaded.scf_edition_digest, slip.scf_edition_digest)
        finally:
            reopened.close()

    def test_stale_receipt_rejected_after_mutation(self) -> None:
        """TRAP-35: 上游词典变更推进世代后，沿用旧回执提交反馈立即触发陈旧异常。"""
        slip = self._issue_sample()
        self.lex.upsert_scf_rule(
            {
                "rule_id": "L-MUT-01",
                "source": "变更验证词",
                "canonical": "新版标准词",
                "priority": 12,
                "equiv_group": "grp-mut",
                "eff_start": "2026-01-01T00:00:00Z",
                "eff_end": "2027-01-01T00:00:00Z",
            },
            "2026-12-02T10:30:00Z",
        )
        chk = self.svc.verify_scf_receipt(slip.scf_receipt_id)
        self.assertFalse(chk.scf_valid)
        self.assertIn("lexicon", chk.scf_mismatched)
        with self.assertRaises(TrussKitStaleReceiptError):
            self.svc.submit_scf_feedback(slip.scf_receipt_id, "stale-note", "2026-12-02T10:35:00Z")

    def test_edition_vector_propagation(self) -> None:
        """TRAP-53: 限制项更新推进 restriction 世代并反映在四维版本向量中。"""
        ed0 = self.svc.read_scf_editions()
        self.rest.set_scf_restriction(
            {
                "item_id": "SCF-601",
                "reason": "SCF_PROP_TEST",
                "win_start": "2026-05-01T00:00:00Z",
                "win_end": "2026-12-31T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T10:20:00Z",
        )
        ed1 = self.svc.read_scf_editions()
        self.assertEqual(ed1.scf_res_g, ed0.scf_res_g + 1)

    def test_feedback_accepted_on_live_receipt(self) -> None:
        slip = self._issue_sample()
        res = self.svc.submit_scf_feedback(slip.scf_receipt_id, "confirm_ok", "2026-12-02T10:05:00Z")
        self.assertTrue(res["accepted"])
        self.assertEqual(res["feedback_count"], 1)

    def test_missing_receipt_returns_not_found(self) -> None:
        chk = self.svc.verify_scf_receipt("HND-MISSING-000")
        self.assertFalse(chk.scf_valid)
        self.assertEqual(chk.scf_block_reason, "SCF_RECEIPT_NOT_FOUND")

    def test_receipt_digest_deterministic(self) -> None:
        s1 = self._issue_sample()
        s2 = self._issue_sample()
        self.assertEqual(s1.scf_edition_digest, s2.scf_edition_digest)
        self.assertEqual(s1.scf_receipt_id, s2.scf_receipt_id)


if __name__ == "__main__":
    unittest.main()
