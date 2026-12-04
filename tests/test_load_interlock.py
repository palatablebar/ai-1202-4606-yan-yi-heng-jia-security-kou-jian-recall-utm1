"""M3 探伤超期与荷载禁租单元测试（覆盖 TRAP-19 / TRAP-43）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scaffoldkit.db_store import StageRigLedger
from scaffoldkit.seed_loader import load_scf_baseline_seed
from scaffoldkit.truss_registry.service import TrussKitCatalogService
from scaffoldkit.load_interlock.service import TrussKitRestrictionService


class TestTrussKitRestriction(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = StageRigLedger(Path(self._tmp.name) / "scaffoldkit.sqlite3")
        load_scf_baseline_seed(self.store.connection)
        self.cat = TrussKitCatalogService(self.store.connection)
        self.svc = TrussKitRestrictionService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_half_open_window_boundary(self) -> None:
        """TRAP-19: 左闭右开有效窗 [start, end) 在起点生效、终点精确释放。"""
        self.svc.set_scf_restriction(
            {
                "item_id": "SCF-601",
                "reason": "SCF_WINDOW_TEST",
                "win_start": "2026-12-02T11:00:00Z",
                "win_end": "2026-12-02T12:00:00Z",
                "suspended": True,
            },
            "2026-12-02T11:50:00Z",
        )
        items = self.cat.list_scf_items()
        vis_start = self.svc.evaluate_scf_items(items, "2026-12-02T11:00:00Z", None)
        vis_end = self.svc.evaluate_scf_items(items, "2026-12-02T12:00:00Z", None)
        self.assertNotIn("SCF-601", vis_start.scf_visible_ids)
        self.assertIn("SCF-601", vis_end.scf_visible_ids)

    def test_restriction_survives_catalog_restore(self) -> None:
        """TRAP-43: 独立禁售约束不随目录回滚至旧世代而复活已禁售项。"""
        valid_rows = [{'item_id': 'SCF-606', 'title': '50mm铝桁架旋转双扣件 9kN 黑氧化舞台版', 'zone': 'T400方架', 'code': 'SWV-50-90B', 'tags': ['50mm铝桁架旋转双扣件', '主架', '黑氧化', '巡演'], 'base_metric': 9.1, 'base_score': 0.9, 'exposure_pos': 3, 'is_new': True, 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}]
        self.cat.stage_scf_batch("b-r1", valid_rows, "2026-12-02T11:00:00Z")
        self.cat.publish_scf_batch("b-r1", 1, "2026-12-02T11:05:00Z")
        self.svc.set_scf_restriction(
            {
                "item_id": "SCF-601",
                "reason": "SCF_PERSISTENT_HOLD",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2027-01-01T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T11:06:00Z",
        )
        self.cat.restore_scf_generation(1, 2, "2026-12-02T11:07:00Z")
        vis = self.svc.evaluate_scf_items(self.cat.list_scf_items(), "2026-12-02T11:08:00Z", None)
        self.assertNotIn("SCF-601", vis.scf_visible_ids)
        self.assertNotIn("SCF-604", vis.scf_visible_ids)

    def test_set_restriction_increments_generation(self) -> None:
        g0 = self.svc.current_scf_rest_gen()
        res = self.svc.set_scf_restriction(
            {
                "item_id": "SCF-601",
                "reason": "SCF_TEMP_BLOCK",
                "win_start": "2026-02-01T00:00:00Z",
                "win_end": "2026-12-31T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T10:00:00Z",
        )
        self.assertEqual(res["restriction_generation"], g0 + 1)

    def test_release_restriction_restores_visibility(self) -> None:
        self.svc.set_scf_restriction(
            {
                "item_id": "SCF-604",
                "reason": "SCF_RELEASED",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2027-01-01T00:00:00Z",
                "suspended": False,
            },
            "2026-12-02T10:00:00Z",
        )
        vis = self.svc.evaluate_scf_items(self.cat.list_scf_items(), "2026-12-02T10:10:00Z", None)
        self.assertIn("SCF-604", vis.scf_visible_ids)

    def test_grant_expiry_and_revocation(self) -> None:
        self.svc.upsert_scf_grant(
            {
                "user_id": "auditor-temp",
                "tenant": "default",
                "role": "reviewer",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2026-12-31T00:00:00Z",
                "revoked": True,
            },
            "2026-12-02T10:00:00Z",
        )
        grant = self.svc.get_scf_grant("auditor-temp")
        self.assertIsNotNone(grant)
        vis = self.svc.evaluate_scf_items(self.cat.list_scf_items(), "2026-12-02T10:05:00Z", "auditor-temp")
        self.assertTrue(vis.scf_all_masked)
        self.assertEqual(len(vis.scf_visible_ids), 0)

    def test_invalid_restriction_window_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.set_scf_restriction(
                {
                    "item_id": "SCF-601",
                    "win_start": "2026-12-10T00:00:00Z",
                    "win_end": "2026-12-01T00:00:00Z",
                },
                "2026-12-02T10:00:00Z",
            )


if __name__ == "__main__":
    unittest.main()
