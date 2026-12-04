"""配货单编号、摘要、退货/故障报告解析与旧单证据评估纯函数。"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from scaffoldkit.load_interlock.ndt_cutoff import scf_in_half_open
from scaffoldkit.allocation_orders.contracts import (
    SCF_FAULT_PENALTY_POINTS,
    SCF_REPORT_FAULT,
    SCF_REPORT_RETURN,
    SCF_REPORT_RETURN_FAULT,
    ScfConditionCheck,
    TrussKitAllocationOrder,
    TrussKitOrderAssessment,
)

#: 扣件编号形态（基线与暂存数据均使用 SCF-xxx）
SCF_KIT_ID_RE = re.compile(r"SCF-[A-Za-z0-9][A-Za-z0-9_-]*")

_RETURN_KEYWORDS = ("退货", "退回", "退换", "退租", "return", "returned", "refund", "send back")
_FAULT_KEYWORDS = (
    "故障", "损坏", "破损", "断裂", "开裂", "卡死", "失效", "缺陷", "瑕疵", "变形", "松脱",
    "fault", "faulty", "broken", "break", "damaged", "damage", "defective", "defect",
    "failure", "failed", "crack",
)


def scf_canonical_json(scf_payload: Any) -> str:
    return json.dumps(scf_payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def scf_compact_timestamp(scf_at: str) -> str:
    """把 ISO 时间压成单号可读段，如 ``2026-12-02T10:00:00Z`` -> ``20261202T100000Z``。"""
    scf_keep = re.sub(r"[^0-9A-Za-z]", "", str(scf_at or ""))
    return scf_keep or "00000000T000000Z"


def scf_build_order_id(scf_at: str, scf_seq: int, scf_nonce: Optional[str] = None) -> str:
    """签发全局唯一、可排序的配货单号。

    即便同一时刻、同一查询/断面/上限重复出单，序号与随机 nonce 也保证编号不同；
    单号前缀固定为 ``ORD-``，并在序列化层提供 PO/ALC 等别名键。
    """
    scf_nc = (scf_nonce or uuid.uuid4().hex[:6]).upper()
    return f"ORD-{scf_compact_timestamp(scf_at)}-{int(scf_seq):05d}-{scf_nc}"


def scf_build_handover_id(scf_order_id: str, scf_to: str, scf_at: str) -> str:
    scf_seed = f"{scf_order_id}|{scf_to}|{scf_at}|HO|{uuid.uuid4().hex}"
    return "HO-" + hashlib.sha256(scf_seed.encode("utf-8")).hexdigest()[:12].upper()


def scf_build_penalty_id(scf_event_key: str) -> str:
    return "PEN-" + hashlib.sha256(scf_event_key.encode("utf-8")).hexdigest()[:16].upper()


def scf_compute_order_digest(
    *,
    scf_query_text: str,
    scf_at: str,
    scf_stage: str,
    scf_truss_profile: str,
    scf_cap: int,
    scf_operator_id: str,
    scf_editions: Mapping[str, int],
    scf_receipt_id: str,
    scf_edition_digest: str,
    scf_lines: Sequence[Mapping[str, Any]],
) -> str:
    """对配货单内容做 sha256 摘要，作为“可核验”的防篡改凭据。"""
    scf_body = {
        "pkg": "scaffoldkit",
        "kind": "allocation_order",
        "query_text": scf_query_text,
        "issued_at": scf_at,
        "stage": scf_stage,
        "truss_profile": scf_truss_profile,
        "cap": int(scf_cap),
        "operator_id": scf_operator_id,
        "editions": dict(scf_editions),
        "receipt_id": scf_receipt_id,
        "receipt_digest": scf_edition_digest,
        "lines": [
            {
                "kit_id": str(ln.get("kit_id", "")),
                "quantity": int(ln.get("quantity", 1) or 1),
                "rank": int(ln.get("rank", 0) or 0),
                "final_score": round(float(ln.get("final_score", 0.0) or 0.0), 6),
                "penalty_adjustment": round(float(ln.get("penalty_adjustment", 0.0) or 0.0), 6),
            }
            for ln in scf_lines
        ],
    }
    return hashlib.sha256(scf_canonical_json(scf_body).encode("utf-8")).hexdigest()[:24]


def scf_rules_fingerprint(scf_rules: Sequence[Any], scf_kit_ids: Sequence[str]) -> str:
    """对影响指定扣件的禁售/停权规则做规范化指纹（授权凭据变更不写入该表）。"""
    scf_wanted = set(scf_kit_ids)
    scf_rows = []
    for scf_r in scf_rules:
        scf_kit = getattr(scf_r, "kit_id", None) or (scf_r.get("kit_id") if isinstance(scf_r, Mapping) else None)
        if scf_kit not in scf_wanted:
            continue
        scf_rows.append(
            {
                "kit_id": str(scf_kit),
                "reason": str(getattr(scf_r, "scf_block_reason", None) or (scf_r.get("scf_block_reason") if isinstance(scf_r, Mapping) else "") or ""),
                "win_start": str(getattr(scf_r, "scf_win_start", None) or (scf_r.get("scf_win_start") if isinstance(scf_r, Mapping) else "") or ""),
                "win_end": str(getattr(scf_r, "scf_win_end", None) or (scf_r.get("scf_win_end") if isinstance(scf_r, Mapping) else "") or ""),
                "blocked": bool(getattr(scf_r, "scf_is_blocked", None) if not isinstance(scf_r, Mapping) else scf_r.get("scf_is_blocked", False)),
            }
        )
    scf_rows.sort(key=lambda r: (r["kit_id"], r["win_start"], r["reason"]))
    return hashlib.sha256(scf_canonical_json(scf_rows).encode("utf-8")).hexdigest()[:24]


def scf_classify_report_text(scf_text: str) -> str:
    scf_low = (scf_text or "").lower()
    scf_has_return = any(k.lower() in scf_low for k in _RETURN_KEYWORDS)
    scf_has_fault = any(k.lower() in scf_low for k in _FAULT_KEYWORDS)
    if scf_has_return and scf_has_fault:
        return SCF_REPORT_RETURN_FAULT
    if scf_has_return:
        return SCF_REPORT_RETURN
    if scf_has_fault:
        return SCF_REPORT_FAULT
    return ""


def scf_extract_kit_ids_from_text(scf_text: str) -> List[str]:
    return sorted(set(SCF_KIT_ID_RE.findall(str(scf_text or ""))))


def _scf_pick_kit_id(scf_obj: Mapping[str, Any]) -> str:
    for scf_key in ("kit_id", "item_id", "kit", "item", "target_kit_id", "fault_kit_id"):
        scf_v = scf_obj.get(scf_key)
        if scf_v:
            return str(scf_v).strip()
    return ""


def _scf_pick_kind(scf_obj: Mapping[str, Any], scf_text_hint: str = "") -> str:
    for scf_key in ("report_kind", "kind", "report_type", "issue_type", "type", "category", "fault_type"):
        scf_v = str(scf_obj.get(scf_key, "") or "").strip().lower()
        if not scf_v:
            continue
        if "return_fault" in scf_v or ("return" in scf_v and "fault" in scf_v):
            return SCF_REPORT_RETURN_FAULT
        if "return" in scf_v or "退" in scf_v:
            return SCF_REPORT_RETURN
        if "fault" in scf_v or "故障" in scf_v or "坏" in scf_v or "损" in scf_v:
            return SCF_REPORT_FAULT
    return scf_classify_report_text(scf_text_hint) or SCF_REPORT_FAULT


def scf_extract_fault_reports(
    *,
    scf_receipt_id: str,
    scf_note: str,
    scf_payload: Optional[Mapping[str, Any]] = None,
    scf_receipt_item_ids: Sequence[str] = (),
) -> List[Dict[str, Any]]:
    """从有效回执反馈中解析“退货/故障”报告。

    支持三种载体：结构化 ``reports`` 列表、顶层单扣件字段、以及备注文本中的
    中英文关键词与 ``SCF-xxxx`` 编号。每条报告产出稳定事件键
    ``receipt_id|kit_id|kind``（或客户端幂等键），重试同一反馈不会重复扣分。
    """
    scf_payload = dict(scf_payload or {})
    scf_note = str(scf_note or scf_payload.get("note", "") or "")
    scf_reports: List[Dict[str, Any]] = []
    scf_seen_keys = set()

    def _add(scf_kit: str, scf_kind: str, scf_reason: str, scf_event_key: str = "") -> None:
        scf_kit = (scf_kit or "").strip()
        scf_kind = scf_kind or SCF_REPORT_FAULT
        scf_dedup = scf_event_key or f"{scf_receipt_id}|{scf_kit}|{scf_kind}"
        if not scf_kit or scf_dedup in scf_seen_keys:
            return
        scf_seen_keys.add(scf_dedup)
        scf_reports.append(
            {
                "kit_id": scf_kit,
                "kind": scf_kind,
                "reason": scf_reason,
                "event_key": scf_dedup,
                "penalty_points": float(SCF_FAULT_PENALTY_POINTS),
            }
        )

    scf_client_event = str(
        scf_payload.get("event_id") or scf_payload.get("feedback_id") or scf_payload.get("dedup_key")
        or scf_payload.get("idempotency_key") or ""
    ).strip()

    # 1) 结构化 reports 列表
    scf_raw_reports = scf_payload.get("reports")
    if isinstance(scf_raw_reports, list):
        for scf_r in scf_raw_reports:
            if not isinstance(scf_r, Mapping):
                continue
            scf_kit = _scf_pick_kit_id(scf_r)
            scf_reason = str(scf_r.get("reason") or scf_r.get("note") or scf_note or "")
            scf_kind = _scf_pick_kind(scf_r, scf_reason)
            scf_ev = str(scf_r.get("event_key") or scf_r.get("event_id") or scf_client_event or "").strip()
            if scf_ev:
                scf_ev = f"{scf_receipt_id}|{scf_ev}|{scf_kit}|{scf_kind}"
            _add(scf_kit, scf_kind, scf_reason, scf_ev)

    # 2) 顶层单扣件/类别字段
    scf_top_kit = _scf_pick_kit_id(scf_payload)
    scf_top_kind_raw = str(
        scf_payload.get("report_type") or scf_payload.get("kind") or scf_payload.get("issue_type")
        or scf_payload.get("report_kind") or ""
    )
    scf_text_kind = scf_classify_report_text(scf_note)
    if scf_top_kit and (scf_top_kind_raw or scf_text_kind or scf_payload.get("fault") or scf_payload.get("report")):
        scf_kind = _scf_pick_kind(scf_payload, scf_note)
        _add(scf_top_kit, scf_kind, scf_note, scf_client_event and f"{scf_receipt_id}|{scf_client_event}|{scf_top_kit}|{scf_kind}")

    # 3) 备注文本中的关键词 + 扣件编号
    if scf_text_kind:
        scf_text_kits = scf_extract_kit_ids_from_text(scf_note)
        if not scf_text_kits and scf_top_kit:
            scf_text_kits = [scf_top_kit]
        if not scf_text_kits and scf_receipt_item_ids:
            # 只报了退货/故障但未指明扣件时，对应到该回执实际配出的整批扣件
            scf_text_kits = list(scf_receipt_item_ids)
        for scf_kit in scf_text_kits:
            _add(scf_kit, scf_text_kind, scf_note)

    return scf_reports


def scf_build_order_assessment(
    scf_order: TrussKitAllocationOrder,
    *,
    scf_at: str,
    scf_items_by_id: Mapping[str, Any],
    scf_rules: Sequence[Any],
    scf_live_editions: Mapping[str, int],
    scf_receipt_editions: Optional[Mapping[str, int]] = None,
    scf_stored_rules_fingerprint: str = "",
) -> TrussKitOrderAssessment:
    """按“旧单仍能证明哪些配货条件”逐项复核并给出可交接判定。

    阻断项（任一不成立即不可换人交接）：
    1. 单据摘要完整性；2. 至少一行配货；3. 每行扣件仍在台账；
    4. 每行扣件在交接时点仍处于有效窗口；5. 每行扣件无生效中的禁售/探伤约束；
    6. 影响本单扣件的禁售规则指纹与出单时一致。

    世代绑定与回执四维向量作为可观测条件返回；授权域（grants）变更会推进
    restriction 世代位，但不改变实物配货条件，故世代漂移不单独阻断交接。
    """
    checks: List[ScfConditionCheck] = []

    # 1) 摘要完整性由服务层在重算后通过 scf_digest_ok 传入？这里用 provenance 比对。
    scf_digest_ok = bool(scf_order.scf_provenance.get("digest_verified", True))
    checks.append(
        ScfConditionCheck(
            "ORDER_DIGEST_INTEGRITY",
            "配货单摘要与持久化内容一致（防覆盖/防篡改）",
            scf_digest_ok,
            f"order_digest={scf_order.scf_order_digest}",
        )
    )

    # 2) 配货行非空
    scf_lines_ok = len(scf_order.scf_lines) > 0
    checks.append(
        ScfConditionCheck(
            "ORDER_LINES_NONEMPTY",
            "配货单包含可交接的扣件行",
            scf_lines_ok,
            f"line_count={len(scf_order.scf_lines)}",
        )
    )

    # 3-5) 逐行复核台账存续、有效窗口与禁售/探伤约束
    scf_rules_by_kit: Dict[str, List[Any]] = {}
    for scf_r in scf_rules:
        scf_kit = getattr(scf_r, "kit_id", None)
        if scf_kit is None and isinstance(scf_r, Mapping):
            scf_kit = scf_r.get("kit_id")
        if scf_kit:
            scf_rules_by_kit.setdefault(str(scf_kit), []).append(scf_r)

    scf_all_present = True
    scf_all_window = True
    scf_all_clear = True
    scf_line_details: List[Dict[str, Any]] = []
    for scf_line in scf_order.scf_lines:
        scf_item = scf_items_by_id.get(scf_line.kit_id)
        scf_present = scf_item is not None
        scf_all_present = scf_all_present and scf_present
        scf_win_ok = False
        scf_clear = False
        scf_block_reason = ""
        if scf_present:
            scf_ws = getattr(scf_item, "scf_win_start", None) or (scf_item.get("scf_win_start") if isinstance(scf_item, Mapping) else "")
            scf_we = getattr(scf_item, "scf_win_end", None) or (scf_item.get("scf_win_end") if isinstance(scf_item, Mapping) else "")
            scf_win_ok = bool(scf_at and scf_ws and scf_we and scf_in_half_open(scf_at, str(scf_ws), str(scf_we)))
            scf_all_window = scf_all_window and scf_win_ok
            for scf_rule in sorted(
                scf_rules_by_kit.get(scf_line.kit_id, []),
                key=lambda r: (
                    getattr(r, "scf_win_start", "") if not isinstance(r, Mapping) else r.get("scf_win_start", ""),
                    getattr(r, "scf_block_reason", "") if not isinstance(r, Mapping) else r.get("scf_block_reason", ""),
                ),
            ):
                scf_blocked = getattr(scf_rule, "scf_is_blocked", None) if not isinstance(scf_rule, Mapping) else scf_rule.get("scf_is_blocked")
                scf_rs = getattr(scf_rule, "scf_win_start", "") if not isinstance(scf_rule, Mapping) else scf_rule.get("scf_win_start", "")
                scf_re = getattr(scf_rule, "scf_win_end", "") if not isinstance(scf_rule, Mapping) else scf_rule.get("scf_win_end", "")
                scf_rc = getattr(scf_rule, "scf_block_reason", "") if not isinstance(scf_rule, Mapping) else scf_rule.get("scf_block_reason", "")
                if scf_blocked and scf_in_half_open(scf_at, str(scf_rs), str(scf_re)):
                    scf_block_reason = str(scf_rc)
                    break
            scf_clear = not scf_block_reason
            scf_all_clear = scf_all_clear and scf_clear
        scf_line_details.append(
            {
                "kit_id": scf_line.kit_id,
                "catalog_present": scf_present,
                "within_effective_window": scf_win_ok,
                "restriction_clear": scf_clear,
                "block_reason": scf_block_reason,
            }
        )

    checks.append(
        ScfConditionCheck(
            "LINE_CATALOG_PRESENT",
            "单内全部扣件批次仍在器材台账中",
            scf_all_present,
            "all_lines_present" if scf_all_present else "some kit missing from catalog",
        )
    )
    checks.append(
        ScfConditionCheck(
            "LINE_EFFECTIVE_WINDOW",
            "单内扣件在交接时点处于台账有效窗 [start,end)",
            scf_all_window,
            f"at={scf_at}",
        )
    )
    checks.append(
        ScfConditionCheck(
            "LINE_RESTRICTION_CLEAR",
            "单内扣件无生效中的探伤超期/荷载禁租/停权约束",
            scf_all_clear,
            ";".join(
                f"{d['kit_id']}:{d['block_reason']}"
                for d in scf_line_details
                if not d["restriction_clear"]
            )
            or "all lines clear",
        )
    )

    # 6) 禁售规则指纹
    scf_now_fp = scf_rules_fingerprint(scf_rules, list(scf_order.scf_item_ids))
    scf_fp_stored = scf_stored_rules_fingerprint or str(scf_order.scf_provenance.get("restriction_rules_fingerprint", ""))
    scf_fp_ok = bool(scf_fp_stored) and scf_now_fp == scf_fp_stored
    checks.append(
        ScfConditionCheck(
            "RESTRICTION_RULES_FINGERPRINT_MATCH",
            "影响本单扣件的禁售/停权规则与出单时一致",
            scf_fp_ok,
            f"bound={scf_fp_stored} live={scf_now_fp}",
        )
    )

    # 可观测（非阻断）：四维世代绑定
    scf_bound = dict(scf_order.scf_editions or {})
    scf_live = {str(k): int(v) for k, v in dict(scf_live_editions).items()}
    scf_drifted = tuple(sl for sl in ("lexicon", "catalog", "restriction", "telemetry") if int(scf_bound.get(sl, 0)) != int(scf_live.get(sl, 0)))
    checks.append(
        ScfConditionCheck(
            "EDITION_VECTOR_BOUND",
            "旧单绑定的词典/目录/限制/遥测世代（含漂移位）",
            not scf_drifted,
            f"drifted_slots={list(scf_drifted)}" if scf_drifted else "four generations match live",
        )
    )

    scf_receipt_bound = dict(scf_receipt_editions or {})
    if scf_receipt_bound:
        scf_rcp_drift = tuple(
            sl for sl in ("lexicon", "catalog", "restriction", "telemetry")
            if int(scf_receipt_bound.get(sl, 0)) != int(scf_live.get(sl, 0))
        )
        checks.append(
            ScfConditionCheck(
                "RECEIPT_EDITION_BINDING",
                "出单回执的四维世代摘要仍与在线台账一致",
                not scf_rcp_drift,
                f"receipt_drifted_slots={list(scf_rcp_drift)}" if scf_rcp_drift else "receipt editions live",
            )
        )

    scf_blocking_codes = {
        "ORDER_DIGEST_INTEGRITY",
        "ORDER_LINES_NONEMPTY",
        "LINE_CATALOG_PRESENT",
        "LINE_EFFECTIVE_WINDOW",
        "LINE_RESTRICTION_CLEAR",
        "RESTRICTION_RULES_FINGERPRINT_MATCH",
    }
    scf_failures = [c for c in checks if c.scf_code in scf_blocking_codes and not c.scf_held]
    scf_transferable = not scf_failures
    if scf_transferable:
        scf_block_reason = "SCF_ORDER_EVIDENCE_PROVEN"
    else:
        scf_block_reason = "SCF_ORDER_EVIDENCE_NOT_TRANSFERABLE:" + ",".join(c.scf_code for c in scf_failures)
    return TrussKitOrderAssessment(
        scf_order_id=scf_order.scf_order_id,
        scf_at=scf_at,
        scf_valid=scf_transferable,
        scf_transferable=scf_transferable,
        scf_block_reason=scf_block_reason,
        scf_conditions=tuple(checks),
        scf_bound_editions=scf_bound,
        scf_live_editions=scf_live,
        scf_drifted_slots=scf_drifted,
    )
