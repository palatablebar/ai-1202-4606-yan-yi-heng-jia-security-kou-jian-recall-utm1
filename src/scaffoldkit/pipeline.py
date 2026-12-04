"""演艺桁架安全扣件召回主业务编排管道：串联 7 个独立子包、M8 配货单台账与四维版本同步。"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from scaffoldkit.db_store import StageRigLedger
from scaffoldkit.operator_auth import TrussKitOperatorAuthError
from scaffoldkit.rigging_parser.service import TrussKitLexiconService
from scaffoldkit.truss_registry.service import TrussKitCatalogConflictError, TrussKitCatalogService
from scaffoldkit.load_interlock.service import TrussKitRestrictionService
from scaffoldkit.kit_candidates.service import TrussKitRecallService
from scaffoldkit.fatigue_metrics.service import TrussKitTelemetryService
from scaffoldkit.bundle_ranker.service import TrussKitRankerService
from scaffoldkit.handover_log.service import TrussKitAuditService, TrussKitStaleReceiptError
from scaffoldkit.allocation_orders.service import (
    TrussKitAllocationOrderNotFoundError,
    TrussKitAllocationOrderService,
    TrussKitOrderNotTransferableError,
)
from scaffoldkit.allocation_orders.penalty_ledger import TrussKitPenaltyLedger

SCF_DEFAULT_AT = "2026-12-02T10:00:00Z"


@dataclass
class _ScfRecallContext:
    """单次召回链路产出的领域对象集合，供配货单固化复用。"""

    parsed: Any
    visibility: Any
    recall_res: Any
    bundle: Any
    plan: Any
    slip: Any
    cat_gen: int
    rig_packs: Sequence[Any]


def scf_resolve_cap(scf_cap: Any = None, scf_limit: Any = None, scf_default: int = 5) -> int:
    """把配货上限/召回 limit 归一到 [1, 50] 的整数。"""
    scf_raw = scf_cap if scf_cap is not None else scf_limit
    try:
        scf_val = int(scf_raw) if scf_raw is not None else int(scf_default)
    except (TypeError, ValueError):
        scf_val = int(scf_default)
    return max(1, min(50, scf_val))


class KitDispatchPipeline:
    """负责演艺桁架安全扣件召回的在线检索、暂存发布、回滚、禁售更新、回执核验与配货单签发交接。"""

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
        self.scf_allocation = TrussKitAllocationOrderService(conn)
        self.scf_penalties = TrussKitPenaltyLedger(conn)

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

    # ------------------------------------------------------------- 授权闸门
    def _gate_scf_operator(
        self,
        user_id: Optional[str],
        at: str,
        *,
        require_grant: bool = False,
    ) -> None:
        """器材员授权超期/撤销时硬拦；无标识的系统/匿名调用沿用公开契约。"""
        self.scf_restriction.authorize_scf_operator(
            user_id,
            at or SCF_DEFAULT_AT,
            scf_require_grant=require_grant,
        )

    # ------------------------------------------------------------- 召回链路
    def _run_scf_recall_chain(
        self,
        *,
        query_text: str,
        at: str,
        zone: str,
        limit: int,
        user_id: Optional[str],
        subject_id: str,
        layer: str,
        history: Optional[Sequence[str]],
        penalty_map: Optional[Dict[str, float]],
        export_receipt_path: Optional[Path] = None,
    ) -> tuple[Dict[str, Any], _ScfRecallContext]:
        """执行词典解析、禁售过滤、双路召回、双时点遥测、降权排序与回执签发。"""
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
            scf_penalty_map=penalty_map,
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
        penalty_points = dict(penalty_map or {})
        result = {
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
            "penalties": {
                "penalty_points_by_kit": {k: round(float(v), 6) for k, v in penalty_points.items()},
                "penalized_kit_ids": sorted(k for k, v in penalty_points.items() if float(v) > 0.0),
            },
        }
        ctx = _ScfRecallContext(
            parsed=parsed,
            visibility=visibility,
            recall_res=recall_res,
            bundle=bundle,
            plan=plan,
            slip=slip,
            cat_gen=cat_gen,
            rig_packs=items,
        )
        return result, ctx

    def execute_scf_query(
        self,
        query_text: str,
        at: str = SCF_DEFAULT_AT,
        zone: str = "",
        limit: int = 5,
        user_id: Optional[str] = None,
        subject_id: str = "",
        layer: str = "",
        history: Optional[Sequence[str]] = None,
        export_receipt_path: Optional[Path] = None,
        issue_allocation_order: bool = False,
        stage: str = "",
    ) -> Dict[str, Any]:
        """执行从词典解析、禁售过滤、双路召回、双时点遥测到重排与回执签发的完整链路。

        当 ``issue_allocation_order=True``（或经由配货单入口）时，在同一召回结果上
        固化一张独立编号的可核验配货单，并把 ``allocation_order`` 附加到响应。
        """
        with self.scf_lock:
            # 器材员授权超期/撤销：配货查询直接拦下（403 由 HTTP/CLI 层映射）。
            self._gate_scf_operator(user_id, at)
            penalty_map = self.scf_penalties.load_scf_penalty_map()
            result, ctx = self._run_scf_recall_chain(
                query_text=query_text,
                at=at,
                zone=zone,
                limit=limit,
                user_id=user_id,
                subject_id=subject_id,
                layer=layer,
                history=history,
                penalty_map=penalty_map,
                export_receipt_path=export_receipt_path,
            )
            if issue_allocation_order:
                order = self.scf_allocation.persist_scf_order(
                    scf_at=at,
                    scf_query_text=query_text,
                    scf_stage=stage or zone,
                    scf_truss_profile=zone,
                    scf_cap=limit,
                    scf_operator_id=user_id or "",
                    scf_plan=ctx.plan,
                    scf_parsed=ctx.parsed,
                    scf_visibility=ctx.visibility,
                    scf_receipt=ctx.slip,
                    scf_cat_gen=ctx.cat_gen,
                    scf_rig_packs=ctx.rig_packs,
                    scf_params={"subject_id": subject_id, "layer": layer, "history": list(history or [])},
                    scf_penalty_map=penalty_map,
                )
                result["allocation_order"] = order.serialize_scf_order()
                result["allocation_order_id"] = order.scf_order_id
            return result

    # ------------------------------------------------------------- 配货单 M8
    def issue_scf_allocation_order(
        self,
        *,
        query_text: str,
        at: str = SCF_DEFAULT_AT,
        zone: str = "",
        stage: str = "",
        cap: Optional[int] = None,
        limit: Optional[int] = None,
        operator_id: Optional[str] = None,
        user_id: Optional[str] = None,
        subject_id: str = "",
        layer: str = "",
        history: Optional[Sequence[str]] = None,
        quantities: Optional[Dict[str, int]] = None,
        note: str = "",
        export_receipt_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """从既有召回入口为指定舞台/桁架断面签发一张可核验配货单。

        不同断面或配货上限的并发请求即使选中同批扣件也会得到各自独立单号；
        单据只追加，绝不覆盖旧单。
        """
        with self.scf_lock:
            actor = (operator_id or user_id or "").strip() or None
            cap_value = scf_resolve_cap(cap, limit)
            # 显式器材员必须持有效授权；授权超期/撤销在此硬拦。
            self._gate_scf_operator(actor, at, require_grant=bool(actor))
            penalty_map = self.scf_penalties.load_scf_penalty_map()
            result, ctx = self._run_scf_recall_chain(
                query_text=query_text,
                at=at,
                zone=zone,
                limit=cap_value,
                user_id=actor,
                subject_id=subject_id,
                layer=layer,
                history=history,
                penalty_map=penalty_map,
                export_receipt_path=export_receipt_path,
            )
            order = self.scf_allocation.persist_scf_order(
                scf_at=at,
                scf_query_text=query_text,
                scf_stage=stage or zone,
                scf_truss_profile=zone,
                scf_cap=cap_value,
                scf_operator_id=actor or "",
                scf_plan=ctx.plan,
                scf_parsed=ctx.parsed,
                scf_visibility=ctx.visibility,
                scf_receipt=ctx.slip,
                scf_cat_gen=ctx.cat_gen,
                scf_rig_packs=ctx.rig_packs,
                scf_quantities=quantities,
                scf_note=note,
                scf_params={
                    "subject_id": subject_id,
                    "layer": layer,
                    "history": list(history or []),
                    "note": note,
                },
                scf_penalty_map=penalty_map,
            )
            assessment = self.scf_allocation.assess_scf_order(order, at)
            order_ser = order.serialize_scf_order()
            assessment_ser = assessment.serialize_scf_assessment()
            envelope: Dict[str, Any] = dict(order_ser)
            envelope.update(assessment_ser)
            envelope["order"] = order_ser
            envelope["allocation_order"] = order_ser
            envelope["picking_order"] = order_ser
            envelope["dispatch_order"] = order_ser
            envelope["verification"] = assessment_ser
            envelope["assessment"] = assessment_ser
            envelope["receipt"] = ctx.slip.serialize_scf_receipt()
            envelope["recall"] = ctx.recall_res.serialize_scf_recall()
            envelope["query_analysis"] = ctx.parsed.serialize_scf_query()
            envelope["outcome_code"] = result["outcome_code"]
            envelope["penalties"] = result["penalties"]
            return envelope

    def get_scf_allocation_order(
        self,
        order_id: str,
        at: str = SCF_DEFAULT_AT,
        operator_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """回读配货单并附加实时证据核验；器材员授权失效时拦下查询。"""
        with self.scf_lock:
            self._gate_scf_operator(operator_id, at)
            order = self.scf_allocation.load_scf_order(order_id)
            if order is None:
                raise TrussKitAllocationOrderNotFoundError(order_id)
            assessment = self.scf_allocation.assess_scf_order(order, at or order.scf_issued_at)
            order_ser = order.serialize_scf_order()
            return {
                **order_ser,
                "order": order_ser,
                "allocation_order": order_ser,
                "picking_order": order_ser,
                "verification": assessment.serialize_scf_assessment(),
                "assessment": assessment.serialize_scf_assessment(),
            }

    def list_scf_allocation_orders(
        self,
        *,
        stage: str = "",
        truss_profile: str = "",
        operator_id: Optional[str] = None,
        status: str = "",
        limit: int = 100,
        at: str = SCF_DEFAULT_AT,
    ) -> Dict[str, Any]:
        """列出配货单（可按舞台/断面/持有人/状态过滤）。"""
        with self.scf_lock:
            self._gate_scf_operator(operator_id, at)
            orders = self.scf_allocation.list_scf_orders(
                scf_stage=stage,
                scf_truss_profile=truss_profile,
                scf_operator_id=(operator_id or "").strip(),
                scf_status=status,
                scf_limit=limit,
            )
            serialised = [o.serialize_scf_order() for o in orders]
            return {
                "orders": serialised,
                "allocation_orders": serialised,
                "picking_orders": serialised,
                "count": len(serialised),
            }

    def verify_scf_allocation_order(
        self,
        order_id: str,
        at: Optional[str] = None,
        operator_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """仅核验配货单证据条件，不改变状态。"""
        with self.scf_lock:
            self._gate_scf_operator(operator_id, at or SCF_DEFAULT_AT)
            assessment = self.scf_allocation.verify_scf_order(order_id, at)
            return assessment.serialize_scf_assessment()

    def handover_scf_allocation_order(
        self,
        order_id: str,
        to_operator_id: str,
        at: str = SCF_DEFAULT_AT,
        note: str = "",
        from_operator_id: str = "",
    ) -> Dict[str, Any]:
        """撤权后把在途单换人交接：先复核旧单仍能证明的配货条件，再追加交接事件。"""
        with self.scf_lock:
            payload = self.scf_allocation.handover_scf_order(
                scf_order_id=order_id,
                scf_to_operator_id=to_operator_id,
                scf_at=at,
                scf_note=note,
                scf_from_operator_id=from_operator_id,
            )
            event_ser = payload["event"].serialize_scf_event()
            order_ser = payload["order"].serialize_scf_order()
            assessment_ser = payload["assessment"].serialize_scf_assessment()
            return {
                **assessment_ser,
                **event_ser,
                "order": order_ser,
                "handover": event_ser,
                "handover_event": event_ser,
                "transferable": True,
                "handed_over": True,
            }

    def list_scf_handover_events(self, order_id: str) -> Dict[str, Any]:
        with self.scf_lock:
            events = [e.serialize_scf_event() for e in self.scf_allocation.list_handover_events(order_id)]
            return {"order_id": order_id, "handover_events": events, "count": len(events)}

    # 常见命名别名，便于不同调用入口/测试习惯接入
    create_scf_allocation_order = issue_scf_allocation_order
    issue_scf_picking_order = issue_scf_allocation_order
    create_scf_picking_order = issue_scf_allocation_order
    issue_scf_dispatch_order = issue_scf_allocation_order
    create_scf_dispatch_order = issue_scf_allocation_order
    issue_scf_order = issue_scf_allocation_order
    create_scf_order = issue_scf_allocation_order
    allocate_scf_order = issue_scf_allocation_order
    issue_scf_picking_list = issue_scf_allocation_order
    create_scf_picking_list = issue_scf_allocation_order
    get_scf_picking_order = get_scf_allocation_order
    get_scf_dispatch_order = get_scf_allocation_order
    get_scf_order = get_scf_allocation_order
    list_scf_picking_orders = list_scf_allocation_orders
    list_scf_orders = list_scf_allocation_orders
    verify_scf_order = verify_scf_allocation_order
    handover_scf_picking_order = handover_scf_allocation_order
    handover_scf_order = handover_scf_allocation_order

    # ------------------------------------------------------------- 既有域操作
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

    def verify_scf_receipt(
        self,
        receipt_id: str,
        operator_id: Optional[str] = None,
        at: str = SCF_DEFAULT_AT,
    ) -> Dict[str, Any]:
        """核验回执；器材员授权超期/撤销时与配货查询一样硬拦。"""
        with self.scf_lock:
            self._gate_scf_operator(operator_id, at)
            chk = self.scf_audit.verify_scf_receipt(receipt_id)
            return chk.serialize_scf_check()

    def submit_scf_feedback(
        self,
        receipt_id: str,
        note: str,
        at: str,
        payload: Optional[Dict[str, Any]] = None,
        operator_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """提交回执反馈；有效回执中的退货/故障报告会幂等落为扣件降权事件。"""
        with self.scf_lock:
            self._gate_scf_operator(operator_id, at)
            res = self.scf_audit.submit_scf_feedback(receipt_id, note, at)
            slip = self.scf_audit.load_scf_receipt(receipt_id)
            receipt_item_ids = slip.scf_item_ids if slip is not None else ()
            penalty_res = self.scf_penalties.record_from_feedback(
                scf_receipt_id=receipt_id,
                scf_note=note,
                scf_payload=payload or {},
                scf_receipt_item_ids=receipt_item_ids,
                scf_at=at,
            )
            return {**res, **penalty_res}


TrussKitPipelineConflictError = TrussKitCatalogConflictError
TrussKitPipelineStaleReceiptError = TrussKitStaleReceiptError
TrussKitPipelineOperatorAuthError = TrussKitOperatorAuthError
TrussKitPipelineOrderNotFoundError = TrussKitAllocationOrderNotFoundError
TrussKitPipelineOrderNotTransferableError = TrussKitOrderNotTransferableError
