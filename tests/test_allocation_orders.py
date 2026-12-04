"""M8 配货单台账、授权闸门、撤权换人交接与退货故障降权的验收测试。

覆盖任务条款：
- 从既有召回入口为各舞台产出可核验配货单；
- 不同桁架断面/配货上限并发并发出单，同批扣件分别编号、旧单不覆盖；
- 器材员授权超期/撤销时配货查询与回执核验均被拦下；
- 撤权后在途单可凭旧单仍能证明的配货条件换人交接；
- 有效回执的退货/故障报告使对应扣件后续排序降权，重试不重复扣分。
"""

from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stdout
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from scaffoldkit.cli import run_scf_cli
from scaffoldkit.db_store import StageRigLedger
from scaffoldkit.http_app import create_scf_http_server
from scaffoldkit.pipeline import KitDispatchPipeline
from scaffoldkit.seed_loader import load_scf_baseline_seed
from scaffoldkit.operator_auth import TrussKitOperatorAuthError
from scaffoldkit.handover_log.service import TrussKitStaleReceiptError
from scaffoldkit.allocation_orders.service import (
    TrussKitAllocationOrderNotFoundError,
    TrussKitOrderNotTransferableError,
)

QUERY = "重型快拆扣 主架"
AT = "2026-12-02T10:00:00Z"
LATER = "2026-12-02T11:00:00Z"
EVEN_LATER = "2026-12-02T12:00:00Z"


class TestAllocationOrderPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "scaffoldkit_m8.sqlite3"
        self.store = StageRigLedger(self.db_path)
        load_scf_baseline_seed(self.store.connection)
        self.pipe = KitDispatchPipeline(self.store)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def grant(self, user_id: str, *, revoked: bool = False, win_end: str = "2027-01-01T00:00:00Z",
              win_start: str = "2026-01-01T00:00:00Z", at: str = AT) -> None:
        self.pipe.upsert_scf_grant(
            {
                "user_id": user_id,
                "tenant": "touring-stage",
                "role": "stage_equipment_officer",
                "win_start": win_start,
                "win_end": win_end,
                "revoked": revoked,
            },
            at,
        )

    def issue(self, **overrides: Any) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "query_text": QUERY,
            "at": AT,
            "zone": "T400方架",
            "stage": "主舞台",
            "cap": 2,
            "operator_id": "officer-a",
        }
        params.update(overrides)
        return self.pipe.issue_scf_allocation_order(**params)

    def test_issue_verifiable_order_from_recall_entry_and_reload(self) -> None:
        """从召回链路出单：单号、行快照、摘要与实时核验齐备，重启连接可回读。"""
        self.grant("officer-a")
        order = self.issue()
        self.assertTrue(order["order_id"].startswith("ORD-"))
        self.assertGreaterEqual(order["order_seq"], 1)
        self.assertEqual(order["stage"], "主舞台")
        self.assertEqual(order["truss_profile"], "T400方架")
        self.assertEqual(order["cap"], 2)
        self.assertEqual([ln["kit_id"] for ln in order["lines"]], ["SCF-602", "SCF-601"])
        self.assertEqual(order["item_ids"], ["SCF-602", "SCF-601"])
        self.assertTrue(order["order_digest"])
        self.assertTrue(order["receipt_id"].startswith("HND-"))
        self.assertTrue(order["verification"]["valid"])
        self.assertEqual(order["verification"]["block_reason"], "SCF_ORDER_EVIDENCE_PROVEN")
        self.assertIn("ORDER_DIGEST_INTEGRITY", [c["code"] for c in order["proven_conditions"]])

        reopened = StageRigLedger(self.db_path)
        try:
            pipe2 = KitDispatchPipeline(reopened)
            got = pipe2.get_scf_allocation_order(order["order_id"], at=AT)
            self.assertEqual(got["order"]["order_digest"], order["order_digest"])
            self.assertTrue(got["verification"]["transferable"])
            self.assertEqual(len(got["order"]["lines"]), 2)
        finally:
            reopened.close()

    def test_distinct_numbers_for_profile_and_cap_even_with_same_batch(self) -> None:
        """不同断面/配货上限并发出单，即使选中同批扣件也分别编号，旧单保留。"""
        self.grant("officer-a")
        o_cap2 = self.issue(cap=2)
        o_cap5 = self.issue(cap=5)  # T400 可见候选只有 602/601，选批相同
        o_other_profile = self.issue(zone="T300三角架", stage="侧翼舞台", cap=5)

        self.assertNotEqual(o_cap2["order_id"], o_cap5["order_id"])
        self.assertNotEqual(o_cap2["order_id"], o_other_profile["order_id"])
        self.assertEqual([ln["kit_id"] for ln in o_cap2["lines"]], [ln["kit_id"] for ln in o_cap5["lines"]])
        self.assertEqual([ln["kit_id"] for ln in o_other_profile["lines"]], ["SCF-605"])
        self.assertEqual(o_cap2["order_seq"] + 1, o_cap5["order_seq"])
        self.assertEqual(o_cap5["order_seq"] + 1, o_other_profile["order_seq"])

        # 同一参数重复出单同样新增编号，绝不覆盖
        o_repeat = self.issue(cap=2)
        all_ids = {o_cap2["order_id"], o_cap5["order_id"], o_other_profile["order_id"], o_repeat["order_id"]}
        self.assertEqual(len(all_ids), 4)
        listing = self.pipe.list_scf_allocation_orders(limit=50)
        self.assertEqual(listing["count"], 4)
        self.assertEqual(self.pipe.get_scf_allocation_order(o_cap2["order_id"])["order"]["cap"], 2)
        self.assertEqual(self.pipe.get_scf_allocation_order(o_cap5["order_id"])["order"]["cap"], 5)
        self.assertEqual(
            self.pipe.get_scf_allocation_order(o_repeat["order_id"])["order"]["order_id"],
            o_repeat["order_id"],
        )

    def test_concurrent_issuance_allocates_unique_numbers(self) -> None:
        """多线程同一时刻并发出单：全部成功且单号唯一、落库行数一致。"""
        self.grant("officer-b")
        ids: list[str] = []
        errors: list[BaseException] = []
        id_lock = threading.Lock()

        def worker(idx: int) -> None:
            try:
                cap = 2 if idx % 2 == 0 else 5
                order = self.pipe.issue_scf_allocation_order(
                    query_text=QUERY, at=AT, zone="T400方架", cap=cap, operator_id="officer-b"
                )
                with id_lock:
                    ids.append(order["order_id"])
            except BaseException as exc:  # noqa: BLE001 - 测试需要收集并发错误
                errors.append(exc)

        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(worker, range(16)))
        self.assertEqual(errors, [])
        self.assertEqual(len(ids), 16)
        self.assertEqual(len(set(ids)), 16)
        self.assertEqual(self.pipe.list_scf_allocation_orders(limit=100)["count"], 16)

    def test_operator_expired_or_revoked_blocks_query_and_receipt_verify(self) -> None:
        """授权超期/撤销：配货查询、配货单查询、回执核验、反馈全部硬拦。"""
        self.grant("good-officer")
        q = self.pipe.execute_scf_query(QUERY, at=AT, zone="T400方架", user_id="good-officer")
        rid = q["receipt"]["receipt_id"]
        order = self.issue(operator_id="good-officer")

        self.grant("expired-officer", win_end="2026-11-30T00:00:00Z")
        self.grant("revoked-officer", revoked=True)

        for bad, reason in (
            ("expired-officer", "SCF_OPERATOR_AUTH_EXPIRED"),
            ("revoked-officer", "SCF_OPERATOR_REVOKED"),
        ):
            with self.assertRaises(TrussKitOperatorAuthError) as ctx:
                self.pipe.execute_scf_query(QUERY, at=AT, user_id=bad)
            self.assertEqual(ctx.exception.scf_reason_code, reason)

            with self.assertRaises(TrussKitOperatorAuthError):
                self.pipe.list_scf_allocation_orders(operator_id=bad, at=AT)

            with self.assertRaises(TrussKitOperatorAuthError):
                self.pipe.get_scf_allocation_order(order["order_id"], at=AT, operator_id=bad)

            with self.assertRaises(TrussKitOperatorAuthError):
                self.pipe.verify_scf_allocation_order(order["order_id"], at=AT, operator_id=bad)

            with self.assertRaises(TrussKitOperatorAuthError):
                self.pipe.verify_scf_receipt(rid, operator_id=bad, at=AT)

            with self.assertRaises(TrussKitOperatorAuthError):
                self.pipe.submit_scf_feedback(rid, "note", LATER, operator_id=bad)

            with self.assertRaises(TrussKitOperatorAuthError):
                self.pipe.issue_scf_allocation_order(
                    query_text=QUERY, at=AT, zone="T400方架", operator_id=bad
                )

        # 左闭右开边界：起点生效、终点超期
        self.grant("boundary-start", win_start=AT, win_end="2027-01-01T00:00:00Z", at=AT)
        decision = self.pipe.scf_restriction.authorize_scf_operator("boundary-start", AT)
        self.assertTrue(decision.scf_authorized)
        self.grant("boundary-end", win_start="2026-01-01T00:00:00Z", win_end=AT, at=AT)
        with self.assertRaises(TrussKitOperatorAuthError) as ctx:
            self.pipe.scf_restriction.authorize_scf_operator("boundary-end", AT)
        self.assertEqual(ctx.exception.scf_reason_code, "SCF_OPERATOR_AUTH_EXPIRED")

    def test_handover_after_revocation_uses_provable_order_conditions(self) -> None:
        """A 撤权后，旧单仍能证明六项配货条件时可换人交接给有效授权的 B。"""
        self.grant("officer-a")
        self.grant("officer-b")
        order = self.issue(operator_id="officer-a")
        oid = order["order_id"]

        # A 被撤销（授权写入会推进 restriction 世代位，但不改变实物禁售规则）
        self.grant("officer-a", revoked=True, at=LATER)

        result = self.pipe.handover_scf_allocation_order(
            oid, to_operator_id="officer-b", at=LATER, note="A 撤权，B 接续交接"
        )
        self.assertTrue(result["transferable"])
        self.assertEqual(result["block_reason"], "SCF_ORDER_EVIDENCE_PROVEN")
        self.assertEqual(result["to_operator_id"], "officer-b")
        self.assertEqual(result["from_operator_id"], "officer-a")
        self.assertEqual(result["order"]["assignee_id"], "officer-b")
        self.assertEqual(result["order"]["handover_count"], 1)
        proven_codes = {c["code"] for c in result["proven_conditions"]}
        self.assertIn("ORDER_DIGEST_INTEGRITY", proven_codes)
        self.assertIn("LINE_RESTRICTION_CLEAR", proven_codes)
        self.assertIn("RESTRICTION_RULES_FINGERPRINT_MATCH", proven_codes)

        events = self.pipe.list_scf_handover_events(oid)
        self.assertEqual(events["count"], 1)
        self.assertEqual(events["handover_events"][0]["to_operator_id"], "officer-b")

        # 重启后交接链与持有人仍然可读
        reopened = StageRigLedger(self.db_path)
        try:
            pipe2 = KitDispatchPipeline(reopened)
            got = pipe2.get_scf_allocation_order(oid, at=LATER, operator_id="officer-b")
            self.assertEqual(got["order"]["assignee_id"], "officer-b")
            self.assertTrue(got["verification"]["transferable"])
            self.assertEqual(pipe2.list_scf_handover_events(oid)["count"], 1)
        finally:
            reopened.close()

    def test_handover_chain_can_change_holder_again(self) -> None:
        """交接可链式发生：B 接 A 后再交给 C，事件全部追加、单号不变。"""
        self.grant("officer-a")
        self.grant("officer-b")
        self.grant("officer-c")
        order = self.issue(operator_id="officer-a")
        oid = order["order_id"]
        self.pipe.handover_scf_allocation_order(oid, "officer-b", LATER)
        result_c = self.pipe.handover_scf_allocation_order(oid, "officer-c", EVEN_LATER, note="B 转 C")
        self.assertEqual(result_c["order"]["assignee_id"], "officer-c")
        self.assertEqual(result_c["order"]["handover_count"], 2)
        events = self.pipe.list_scf_handover_events(oid)
        self.assertEqual([e["to_operator_id"] for e in events["handover_events"]], ["officer-b", "officer-c"])
        self.assertEqual(
            self.pipe.get_scf_allocation_order(oid)["order"]["order_id"], oid
        )

    def test_handover_blocked_when_old_order_conditions_no_longer_hold(self) -> None:
        """旧单内扣件在交接时点被新禁售规则命中：证据不足，拒绝交接且不写事件。"""
        self.grant("officer-a")
        self.grant("officer-b")
        order = self.issue(operator_id="officer-a")
        oid = order["order_id"]

        self.pipe.set_scf_restriction(
            {
                "item_id": "SCF-601",
                "reason": "NDT_INSPECTION_OVERDUE",
                "win_start": "2026-12-02T10:30:00Z",
                "win_end": "2026-12-02T13:00:00Z",
                "suspended": True,
            },
            "2026-12-02T10:30:00Z",
        )
        with self.assertRaises(TrussKitOrderNotTransferableError) as ctx:
            self.pipe.handover_scf_allocation_order(oid, "officer-b", LATER)
        assessment = ctx.exception.scf_assessment.serialize_scf_assessment()
        self.assertFalse(assessment["transferable"])
        self.assertIn("LINE_RESTRICTION_CLEAR", assessment["block_reason"])

        # 拦截后不得产生交接事件，旧单持有人/次数不变
        self.assertEqual(self.pipe.list_scf_handover_events(oid)["count"], 0)
        got = self.pipe.get_scf_allocation_order(oid)
        self.assertEqual(got["order"]["assignee_id"], "")
        self.assertEqual(got["order"]["handover_count"], 0)

    def test_handover_to_unauthorized_target_is_blocked(self) -> None:
        self.grant("officer-a")
        self.grant("revoked-b", revoked=True)
        self.grant("expired-c", win_end="2026-11-30T00:00:00Z")
        order = self.issue(operator_id="officer-a")
        for bad, reason in (
            ("revoked-b", "SCF_OPERATOR_REVOKED"),
            ("expired-c", "SCF_OPERATOR_AUTH_EXPIRED"),
            ("ghost", "SCF_OPERATOR_GRANT_NOT_FOUND"),
        ):
            with self.assertRaises(TrussKitOperatorAuthError) as ctx:
                self.pipe.handover_scf_allocation_order(order["order_id"], bad, LATER)
            self.assertEqual(ctx.exception.scf_reason_code, reason)

    def test_missing_order_raises_not_found(self) -> None:
        with self.assertRaises(TrussKitAllocationOrderNotFoundError):
            self.pipe.get_scf_allocation_order("ORD-DOES-NOT-EXIST", at=AT)
        self.grant("officer-a")
        with self.assertRaises(TrussKitAllocationOrderNotFoundError):
            self.pipe.handover_scf_allocation_order("ORD-DOES-NOT-EXIST", "officer-a", LATER)

    def test_valid_receipt_fault_downweights_and_retry_is_idempotent(self) -> None:
        """有效回执报 SCF-602 退货故障：首次扣分、重试不重复扣分，后续排序降权换位。"""
        q = self.pipe.execute_scf_query(QUERY, at=AT, zone="T400方架", limit=5)
        rid = q["receipt"]["receipt_id"]
        self.assertEqual([e["kit_id"] for e in q["approved_kits"]], ["SCF-602", "SCF-601"])

        fb1 = self.pipe.submit_scf_feedback(
            rid, "SCF-602 退货故障 卡扣断裂", LATER, payload={"kit_id": "SCF-602"}
        )
        self.assertEqual(fb1["penalties_recorded"], 1)
        self.assertEqual(fb1["penalties_deduped"], 0)
        self.assertEqual(fb1["penalty_points_by_kit"], {"SCF-602": 1.0})

        # 同一报告重试（含结构化别名载体）不得重复扣分
        fb2 = self.pipe.submit_scf_feedback(
            rid, "SCF-602 退货故障 卡扣断裂", LATER, payload={"kit_id": "SCF-602"}
        )
        self.assertEqual(fb2["penalties_recorded"], 0)
        self.assertEqual(fb2["penalties_deduped"], 1)
        self.assertEqual(fb2["penalty_points_by_kit"], {"SCF-602": 1.0})
        self.assertEqual(len(self.pipe.scf_penalties.list_scf_penalties("SCF-602")), 1)

        # 后续配货排序中 SCF-602 被降权，SCF-601 升到首位
        q2 = self.pipe.execute_scf_query(QUERY, at=LATER, zone="T400方架", limit=5)
        ranked = q2["approved_kits"]
        self.assertEqual([e["kit_id"] for e in ranked], ["SCF-601", "SCF-602"])
        penalized = next(e for e in ranked if e["kit_id"] == "SCF-602")
        self.assertEqual(penalized["penalty_adjustment"], 1.0)
        self.assertLess(penalized["final_score"], next(e for e in ranked if e["kit_id"] == "SCF-601")["final_score"])
        self.assertIn("SCF_FAULT_RETURN_PENALIZED", penalized["decision_reason"])

        # 重启后降权台账仍生效
        reopened = StageRigLedger(self.db_path)
        try:
            pipe2 = KitDispatchPipeline(reopened)
            q3 = pipe2.execute_scf_query(QUERY, at=LATER, zone="T400方架", limit=5)
            self.assertEqual([e["kit_id"] for e in q3["approved_kits"]], ["SCF-601", "SCF-602"])
            self.assertEqual(pipe2.scf_penalties.load_scf_penalty_map().get("SCF-602"), 1.0)
        finally:
            reopened.close()

    def test_structured_reports_and_keyword_parsing_record_each_kit_once(self) -> None:
        """结构化 reports 列表与备注关键词解析都能落账，同一事件键去重。"""
        q = self.pipe.execute_scf_query(QUERY, at=LATER, zone="", limit=5)
        rid = q["receipt"]["receipt_id"]
        res = self.pipe.submit_scf_feedback(
            rid, "多件异常", LATER,
            payload={"reports": [
                {"kit_id": "SCF-603", "kind": "fault", "reason": "灯桥钢丝绳断丝"},
                {"kit_id": "SCF-605", "report_type": "return", "reason": "侧翼扣退货"},
            ]},
        )
        self.assertEqual(res["penalties_recorded"], 2)
        self.assertEqual(res["penalty_points_by_kit"]["SCF-603"], 1.0)
        self.assertEqual(res["penalty_points_by_kit"]["SCF-605"], 1.0)

        # 备注文本路径：关键词 + SCF 编号
        res2 = self.pipe.submit_scf_feedback(rid, "SCF-601 故障开裂", LATER)
        self.assertEqual(res2["penalties_recorded"], 1)
        self.assertIn("SCF-601", res2["penalty_points_by_kit"])

        # 重试结构化批次不新增
        res3 = self.pipe.submit_scf_feedback(
            rid, "多件异常", LATER,
            payload={"reports": [
                {"kit_id": "SCF-603", "kind": "fault"},
                {"kit_id": "SCF-605", "report_type": "return"},
            ]},
        )
        self.assertEqual(res3["penalties_recorded"], 0)
        self.assertEqual(res3["penalties_deduped"], 2)

    def test_stale_receipt_feedback_still_rejected_before_penalty(self) -> None:
        """既有 TRAP-35 契约不变：世代漂移的陈旧回执反馈仍 409/异常，不产生降权。"""
        q = self.pipe.execute_scf_query(QUERY, at=AT, zone="T400方架")
        rid = q["receipt"]["receipt_id"]
        self.pipe.upsert_scf_lexicon_rule(
            {"rule_id": "L-M8-STALE", "source": "M8变更词", "canonical": "M8规范词",
             "priority": 11, "equiv_group": "m8", "eff_start": "2026-01-01T00:00:00Z",
             "eff_end": "2027-01-01T00:00:00Z"},
            LATER,
        )
        with self.assertRaises(TrussKitStaleReceiptError):
            self.pipe.submit_scf_feedback(rid, "SCF-602 故障", LATER, payload={"kit_id": "SCF-602"})
        self.assertEqual(self.pipe.scf_penalties.list_scf_penalties(), [])


class TestAllocationOrderHttpApi(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "scaffoldkit_m8_http.sqlite3"
        self.store = StageRigLedger(self.db_path)
        load_scf_baseline_seed(self.store.connection)
        self.pipe = KitDispatchPipeline(self.store)
        self.server = create_scf_http_server("127.0.0.1", 0, self.pipe)
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2.0)
        self.store.close()
        self._tmp.cleanup()

    def _http(self, method: str, path: str, body: Optional[Dict[str, Any]] = None,
              headers: Optional[Dict[str, str]] = None) -> Tuple[int, Dict[str, Any]]:
        if "?" in path:
            base, query = path.split("?", 1)
            path = base + "?" + urllib.parse.urlencode(urllib.parse.parse_qsl(query, keep_blank_values=True))
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req_headers = {"Content-Type": "application/json"} if data is not None else {}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                return int(resp.status), json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return int(err.code), json.loads(err.read().decode("utf-8"))

    def _grant(self, uid: str, **kw: Any) -> None:
        st, res = self._http("POST", "/api/v1/grants", {
            "user_id": uid, "tenant": "t", "role": "stage_equipment_officer",
            "win_start": "2026-01-01T00:00:00Z", "win_end": "2027-01-01T00:00:00Z",
            "revoked": False, "at": AT, **kw,
        })
        self.assertEqual(st, 200, res)

    def test_routes_registered(self) -> None:
        st, routes = self._http("GET", "/routes")
        self.assertEqual(st, 200)
        paths = {r["path"] for r in routes["routes"]}
        self.assertIn("/api/v1/allocation-orders", paths)
        self.assertIn("/api/v1/orders", paths)
        self.assertTrue(any(p.endswith("/allocation-orders/<order_id>/handover") for p in paths))
        self.assertTrue(any(p.endswith("/receipts/<receipt_id>/reports") for p in paths))

    def test_http_order_crud_alias_and_verify(self) -> None:
        self._grant("http-officer-a")
        st, order = self._http("POST", "/api/v1/allocation-orders", {
            "query": QUERY, "at": AT, "stage": "主舞台", "truss_profile": "T400方架",
            "cap": 2, "operator_id": "http-officer-a",
        })
        self.assertEqual(st, 200, order)
        oid = order["order_id"]
        self.assertTrue(oid.startswith("ORD-"))
        self.assertTrue(order["verification"]["transferable"])

        st, detail = self._http("GET", f"/api/v1/allocation-orders/{oid}?at={AT}")
        self.assertEqual(st, 200)
        self.assertEqual(detail["order"]["order_id"], oid)

        st, listing = self._http("GET", "/api/v1/allocation-orders?stage=主舞台")
        self.assertEqual(st, 200)
        self.assertEqual(listing["count"], 1)

        st, verified = self._http("POST", f"/api/v1/allocation-orders/{oid}/verify", {"at": AT})
        self.assertEqual(st, 200)
        self.assertTrue(verified["valid"])

        # 别名路由 /api/v1/orders
        st, alias_order = self._http("POST", "/api/v1/orders", {
            "query": QUERY, "at": AT, "zone": "T300三角架", "limit": 5, "user_id": "http-officer-a",
        })
        self.assertEqual(st, 200, alias_order)
        self.assertNotEqual(alias_order["order_id"], oid)
        st, alias_detail = self._http("GET", f"/api/v1/orders/{alias_order['order_id']}")
        self.assertEqual(st, 200)
        self.assertEqual(alias_detail["order"]["truss_profile"], "T300三角架")

        st, missing = self._http("GET", "/api/v1/allocation-orders/ORD-MISSING")
        self.assertEqual(st, 404)
        self.assertEqual(missing["error"], "SCF_ALLOCATION_ORDER_NOT_FOUND")

    def test_http_concurrent_orders_distinct_and_preserved(self) -> None:
        self._grant("http-concurrent")
        results: list[Tuple[int, str, int]] = []
        lock = threading.Lock()

        def worker(idx: int) -> None:
            body = {"query": QUERY, "at": AT, "operator_id": "http-concurrent",
                    "truss_profile": "T400方架", "cap": 2 if idx % 2 == 0 else 5}
            st, res = self._http("POST", "/api/v1/allocation-orders", body)
            with lock:
                results.append((st, str(res.get("order_id", "")), int(body["cap"])))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertTrue(all(st == 200 for st, _, _ in results))
        ids = [oid for _, oid, _ in results]
        self.assertEqual(len(set(ids)), 12)
        for st, oid, cap in results:
            got_st, got = self._http("GET", f"/api/v1/allocation-orders/{oid}")
            self.assertEqual(got_st, 200)
            self.assertEqual(got["order"]["cap"], cap)

    def test_http_expired_and_revoked_operator_blocked_everywhere(self) -> None:
        self._grant("http-expired", win_end="2026-11-30T00:00:00Z")
        self._grant("http-revoked", revoked=True)

        st, body = self._http("POST", "/api/v1/kits", {"query": QUERY, "at": AT, "user_id": "http-expired"})
        self.assertEqual(st, 403)
        self.assertEqual(body["reason_code"], "SCF_OPERATOR_AUTH_EXPIRED")

        st, body = self._http("POST", "/api/v1/kits", {"query": QUERY, "at": AT, "user_id": "http-revoked"})
        self.assertEqual(st, 403)
        self.assertEqual(body["reason_code"], "SCF_OPERATOR_REVOKED")

        st, body = self._http("POST", "/api/v1/allocation-orders", {
            "query": QUERY, "at": AT, "operator_id": "http-revoked",
        })
        self.assertEqual(st, 403)
        self.assertEqual(body["reason_code"], "SCF_OPERATOR_REVOKED")

        # 先匿名取一张有效回执，再用失效器材员核验 -> 403
        st, q = self._http("POST", "/api/v1/kits", {"query": QUERY, "at": AT, "zone": "T400方架"})
        self.assertEqual(st, 200)
        rid = q["receipt"]["receipt_id"]
        st, body = self._http("GET", f"/api/v1/receipts/{rid}?user_id=http-expired&at={AT}")
        self.assertEqual(st, 403)
        self.assertEqual(body["reason_code"], "SCF_OPERATOR_AUTH_EXPIRED")

        # 请求头载体同样生效
        st, body = self._http("GET", f"/api/v1/receipts/{rid}", headers={"X-Operator-Id": "http-revoked"})
        self.assertEqual(st, 403)
        self.assertEqual(body["reason_code"], "SCF_OPERATOR_REVOKED")

        # 无身份的既有核验契约不变
        st, chk = self._http("GET", f"/api/v1/receipts/{rid}?at={AT}")
        self.assertEqual(st, 200)
        self.assertTrue(chk["valid"])

    def test_http_handover_after_revocation_and_evidence_conflict(self) -> None:
        self._grant("http-officer-a")
        self._grant("http-officer-b")
        st, order = self._http("POST", "/api/v1/allocation-orders", {
            "query": QUERY, "at": AT, "zone": "T400方架", "cap": 2, "operator_id": "http-officer-a",
        })
        self.assertEqual(st, 200)
        oid = order["order_id"]

        st, _ = self._http("POST", "/api/v1/grants", {
            "user_id": "http-officer-a", "revoked": True, "at": LATER,
            "win_start": "2026-01-01T00:00:00Z", "win_end": "2027-01-01T00:00:00Z",
        })
        self.assertEqual(st, 200)

        st, ho = self._http("POST", f"/api/v1/allocation-orders/{oid}/handover", {
            "to_operator_id": "http-officer-b", "at": LATER, "note": "撤权交接",
        })
        self.assertEqual(st, 200, ho)
        self.assertTrue(ho["transferable"])
        self.assertEqual(ho["order"]["assignee_id"], "http-officer-b")
        st, events = self._http("GET", f"/api/v1/allocation-orders/{oid}/handover-events")
        self.assertEqual(st, 200)
        self.assertEqual(events["count"], 1)

        # 新单 + 新增禁售命中行内扣件 -> 交接 409 并带回证据评估
        st, order2 = self._http("POST", "/api/v1/allocation-orders", {
            "query": QUERY, "at": AT, "zone": "T400方架", "cap": 2, "operator_id": "http-officer-b",
        })
        self.assertEqual(st, 200)
        oid2 = order2["order_id"]
        st, _ = self._http("POST", "/api/v1/restrictions", {
            "item_id": "SCF-601", "reason": "NDT_INSPECTION_OVERDUE",
            "win_start": "2026-12-02T10:30:00Z", "win_end": "2026-12-02T13:00:00Z",
            "suspended": True, "at": "2026-12-02T10:30:00Z",
        })
        self.assertEqual(st, 200)
        st, blocked = self._http("POST", f"/api/v1/orders/{oid2}/handover", {
            "to_operator_id": "http-officer-b", "at": LATER,
        })
        self.assertEqual(st, 409)
        self.assertIn("LINE_RESTRICTION_CLEAR", blocked["assessment"]["block_reason"])

    def test_http_feedback_fault_downweight_idempotent(self) -> None:
        st, q = self._http("POST", "/api/v1/kits", {
            "query": QUERY, "at": LATER, "zone": "T400方架",
        })
        self.assertEqual(st, 200)
        rid = q["receipt"]["receipt_id"]

        st, fb1 = self._http("POST", f"/api/v1/receipts/{rid}/feedback", {
            "note": "SCF-602 退货故障", "at": LATER, "kit_id": "SCF-602",
        })
        self.assertEqual(st, 200, fb1)
        self.assertEqual(fb1["penalties_recorded"], 1)

        st, fb2 = self._http("POST", f"/api/v1/receipts/{rid}/reports", {
            "note": "SCF-602 退货故障", "at": LATER, "kit_id": "SCF-602",
        })
        self.assertEqual(st, 200)
        self.assertEqual(fb2["penalties_recorded"], 0)
        self.assertEqual(fb2["penalties_deduped"], 1)

        st, q2 = self._http("POST", "/api/v1/kits", {
            "query": QUERY, "at": LATER, "zone": "T400方架",
        })
        self.assertEqual(st, 200)
        self.assertEqual([k["kit_id"] for k in q2["approved_kits"]], ["SCF-601", "SCF-602"])


class TestAllocationOrderCli(unittest.TestCase):
    def test_cli_issue_list_handover_and_report_fault(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cli_db = str(Path(tmp) / "cli_m8.sqlite3")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = run_scf_cli([
                    "--db", cli_db, "issue-order",
                    "--query", QUERY, "--at", AT, "--stage", "CLI主舞台",
                    "--zone", "T400方架", "--cap", "2",
                    "--operator", "stage-officer-01",
                ])
            self.assertEqual(rc, 0)
            issued = json.loads(buf.getvalue())
            oid = issued["order_id"]
            self.assertTrue(oid.startswith("ORD-"))
            self.assertEqual([ln["kit_id"] for ln in issued["lines"]], ["SCF-602", "SCF-601"])

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = run_scf_cli(["--db", cli_db, "list-orders", "--operator", "stage-officer-01"])
            self.assertEqual(rc2, 0)
            listing = json.loads(buf2.getvalue())
            self.assertEqual(listing["count"], 1)
            self.assertEqual(listing["orders"][0]["order_id"], oid)

            buf3 = io.StringIO()
            with redirect_stdout(buf3):
                rc3 = run_scf_cli([
                    "--db", cli_db, "handover-order", "--order-id", oid,
                    "--to-operator", "stage-officer-02", "--at", LATER,
                    "--note", "CLI 换人交接",
                ])
            self.assertEqual(rc3, 0)
            handover = json.loads(buf3.getvalue())
            self.assertTrue(handover["transferable"])
            self.assertEqual(handover["order"]["assignee_id"], "stage-officer-02")

            # 失效器材员出单被 CLI 拦下，退出码 2 且输出结构化错误
            buf4 = io.StringIO()
            with redirect_stdout(buf4):
                rc4 = run_scf_cli([
                    "--db", cli_db, "issue-order", "--query", QUERY,
                    "--user-id", "officer-revoked-01",
                ])
            self.assertEqual(rc4, 2)
            err = json.loads(buf4.getvalue())
            self.assertEqual(err["reason_code"], "SCF_OPERATOR_REVOKED")

            # report-fault 走有效回执反馈并幂等
            buf5 = io.StringIO()
            with redirect_stdout(buf5):
                rc5 = run_scf_cli([
                    "--db", cli_db, "feedback", "--receipt-id", issued["receipt_id"],
                    "--note", "SCF-601 故障", "--at", LATER, "--kit-id", "SCF-601",
                    "--kind", "fault",
                ])
            self.assertEqual(rc5, 0)
            fb = json.loads(buf5.getvalue())
            self.assertEqual(fb["penalties_recorded"], 1)


if __name__ == "__main__":
    unittest.main()
