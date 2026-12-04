"""演艺桁架安全扣件召回结构化命令行接口（供本地调试与终端演示）。"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from scaffoldkit.db_store import StageRigLedger, resolve_scf_db_path
from scaffoldkit.http_app import create_scf_http_server
from scaffoldkit.pipeline import (
    TrussKitPipelineConflictError,
    TrussKitPipelineOperatorAuthError,
    TrussKitPipelineOrderNotTransferableError,
    TrussKitPipelineOrderNotFoundError,
    TrussKitPipelineStaleReceiptError,
    KitDispatchPipeline,
)
from scaffoldkit.seed_loader import load_scf_baseline_seed, load_scf_dirty_bundle


def _print_scf_json(payload: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _open_scf_runtime(db_arg: Optional[str], auto_seed: bool = True) -> tuple[StageRigLedger, KitDispatchPipeline]:
    db_path = resolve_scf_db_path(db_arg)
    store = StageRigLedger(db_path)
    if auto_seed:
        load_scf_baseline_seed(store.connection, force=False)
    return store, KitDispatchPipeline(store)


def build_scf_parser() -> argparse.ArgumentParser:
    """构建演艺桁架安全扣件召回子命令解析器。"""
    parser = argparse.ArgumentParser(
        prog="scaffoldkit",
        description="演艺桁架安全扣件召回 — 面向舞台工程器材主管的纯标准库后端工具",
    )
    parser.add_argument("--db", default=None, help="SQLite 数据库路径（默认读取 SCAFFOLDKIT_DB_PATH）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-db", help="初始化 SQLite WAL 表结构并装载基线样例数据")
    p_init.add_argument("--force", action="store_true", help="强制清空后重新装载基线数据")
    p_init.add_argument("--seed", default=None, help="自定义基线种子 JSON 路径")

    sub.add_parser("status", help="输出服务台账统计、四维世代与熔断开关状态")

    p_serve = sub.add_parser("serve", help="启动 ThreadingHTTPServer 在线接口服务")
    p_serve.add_argument("--host", default="0.0.0.0", help="监听主机地址")
    p_serve.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("SCAFFOLDKIT_PORT", str(18245))),
        help="监听端口（默认 18245）",
    )

    p_query = sub.add_parser("recall-kits", help="执行一次在线演艺桁架安全扣件召回并签发回执")
    p_query.add_argument("--query", required=True, help="待处理业务查询文本")
    p_query.add_argument("--at", default="2026-12-02T10:00:00Z", help="评估时间戳（ISO-8601 UTC）")
    p_query.add_argument("--zone", default="", help="目标业务分区（truss_profile）")
    p_query.add_argument("--limit", type=int, default=5, help="最大返回条数")
    p_query.add_argument("--user-id", default=None, help="访问授权用户标识")
    p_query.add_argument("--subject-id", default="", help="实验分流主体标识")
    p_query.add_argument("--layer", default="", help="互斥实验层名")
    p_query.add_argument("--history", action="append", default=[], help="多轮会话历史上下文（可多次传入）")
    p_query.add_argument("--export-receipt", default=None, help="原子导出回执 JSON 文件路径")

    p_dirty = sub.add_parser("demo-dirty", help="演练脏查询退化、零结果轨迹与坏行隔离暂存")
    p_dirty.add_argument("--bundle", default=None, help="脏数据演练包 JSON 路径")

    p_stage = sub.add_parser("stage", help="暂存一批待发布目录 JSON 记录并隔离非法行")
    p_stage.add_argument("--batch-id", required=True, help="暂存批次编号")
    p_stage.add_argument("--input", required=True, help="待暂存 JSON 数组文件路径")
    p_stage.add_argument("--at", default="2026-12-02T11:00:00Z", help="操作时间戳")

    p_pub = sub.add_parser("publish", help="按预期世代乐观锁签发暂存批次")
    p_pub.add_argument("--batch-id", required=True, help="暂存批次编号")
    p_pub.add_argument("--expected-gen", type=int, required=True, help="预期当前目录世代号")
    p_pub.add_argument("--at", default="2026-12-02T11:05:00Z", help="操作时间戳")

    p_rest = sub.add_parser("restore", help="按预期世代乐观锁回滚至历史目录快照")
    p_rest.add_argument("--target-gen", type=int, required=True, help="目标历史快照世代号")
    p_rest.add_argument("--expected-gen", type=int, required=True, help="预期当前目录世代号")
    p_rest.add_argument("--at", default="2026-12-02T11:10:00Z", help="操作时间戳")

    p_verify = sub.add_parser("verify-receipt", help="校验历史回执是否仍然有效")
    p_verify.add_argument("--receipt-id", required=True, help="回执编号")
    p_verify.add_argument("--user-id", default=None, help="器材员标识（授权超期/撤销时核验被拦）")
    p_verify.add_argument("--at", default="2026-12-02T10:00:00Z", help="核验时间戳（ISO-8601 UTC）")

    p_fb = sub.add_parser("feedback", help="提交绑定回执的确认反馈")
    p_fb.add_argument("--receipt-id", required=True, help="回执编号")
    p_fb.add_argument("--note", default="cli_confirmed", help="反馈备注")
    p_fb.add_argument("--at", default="2026-12-02T11:15:00Z", help="反馈时间戳")
    p_fb.add_argument("--user-id", default=None, help="提交反馈的器材员标识")
    p_fb.add_argument("--kit-id", default=None, help="反馈涉及的扣件编号（退货/故障降权）")
    p_fb.add_argument("--kind", choices=["return", "fault", "return_fault"], default=None, help="报告类别")

    p_order = sub.add_parser("issue-order", aliases=["allocate", "issue-allocation-order"], help="从召回入口为舞台签发可核验配货单")
    p_order.add_argument("--query", required=True, help="待处理业务查询文本")
    p_order.add_argument("--at", default="2026-12-02T10:00:00Z", help="评估/出单时间戳")
    p_order.add_argument("--stage", default="", help="舞台标识/名称")
    p_order.add_argument("--zone", "--truss-profile", "--profile", dest="zone", default="", help="目标桁架断面（truss_profile）")
    p_order.add_argument("--cap", type=int, default=None, help="配货上限（默认取 --limit 或 5）")
    p_order.add_argument("--limit", type=int, default=5, help="召回最大条数（配货上限兜底）")
    p_order.add_argument("--operator", "--user-id", dest="operator_id", default=None, help="器材员标识（须授权有效）")
    p_order.add_argument("--subject-id", default="", help="实验分流主体标识")
    p_order.add_argument("--layer", default="", help="互斥实验层名")
    p_order.add_argument("--history", action="append", default=[], help="多轮会话历史上下文（可多次传入）")
    p_order.add_argument("--quantities", default=None, help="可选 JSON：{kit_id: 数量}")
    p_order.add_argument("--note", default="", help="出单备注")

    p_orders = sub.add_parser("list-orders", aliases=["orders"], help="列出配货单")
    p_orders.add_argument("--stage", default="", help="按舞台过滤")
    p_orders.add_argument("--zone", "--truss-profile", dest="zone", default="", help="按桁架断面过滤")
    p_orders.add_argument("--operator", "--user-id", dest="operator_id", default=None, help="按持有/签发器材员过滤")
    p_orders.add_argument("--status", default="", help="按状态过滤")
    p_orders.add_argument("--at", default="2026-12-02T10:00:00Z", help="授权判定时间戳")
    p_orders.add_argument("--limit", type=int, default=100, help="最多返回条数")

    p_verify_order = sub.add_parser("verify-order", aliases=["check-order"], help="核验配货单摘要与配货条件")
    p_verify_order.add_argument("--order-id", required=True, help="配货单号")
    p_verify_order.add_argument("--at", default="2026-12-02T10:00:00Z", help="核验时间戳")
    p_verify_order.add_argument("--operator", "--user-id", dest="operator_id", default=None, help="器材员标识")

    p_handover = sub.add_parser("handover-order", aliases=["handover"], help="撤权后把在途配货单换人交接")
    p_handover.add_argument("--order-id", required=True, help="配货单号")
    p_handover.add_argument("--to-operator", "--new-operator", "--user-id", dest="to_operator_id", required=True, help="接手器材员标识（须授权有效）")
    p_handover.add_argument("--from-operator", dest="from_operator_id", default="", help="交出器材员标识（可选）")
    p_handover.add_argument("--note", default="cli_handover", help="交接备注")
    p_handover.add_argument("--at", default="2026-12-02T11:30:00Z", help="交接时间戳")

    p_fault = sub.add_parser("report-fault", help="对有效回执提交退货/故障报告并对扣件降权（重试幂等）")
    p_fault.add_argument("--receipt-id", required=True, help="有效回执编号")
    p_fault.add_argument("--kit-id", required=True, help="对应扣件批次编号")
    p_fault.add_argument("--kind", choices=["return", "fault", "return_fault"], default="fault", help="报告类别")
    p_fault.add_argument("--note", default="", help="故障描述备注")
    p_fault.add_argument("--at", default="2026-12-02T11:20:00Z", help="报告时间戳")
    p_fault.add_argument("--user-id", default=None, help="提交人器材员标识")

    return parser


def run_scf_cli(argv: Optional[Sequence[str]] = None) -> int:
    """解析命令行参数并执行对应的演艺桁架安全扣件召回子命令。"""
    parser = build_scf_parser()
    ns = parser.parse_args(list(argv) if argv is not None else None)

    if ns.command == "init-db":
        store, _ = _open_scf_runtime(ns.db, auto_seed=False)
        try:
            seed_path = Path(ns.seed) if ns.seed else None
            res = load_scf_baseline_seed(store.connection, seed_path=seed_path, force=bool(ns.force))
            res["db_path"] = str(store.scf_db_path)
            _print_scf_json(res)
            return 0
        finally:
            store.close()

    store, pipe = _open_scf_runtime(ns.db, auto_seed=True)
    try:
        if ns.command == "status":
            _print_scf_json(pipe.read_scf_status())
            return 0

        if ns.command == "serve":
            srv = create_scf_http_server(ns.host, ns.port, pipe)

            def _stop_handler(_signum: int, _frame: Any) -> None:
                raise KeyboardInterrupt()

            signal.signal(signal.SIGTERM, _stop_handler)
            sys.stdout.write(
                json.dumps(
                    {"event": "server_ready", "service": "scaffoldkit", "host": ns.host, "port": ns.port},
                    ensure_ascii=False,
                )
                + "\n"
            )
            sys.stdout.flush()
            try:
                srv.serve_forever(poll_interval=0.2)
            except KeyboardInterrupt:
                pass
            finally:
                srv.server_close()
            return 0

        if ns.command == "recall-kits":
            export_path = Path(ns.export_receipt) if ns.export_receipt else None
            out = pipe.execute_scf_query(
                query_text=ns.query,
                at=ns.at,
                zone=ns.zone,
                limit=ns.limit,
                user_id=ns.user_id,
                subject_id=ns.subject_id,
                layer=ns.layer,
                history=ns.history or None,
                export_receipt_path=export_path,
            )
            _print_scf_json(out)
            return 0

        if ns.command == "demo-dirty":
            bundle = load_scf_dirty_bundle(Path(ns.bundle) if ns.bundle else None)
            dq = bundle["dirty_query"]
            zq = bundle["zero_query"]
            dirty_res = pipe.execute_scf_query(
                query_text=str(dq.get("text", "")),
                at=str(dq.get("at", "2026-12-02T10:00:00Z")),
                zone=str(dq.get("zone", "")),
                user_id=dq.get("user_id"),
                subject_id=str(dq.get("subject_id", "")),
                history=dq.get("history"),
            )
            zero_res = pipe.execute_scf_query(
                query_text=str(zq.get("text", "")),
                at=str(zq.get("at", "2026-12-02T10:00:00Z")),
                zone=str(zq.get("zone", "")),
                user_id=zq.get("user_id"),
                subject_id=str(zq.get("subject_id", "")),
                history=zq.get("history"),
            )
            stage_res = pipe.stage_scf_catalog_batch(
                batch_id=str(bundle.get("dirty_batch_id", "scf-dirty-demo")),
                rows=list(bundle.get("stage_rows", [])),
                at="2026-12-02T10:05:00Z",
            )
            _print_scf_json(
                {
                    "dirty_query_outcome": dirty_res["outcome_code"],
                    "dirty_match_count": len(dirty_res["approved_kits"]),
                    "dirty_receipt_id": dirty_res["receipt"]["receipt_id"],
                    "zero_query_outcome": zero_res["outcome_code"],
                    "zero_relaxation_trace": zero_res["recall"]["relaxation_trace"],
                    "stage_isolation": stage_res,
                }
            )
            return 0

        if ns.command == "stage":
            rows = json.loads(Path(ns.input).read_text(encoding="utf-8"))
            _print_scf_json(pipe.stage_scf_catalog_batch(ns.batch_id, rows, ns.at))
            return 0

        if ns.command == "publish":
            _print_scf_json(pipe.publish_scf_catalog_batch(ns.batch_id, ns.expected_gen, ns.at))
            return 0

        if ns.command == "restore":
            _print_scf_json(pipe.restore_scf_catalog_generation(ns.target_gen, ns.expected_gen, ns.at))
            return 0

        if ns.command == "verify-receipt":
            chk = pipe.verify_scf_receipt(ns.receipt_id, operator_id=ns.user_id, at=ns.at)
            _print_scf_json(chk)
            return 0 if chk["valid"] else 2

        if ns.command == "feedback":
            payload: Dict[str, Any] = {}
            if ns.kit_id:
                payload["kit_id"] = ns.kit_id
            if ns.kind:
                payload["report_type"] = ns.kind
            _print_scf_json(
                pipe.submit_scf_feedback(
                    ns.receipt_id,
                    ns.note,
                    ns.at,
                    payload=payload or None,
                    operator_id=ns.user_id,
                )
            )
            return 0

        if ns.command in ("issue-order", "allocate", "issue-allocation-order"):
            quantities = json.loads(ns.quantities) if ns.quantities else None
            out = pipe.issue_scf_allocation_order(
                query_text=ns.query,
                at=ns.at,
                zone=ns.zone,
                stage=ns.stage,
                cap=ns.cap,
                limit=ns.limit,
                operator_id=ns.operator_id,
                subject_id=ns.subject_id,
                layer=ns.layer,
                history=ns.history or None,
                quantities=quantities,
                note=ns.note,
            )
            _print_scf_json(out)
            return 0

        if ns.command in ("list-orders", "orders"):
            _print_scf_json(
                pipe.list_scf_allocation_orders(
                    stage=ns.stage,
                    truss_profile=ns.zone,
                    operator_id=ns.operator_id,
                    status=ns.status,
                    limit=ns.limit,
                    at=ns.at,
                )
            )
            return 0

        if ns.command in ("verify-order", "check-order"):
            chk = pipe.verify_scf_allocation_order(
                ns.order_id,
                at=ns.at,
                operator_id=ns.operator_id,
            )
            _print_scf_json(chk)
            return 0 if chk["valid"] else 2

        if ns.command in ("handover-order", "handover"):
            out = pipe.handover_scf_allocation_order(
                ns.order_id,
                to_operator_id=ns.to_operator_id,
                at=ns.at,
                note=ns.note,
                from_operator_id=ns.from_operator_id or "",
            )
            _print_scf_json(out)
            return 0

        if ns.command == "report-fault":
            payload = {"kit_id": ns.kit_id, "report_type": ns.kind}
            note = ns.note or f"{ns.kind}:{ns.kit_id}"
            out = pipe.submit_scf_feedback(
                ns.receipt_id,
                note,
                ns.at,
                payload=payload,
                operator_id=ns.user_id,
            )
            _print_scf_json(out)
            return 0

        return 2
    except (
        TrussKitPipelineConflictError,
        TrussKitPipelineStaleReceiptError,
        TrussKitPipelineOperatorAuthError,
        TrussKitPipelineOrderNotFoundError,
        TrussKitPipelineOrderNotTransferableError,
        ValueError,
    ) as exc:
        detail = getattr(exc, "serialize_scf_auth_error", None)
        if callable(detail):
            _print_scf_json(detail())
        elif isinstance(exc, TrussKitPipelineOrderNotTransferableError):
            _print_scf_json(
                {"error": str(exc), "assessment": exc.scf_assessment.serialize_scf_assessment()}
            )
        else:
            _print_scf_json({"error": str(exc)})
        return 2
    finally:
        store.close()
