"""器材员授权统一闸门：授权窗口按左闭右开 ``[win_start, win_end)`` 判定。

授权凭据保存在 ``scf_runtime_state`` 的 ``scf_grant:<user_id>`` 文档中，与
``TrussKitRestrictionService.upsert_scf_grant`` 写入格式保持一致。撤权
（``revoked=true``）或授权超期（当前时点越过 ``win_end``）都必须在配货查询、
回执核验与换人交接入口被硬拦下（HTTP 映射为 403）。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any, Dict, Optional

SCF_GRANT_KEY_PREFIX = "scf_grant:"

#: 授权状态原因码
SCF_AUTH_OK = "SCF_OPERATOR_AUTHORIZED"
SCF_AUTH_NO_GRANT = "SCF_OPERATOR_GRANT_NOT_FOUND"
SCF_AUTH_REVOKED = "SCF_OPERATOR_REVOKED"
SCF_AUTH_EXPIRED = "SCF_OPERATOR_AUTH_EXPIRED"
SCF_AUTH_NOT_STARTED = "SCF_OPERATOR_AUTH_NOT_STARTED"
SCF_AUTH_UNNAMED = "SCF_OPERATOR_UNNAMED"


class TrussKitOperatorAuthError(RuntimeError):
    """器材员授权超期、被撤销或缺少授权凭据时抛出。"""

    def __init__(
        self,
        scf_reason_code: str,
        scf_user_id: str = "",
        scf_at: str = "",
        scf_grant: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(scf_reason_code)
        self.scf_reason_code = scf_reason_code
        self.scf_user_id = scf_user_id
        self.scf_at = scf_at
        self.scf_grant = scf_grant or {}

    def serialize_scf_auth_error(self) -> Dict[str, Any]:
        return {
            "error": self.scf_reason_code,
            "reason_code": self.scf_reason_code,
            "user_id": self.scf_user_id,
            "at": self.scf_at,
            "grant": dict(self.scf_grant),
            "blocked": True,
        }


@dataclass(frozen=True)
class ScfOperatorAuthDecision:
    scf_user_id: str
    scf_authorized: bool
    scf_reason_code: str
    scf_at: str = ""
    scf_win_start: str = ""
    scf_win_end: str = ""
    scf_revoked: bool = False

    def serialize_scf_decision(self) -> Dict[str, Any]:
        return {
            "user_id": self.scf_user_id,
            "authorized": self.scf_authorized,
            "reason_code": self.scf_reason_code,
            "at": self.scf_at,
            "win_start": self.scf_win_start,
            "win_end": self.scf_win_end,
            "revoked": self.scf_revoked,
        }


def scf_grant_state_key(scf_user_id: str) -> str:
    return f"{SCF_GRANT_KEY_PREFIX}{(scf_user_id or '').strip()}"


def scf_load_grant_doc(scf_conn: sqlite3.Connection, scf_user_id: str) -> Optional[Dict[str, Any]]:
    """从运行时状态表读取器材员授权文档；不存在返回 None。"""
    scf_uid = (scf_user_id or "").strip()
    if not scf_uid:
        return None
    scf_row = scf_conn.execute(
        "SELECT scf_state_json FROM scf_runtime_state WHERE scf_state_key = ?",
        (scf_grant_state_key(scf_uid),),
    ).fetchone()
    if scf_row is None:
        return None
    try:
        scf_doc = json.loads(scf_row[0])
    except (TypeError, json.JSONDecodeError):
        return None
    return scf_doc if isinstance(scf_doc, dict) else None


def scf_grant_is_active(scf_at: str, scf_win_start: str, scf_win_end: str) -> bool:
    """授权有效窗与禁售窗一致采用左闭右开：``start <= at < end``。"""
    return bool(scf_win_start and scf_win_end and scf_win_start <= scf_at < scf_win_end)


def scf_evaluate_operator_grant(
    scf_user_id: str,
    scf_grant_doc: Optional[Dict[str, Any]],
    scf_at: str,
) -> ScfOperatorAuthDecision:
    """对一份授权文档做撤销与时间窗判定。"""
    scf_uid = (scf_user_id or "").strip()
    if scf_grant_doc is None:
        return ScfOperatorAuthDecision(scf_uid, False, SCF_AUTH_NO_GRANT, scf_at=scf_at)
    scf_ws = str(scf_grant_doc.get("win_start", ""))
    scf_we = str(scf_grant_doc.get("win_end", ""))
    scf_revoked = bool(scf_grant_doc.get("revoked", False))
    if scf_revoked:
        return ScfOperatorAuthDecision(scf_uid, False, SCF_AUTH_REVOKED, scf_at, scf_ws, scf_we, True)
    if scf_at and scf_ws and scf_at < scf_ws:
        return ScfOperatorAuthDecision(scf_uid, False, SCF_AUTH_NOT_STARTED, scf_at, scf_ws, scf_we, False)
    if scf_at and scf_we and scf_at >= scf_we:
        return ScfOperatorAuthDecision(scf_uid, False, SCF_AUTH_EXPIRED, scf_at, scf_ws, scf_we, False)
    return ScfOperatorAuthDecision(scf_uid, True, SCF_AUTH_OK, scf_at, scf_ws, scf_we, False)


def scf_authorize_operator(
    scf_conn: sqlite3.Connection,
    scf_user_id: Optional[str],
    scf_at: str,
    *,
    scf_require_grant: bool = False,
) -> Optional[ScfOperatorAuthDecision]:
    """配货/核验入口的统一授权闸门。

    - 未提供用户标识：匿名/系统调用，返回 ``None``（沿用既有公开查询契约）。
    - 提供了标识但查无授权文档：``require_grant=True``（出单/交接等器材员动作）
      时硬拦；否则按既有匿名降级语义放行。
    - 授权文档存在但已撤销或超期：一律抛出
      :class:`TrussKitOperatorAuthError`，由 HTTP 层映射 403。
    """
    scf_uid = (scf_user_id or "").strip()
    if not scf_uid:
        return None
    scf_doc = scf_load_grant_doc(scf_conn, scf_uid)
    if scf_doc is None:
        if scf_require_grant:
            raise TrussKitOperatorAuthError(SCF_AUTH_NO_GRANT, scf_uid, scf_at, {})
        return ScfOperatorAuthDecision(scf_uid, True, SCF_AUTH_NO_GRANT, scf_at=scf_at)
    scf_decision = scf_evaluate_operator_grant(scf_uid, scf_doc, scf_at)
    if not scf_decision.scf_authorized:
        raise TrussKitOperatorAuthError(
            scf_decision.scf_reason_code,
            scf_uid,
            scf_at,
            scf_doc,
        )
    return scf_decision
