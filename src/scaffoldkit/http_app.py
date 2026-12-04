"""演艺桁架安全扣件召回标准库 ThreadingHTTPServer HTTP API 服务。"""

from __future__ import annotations

import json
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

from scaffoldkit.pipeline import (
    TrussKitPipelineConflictError,
    TrussKitPipelineOperatorAuthError,
    TrussKitPipelineOrderNotTransferableError,
    TrussKitPipelineOrderNotFoundError,
    TrussKitPipelineStaleReceiptError,
    KitDispatchPipeline,
)

SCF_ROUTES: Tuple[Dict[str, str], ...] = (
    {"method": "GET", "path": "/healthz", "summary": "服务健康检查与四维世代快照"},
    {"method": "GET", "path": "/routes", "summary": "列出全部已注册 HTTP 路由"},
    {"method": "GET", "path": "/api/v1/editions", "summary": "查询词典、目录、限制与遥测世代"},
    {"method": "GET", "path": "/api/v1/kits", "summary": "按查询参数执行演艺桁架安全扣件召回"},
    {"method": "POST", "path": "/api/v1/kits", "summary": "按 JSON 请求体执行演艺桁架安全扣件召回（可附带 issue_order 出配货单）"},
    {"method": "GET", "path": "/api/v1/lexicon", "summary": "列出当前词典规则"},
    {"method": "POST", "path": "/api/v1/lexicon", "summary": "新增或更新词典规则并推进世代"},
    {"method": "GET", "path": "/api/v1/catalog", "summary": "列出在线主目录记录"},
    {"method": "POST", "path": "/api/v1/catalog/stage", "summary": "暂存目录变更批次并隔离坏行"},
    {"method": "POST", "path": "/api/v1/catalog/publish", "summary": "按乐观锁签发暂存批次"},
    {"method": "POST", "path": "/api/v1/catalog/restore", "summary": "按乐观锁回滚至历史目录世代"},
    {"method": "POST", "path": "/api/v1/restrictions", "summary": "设置或解除禁售/停权约束"},
    {"method": "POST", "path": "/api/v1/grants", "summary": "更新或撤销会话/文档访问授权"},
    {"method": "POST", "path": "/api/v1/telemetry", "summary": "写入双时点遥测或实验指标读数"},
    {"method": "POST", "path": "/api/v1/breaker/trip", "summary": "手工触发保护熔断"},
    {"method": "POST", "path": "/api/v1/breaker/reset", "summary": "重置保护熔断开关"},
    {"method": "GET", "path": "/api/v1/receipts/<receipt_id>", "summary": "核验历史回执是否仍与在线世代一致（可带 user_id 做器材员授权闸门）"},
    {"method": "POST", "path": "/api/v1/receipts/<receipt_id>/feedback", "summary": "提交绑定回执的业务反馈（陈旧回执 409；退货故障幂等降权）"},
    {"method": "POST", "path": "/api/v1/receipts/<receipt_id>/reports", "summary": "回执退货/故障报告（feedback 的结构化别名，重试不重复扣分）"},
    {"method": "GET", "path": "/api/v1/allocation-orders", "summary": "列出各舞台配货单（可按 stage/truss_profile/operator 过滤）"},
    {"method": "POST", "path": "/api/v1/allocation-orders", "summary": "从召回入口按舞台/桁架断面/配货上限签发可核验配货单（并发分别编号、旧单不覆盖）"},
    {"method": "GET", "path": "/api/v1/allocation-orders/<order_id>", "summary": "回读配货单并核验摘要与配货条件"},
    {"method": "POST", "path": "/api/v1/allocation-orders/<order_id>/verify", "summary": "仅核验配货单仍能证明的配货条件"},
    {"method": "POST", "path": "/api/v1/allocation-orders/<order_id>/handover", "summary": "撤权后把在途单换人交接（复核旧单证据，接收人须授权有效）"},
    {"method": "GET", "path": "/api/v1/allocation-orders/<order_id>/handover-events", "summary": "读取配货单的换人交接事件链"},
    {"method": "GET", "path": "/api/v1/orders", "summary": "配货单列表别名路由"},
    {"method": "POST", "path": "/api/v1/orders", "summary": "签发配货单别名路由"},
    {"method": "GET", "path": "/api/v1/orders/<order_id>", "summary": "回读配货单别名路由"},
    {"method": "POST", "path": "/api/v1/orders/<order_id>/handover", "summary": "配货单换人交接别名路由"},
)

#: 配货单路由的全部路径前缀（规范名 + 常见别名；长前缀须排在短前缀之前）
SCF_ORDER_PREFIXES: Tuple[str, ...] = (
    "/api/v1/allocation-orders",
    "/api/v1/picking-orders",
    "/api/v1/dispatch-orders",
    "/api/v1/picking-lists",
    "/api/v1/picking-list",
    "/api/v1/orders",
    "/api/v1/allocation",
)

SCF_DEFAULT_AT = "2026-12-02T10:00:00Z"
SCF_ACTOR_BODY_KEYS = ("operator_id", "user_id", "actor_id", "operator", "actor")
SCF_ACTOR_QUERY_KEYS = ("operator_id", "user_id", "actor_id", "operator")
SCF_ACTOR_HEADERS = ("X-Operator-Id", "X-SCF-Operator-Id", "X-User-Id", "X-SCF-User-Id")


def scf_resolve_actor(
    qs: Dict[str, List[str]],
    headers: Any,
    body: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """按 请求体 -> 查询串 -> 请求头 的顺序解析器材员标识。"""
    if isinstance(body, dict):
        for scf_key in SCF_ACTOR_BODY_KEYS:
            scf_val = body.get(scf_key)
            if scf_val:
                return str(scf_val).strip() or None
    for scf_key in SCF_ACTOR_QUERY_KEYS:
        scf_vals = qs.get(scf_key) or []
        if scf_vals and scf_vals[0]:
            return str(scf_vals[0]).strip() or None
    if headers is not None:
        for scf_header in SCF_ACTOR_HEADERS:
            scf_val = headers.get(scf_header)
            if scf_val:
                return str(scf_val).strip() or None
    return None


def scf_split_order_route(route: str) -> Optional[Tuple[str, List[str]]]:
    """把配货单路径拆成 ``(前缀, 路径段列表)``；非配货单路由返回 None。"""
    for scf_prefix in SCF_ORDER_PREFIXES:
        if route == scf_prefix:
            return scf_prefix, []
        if route.startswith(scf_prefix + "/"):
            scf_tail = route[len(scf_prefix) + 1:]
            scf_parts = [urllib.parse.unquote(p) for p in scf_tail.split("/") if p]
            return scf_prefix, scf_parts
    return None


class TrussKitHttpServer(ThreadingHTTPServer):
    """持有演艺桁架安全扣件召回管道实例的多线程标准库 HTTP 服务器。"""

    allow_reuse_address = True

    def __init__(self, server_address: Tuple[str, int], pipeline: KitDispatchPipeline) -> None:
        self.scf_pipeline = pipeline
        super().__init__(server_address, TrussKitRequestHandler)


class TrussKitRequestHandler(BaseHTTPRequestHandler):
    """处理演艺桁架安全扣件召回全部 JSON HTTP 请求并统一映射业务状态码。"""

    server_version = "scaffoldkit-stdlib/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_scf_json(self, status: int, body: Dict[str, Any]) -> None:
        raw = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Service-Package", "scaffoldkit")
        self.end_headers()
        self.wfile.write(raw)

    def _read_scf_body(self) -> Dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0").strip()
        try:
            size = int(raw_len)
        except ValueError as exc:
            raise ValueError("SCF_INVALID_CONTENT_LENGTH") from exc
        if size <= 0:
            return {}
        if size > 1_048_576:
            raise ValueError("SCF_PAYLOAD_TOO_LARGE")
        blob = self.rfile.read(size)
        try:
            parsed = json.loads(blob.decode("utf-8"))
        except Exception as exc:
            raise ValueError("SCF_INVALID_JSON") from exc
        if not isinstance(parsed, dict):
            raise ValueError("SCF_BODY_MUST_BE_OBJECT")
        return parsed

    @property
    def _pipe(self) -> KitDispatchPipeline:
        return self.server.scf_pipeline  # type: ignore[attr-defined]

    def _send_scf_auth_error(self, exc: TrussKitPipelineOperatorAuthError) -> None:
        self._send_scf_json(HTTPStatus.FORBIDDEN, exc.serialize_scf_auth_error())

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        try:
            actor = scf_resolve_actor(qs, self.headers)

            if route == "/healthz":
                status = self._pipe.read_scf_status()
                status["status"] = "ok"
                self._send_scf_json(HTTPStatus.OK, status)
                return

            if route == "/routes":
                self._send_scf_json(
                    HTTPStatus.OK,
                    {"service": "scaffoldkit", "routes": list(SCF_ROUTES)},
                )
                return

            if route == "/api/v1/editions":
                status = self._pipe.read_scf_status()
                self._send_scf_json(
                    HTTPStatus.OK,
                    {
                        "service": "scaffoldkit",
                        "editions": status["editions"],
                        "active_schema": status["active_schema"],
                        "breaker_tripped": status["breaker_tripped"],
                    },
                )
                return

            if route == "/api/v1/lexicon":
                self._send_scf_json(
                    HTTPStatus.OK,
                    {"rules": self._pipe.list_scf_lexicon_rules()},
                )
                return

            if route == "/api/v1/catalog":
                self._send_scf_json(
                    HTTPStatus.OK,
                    {"rigkits": self._pipe.list_scf_catalog_items()},
                )
                return

            if route == "/api/v1/kits":
                q_text = qs.get("q", qs.get("query", [""]))[0]
                at = qs.get("at", [SCF_DEFAULT_AT])[0] or SCF_DEFAULT_AT
                zone = qs.get("zone", qs.get("truss_profile", qs.get("profile", [""])))[0]
                user_id = actor
                subject_id = qs.get("subject_id", [""])[0]
                layer = qs.get("layer", [""])[0]
                try:
                    limit = max(1, min(20, int(qs.get("limit", ["5"])[0])))
                except ValueError:
                    limit = 5
                issue_raw = (
                    qs.get("issue_order")
                    or qs.get("create_allocation_order")
                    or qs.get("issue")
                    or [""]
                )[0]
                issue_order = str(issue_raw).lower() in ("1", "true", "yes", "on")
                stage = qs.get("stage", [""])[0]
                result = self._pipe.execute_scf_query(
                    query_text=q_text,
                    at=at,
                    zone=zone,
                    limit=limit,
                    user_id=user_id,
                    subject_id=subject_id,
                    layer=layer,
                    issue_allocation_order=issue_order,
                    stage=stage,
                )
                self._send_scf_json(HTTPStatus.OK, result)
                return

            order_route = scf_split_order_route(route)
            if order_route is not None:
                _prefix, parts = order_route
                at = qs.get("at", [SCF_DEFAULT_AT])[0] or SCF_DEFAULT_AT
                if not parts:
                    stage = qs.get("stage", [""])[0]
                    profile = qs.get("truss_profile", qs.get("profile", qs.get("zone", [""])))[0]
                    status_filter = qs.get("status", [""])[0]
                    operator_filter = qs.get("operator_id", qs.get("user_id", [""]))[0] or actor
                    try:
                        limit = max(1, min(500, int(qs.get("limit", ["100"])[0])))
                    except ValueError:
                        limit = 100
                    listing = self._pipe.list_scf_allocation_orders(
                        stage=stage,
                        truss_profile=profile,
                        operator_id=operator_filter,
                        status=status_filter,
                        limit=limit,
                        at=at,
                    )
                    self._send_scf_json(HTTPStatus.OK, listing)
                    return
                order_id = parts[0]
                if len(parts) == 1:
                    detail = self._pipe.get_scf_allocation_order(order_id, at=at, operator_id=actor)
                    self._send_scf_json(HTTPStatus.OK, detail)
                    return
                if len(parts) == 2 and parts[1] == "verify":
                    verification = self._pipe.verify_scf_allocation_order(order_id, at=at, operator_id=actor)
                    self._send_scf_json(HTTPStatus.OK, verification)
                    return
                if len(parts) == 2 and parts[1] == "handover-events":
                    events = self._pipe.list_scf_handover_events(order_id)
                    self._send_scf_json(HTTPStatus.OK, events)
                    return
                self._send_scf_json(
                    HTTPStatus.NOT_FOUND,
                    {"error": "SCF_ROUTE_NOT_FOUND", "path": route},
                )
                return

            if route.startswith("/api/v1/receipts/"):
                rid = urllib.parse.unquote(route[len("/api/v1/receipts/"):])
                if "/" not in rid and rid:
                    at = qs.get("at", [SCF_DEFAULT_AT])[0] or SCF_DEFAULT_AT
                    chk = self._pipe.verify_scf_receipt(rid, operator_id=actor, at=at)
                    code = HTTPStatus.OK if chk["valid"] else HTTPStatus.CONFLICT
                    if chk["reason_code"] == "SCF_RECEIPT_NOT_FOUND":
                        code = HTTPStatus.NOT_FOUND
                    self._send_scf_json(code, chk)
                    return

            self._send_scf_json(
                HTTPStatus.NOT_FOUND,
                {"error": "SCF_ROUTE_NOT_FOUND", "path": route},
            )
        except TrussKitPipelineOperatorAuthError as exc:
            self._send_scf_auth_error(exc)
        except TrussKitPipelineOrderNotFoundError as exc:
            self._send_scf_json(
                HTTPStatus.NOT_FOUND,
                {"error": "SCF_ALLOCATION_ORDER_NOT_FOUND", "order_id": exc.scf_order_id},
            )
        except TrussKitPipelineOrderNotTransferableError as exc:
            self._send_scf_json(
                HTTPStatus.CONFLICT,
                {"error": "SCF_ORDER_HANDOVER_BLOCKED", "assessment": exc.scf_assessment.serialize_scf_assessment()},
            )
        except (ValueError, KeyError, TypeError) as exc:
            self._send_scf_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - 保证 JSON 错误响应而非断连
            self._send_scf_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "SCF_INTERNAL_ERROR", "detail": f"{type(exc).__name__}: {exc}"},
            )

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        try:
            body = self._read_scf_body()
        except ValueError as exc:
            self._send_scf_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        at = str(body.get("at", qs.get("at", [SCF_DEFAULT_AT])[0]) or SCF_DEFAULT_AT)
        actor = scf_resolve_actor(qs, self.headers, body)
        try:
            if route == "/api/v1/kits":
                hist_raw = body.get("history")
                hist_list: Optional[List[str]] = [str(x) for x in hist_raw] if isinstance(hist_raw, list) else None
                issue_flag = (
                    body.get("issue_order")
                    or body.get("create_allocation_order")
                    or body.get("create_order")
                    or body.get("with_allocation_order")
                    or body.get("allocation_order")
                    or body.get("order")
                )
                issue_order = bool(issue_flag) and str(issue_flag).lower() not in ("0", "false", "no", "off")
                res = self._pipe.execute_scf_query(
                    query_text=str(body.get("query", body.get("text", body.get("query_text", "")))),
                    at=at,
                    zone=str(body.get("zone", body.get("truss_profile", body.get("profile", "")))),
                    limit=max(1, min(20, int(body.get("limit", 5)))),
                    user_id=actor,
                    subject_id=str(body.get("subject_id", "")),
                    layer=str(body.get("layer", "")),
                    history=hist_list,
                    issue_allocation_order=issue_order,
                    stage=str(body.get("stage", body.get("stage_name", ""))),
                )
                self._send_scf_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/lexicon":
                res = self._pipe.upsert_scf_lexicon_rule(body, at=at)
                self._send_scf_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/catalog/stage":
                rows = body.get("rows", [])
                if not isinstance(rows, list):
                    raise ValueError("SCF_ROWS_MUST_BE_LIST")
                res = self._pipe.stage_scf_catalog_batch(
                    batch_id=str(body.get("batch_id", "")),
                    rows=rows,
                    at=at,
                )
                self._send_scf_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/catalog/publish":
                res = self._pipe.publish_scf_catalog_batch(
                    batch_id=str(body.get("batch_id", "")),
                    expected_generation=int(body.get("expected_generation", 0)),
                    at=at,
                )
                self._send_scf_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/catalog/restore":
                res = self._pipe.restore_scf_catalog_generation(
                    target_generation=int(body.get("target_generation", 0)),
                    expected_generation=int(body.get("expected_generation", 0)),
                    at=at,
                )
                self._send_scf_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/restrictions":
                res = self._pipe.set_scf_restriction(body, at=at)
                self._send_scf_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/grants":
                res = self._pipe.upsert_scf_grant(body, at=at)
                self._send_scf_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/telemetry":
                res = self._pipe.ingest_scf_telemetry(body, at=at)
                self._send_scf_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/breaker/trip":
                res = self._pipe.trip_scf_breaker(str(body.get("reason", "SCF_MANUAL_TRIP")), at=at)
                self._send_scf_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/breaker/reset":
                res = self._pipe.reset_scf_breaker(at=at)
                self._send_scf_json(HTTPStatus.OK, res)
                return

            order_route = scf_split_order_route(route)
            if order_route is not None:
                _prefix, parts = order_route
                # 集合路由：签发配货单
                if not parts:
                    hist_raw = body.get("history")
                    hist_list = [str(x) for x in hist_raw] if isinstance(hist_raw, list) else None
                    quantities = body.get("quantities")
                    res = self._pipe.issue_scf_allocation_order(
                        query_text=str(body.get("query", body.get("text", body.get("query_text", "")))),
                        at=at,
                        zone=str(body.get("zone", body.get("truss_profile", body.get("profile", "")))),
                        stage=str(body.get("stage", body.get("stage_name", body.get("venue", "")))),
                        cap=body.get("cap", body.get("allocation_cap")),
                        limit=body.get("limit"),
                        operator_id=actor,
                        subject_id=str(body.get("subject_id", "")),
                        layer=str(body.get("layer", "")),
                        history=hist_list,
                        quantities=quantities if isinstance(quantities, dict) else None,
                        note=str(body.get("note", "")),
                    )
                    self._send_scf_json(HTTPStatus.OK, res)
                    return
                order_id = parts[0]
                if len(parts) == 2 and parts[1] == "verify":
                    verification = self._pipe.verify_scf_allocation_order(order_id, at=at, operator_id=actor)
                    self._send_scf_json(HTTPStatus.OK, verification)
                    return
                if len(parts) == 2 and parts[1] == "handover":
                    to_operator = str(
                        body.get("to_operator_id")
                        or body.get("new_operator_id")
                        or body.get("assignee_id")
                        or body.get("target_operator_id")
                        or qs.get("to_operator_id", [""])[0]
                        or actor
                        or ""
                    ).strip()
                    from_operator = str(body.get("from_operator_id", body.get("previous_operator_id", "")) or "").strip()
                    res = self._pipe.handover_scf_allocation_order(
                        order_id,
                        to_operator_id=to_operator,
                        at=at,
                        note=str(body.get("note", body.get("handover_note", ""))),
                        from_operator_id=from_operator,
                    )
                    self._send_scf_json(HTTPStatus.OK, res)
                    return
                self._send_scf_json(
                    HTTPStatus.NOT_FOUND,
                    {"error": "SCF_ROUTE_NOT_FOUND", "path": route},
                )
                return

            if route.startswith("/api/v1/receipts/") and (route.endswith("/feedback") or route.endswith("/reports")):
                rid = urllib.parse.unquote(route[len("/api/v1/receipts/"):].rsplit("/", 1)[0])
                res = self._pipe.submit_scf_feedback(
                    receipt_id=rid,
                    note=str(body.get("note", body.get("feedback", "verified"))),
                    at=at,
                    payload=body,
                    operator_id=actor,
                )
                self._send_scf_json(HTTPStatus.OK, res)
                return

            self._send_scf_json(
                HTTPStatus.NOT_FOUND,
                {"error": "SCF_ROUTE_NOT_FOUND", "path": route},
            )
        except TrussKitPipelineConflictError as exc:
            self._send_scf_json(HTTPStatus.CONFLICT, {"error": str(exc), "conflict": True})
        except TrussKitPipelineStaleReceiptError as exc:
            self._send_scf_json(
                HTTPStatus.CONFLICT,
                {
                    "error": "SCF_STALE_RECEIPT",
                    "check": exc.scf_check.serialize_scf_check(),
                },
            )
        except TrussKitPipelineOperatorAuthError as exc:
            self._send_scf_auth_error(exc)
        except TrussKitPipelineOrderNotFoundError as exc:
            self._send_scf_json(
                HTTPStatus.NOT_FOUND,
                {"error": "SCF_ALLOCATION_ORDER_NOT_FOUND", "order_id": exc.scf_order_id},
            )
        except TrussKitPipelineOrderNotTransferableError as exc:
            self._send_scf_json(
                HTTPStatus.CONFLICT,
                {"error": "SCF_ORDER_HANDOVER_BLOCKED", "assessment": exc.scf_assessment.serialize_scf_assessment()},
            )
        except (ValueError, KeyError, TypeError) as exc:
            self._send_scf_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - 保证 JSON 错误响应而非断连
            self._send_scf_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "SCF_INTERNAL_ERROR", "detail": f"{type(exc).__name__}: {exc}"},
            )


def create_scf_http_server(host: str, port: int, pipeline: KitDispatchPipeline) -> TrussKitHttpServer:
    """构造可立即 serve_forever 或由测试线程托管的 HTTP 服务器实例。"""
    return TrussKitHttpServer((host, int(port)), pipeline)
