"""退货/故障降权台账：有效回执反馈 -> 扣件降权事件（重试幂等）。

同一张回执对同一扣件的同一类报告只记一次扣分（稳定事件键唯一约束）；
重复提交/HTTP 重试不会重复扣分。不同回执的新故障事件可以累计降权。
"""

from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Mapping, Optional, Sequence

from scaffoldkit.allocation_orders.contracts import TrussKitPenaltyRecord
from scaffoldkit.allocation_orders.order_book import (
    scf_build_penalty_id,
    scf_extract_fault_reports,
)


class TrussKitPenaltyLedger:
    """管理 ``scf_kit_penalties`` 降权事件与排序降权分值映射。"""

    def __init__(self, scf_conn: sqlite3.Connection) -> None:
        self._scf_conn = scf_conn

    def record_from_feedback(
        self,
        *,
        scf_receipt_id: str,
        scf_note: str,
        scf_payload: Optional[Mapping[str, Any]] = None,
        scf_receipt_item_ids: Sequence[str] = (),
        scf_at: str,
    ) -> Dict[str, Any]:
        """解析并落库退货/故障报告，返回本次新增/去重事件与最新降权映射。"""
        scf_reports = scf_extract_fault_reports(
            scf_receipt_id=scf_receipt_id,
            scf_note=scf_note,
            scf_payload=scf_payload or {},
            scf_receipt_item_ids=scf_receipt_item_ids,
        )
        recorded: List[Dict[str, Any]] = []
        deduped: List[Dict[str, Any]] = []
        with self._scf_conn:
            for scf_rep in scf_reports:
                scf_event_key = str(scf_rep["event_key"])
                scf_pen_id = scf_build_penalty_id(scf_event_key)
                scf_cur = self._scf_conn.execute(
                    "SELECT scf_penalty_id FROM scf_kit_penalties WHERE scf_event_key = ?",
                    (scf_event_key,),
                ).fetchone()
                if scf_cur is not None:
                    deduped.append(
                        {
                            "kit_id": scf_rep["kit_id"],
                            "kind": scf_rep["kind"],
                            "event_key": scf_event_key,
                            "penalty_points": float(scf_rep["penalty_points"]),
                            "deduped": True,
                        }
                    )
                    continue
                # ON CONFLICT DO NOTHING：即使两个重试请求并发到达，唯一事件键也只落一条扣分。
                scf_cur_cursor = self._scf_conn.execute(
                    "INSERT INTO scf_kit_penalties "
                    "(scf_penalty_id, scf_event_key, kit_id, scf_receipt_id, scf_report_kind, "
                    "scf_penalty_points, scf_reason, scf_reported_at, scf_created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(scf_event_key) DO NOTHING",
                    (
                        scf_pen_id,
                        scf_event_key,
                        scf_rep["kit_id"],
                        scf_receipt_id,
                        scf_rep["kind"],
                        float(scf_rep["penalty_points"]),
                        str(scf_rep.get("reason", ""))[:500],
                        scf_at,
                        scf_at,
                    ),
                )
                if scf_cur_cursor.rowcount <= 0:
                    deduped.append(
                        {
                            "kit_id": scf_rep["kit_id"],
                            "kind": scf_rep["kind"],
                            "event_key": scf_event_key,
                            "penalty_points": float(scf_rep["penalty_points"]),
                            "deduped": True,
                        }
                    )
                    continue
                recorded.append(
                    TrussKitPenaltyRecord(
                        scf_penalty_id=scf_pen_id,
                        scf_event_key=scf_event_key,
                        kit_id=scf_rep["kit_id"],
                        scf_receipt_id=scf_receipt_id,
                        scf_report_kind=scf_rep["kind"],
                        scf_penalty_points=float(scf_rep["penalty_points"]),
                        scf_reason=str(scf_rep.get("reason", "")),
                        scf_reported_at=scf_at,
                    ).serialize_scf_penalty()
                )
        scf_map = self.load_scf_penalty_map()
        scf_by_kit: Dict[str, float] = {}
        for scf_pen in self.list_scf_penalties():
            scf_by_kit[scf_pen.kit_id] = scf_by_kit.get(scf_pen.kit_id, 0.0) + scf_pen.scf_penalty_points
        return {
            "fault_reports_detected": len(scf_reports),
            "penalties_recorded": len(recorded),
            "penalties_deduped": len(deduped),
            "recorded_penalties": recorded,
            "deduped_reports": deduped,
            "penalty_points_by_kit": {k: round(v, 6) for k, v in scf_by_kit.items()},
            "penalty_map": {k: round(v, 6) for k, v in scf_map.items()},
            "penalized_kit_ids": sorted(scf_by_kit.keys()),
        }

    def load_scf_penalty_map(self) -> Dict[str, float]:
        """返回 ``kit_id -> 累计降权分值``，供 M6 排序扣分。"""
        scf_rows = self._scf_conn.execute(
            "SELECT kit_id, COALESCE(SUM(scf_penalty_points), 0.0) FROM scf_kit_penalties GROUP BY kit_id"
        ).fetchall()
        return {str(r[0]): float(r[1]) for r in scf_rows if r[0]}

    def list_scf_penalties(self, scf_kit_id: Optional[str] = None) -> List[TrussKitPenaltyRecord]:
        if scf_kit_id:
            scf_rows = self._scf_conn.execute(
                "SELECT scf_penalty_id, scf_event_key, kit_id, scf_receipt_id, scf_report_kind, "
                "scf_penalty_points, scf_reason, scf_reported_at FROM scf_kit_penalties "
                "WHERE kit_id = ? ORDER BY scf_reported_at ASC, scf_penalty_id ASC",
                (scf_kit_id,),
            ).fetchall()
        else:
            scf_rows = self._scf_conn.execute(
                "SELECT scf_penalty_id, scf_event_key, kit_id, scf_receipt_id, scf_report_kind, "
                "scf_penalty_points, scf_reason, scf_reported_at FROM scf_kit_penalties "
                "ORDER BY scf_reported_at ASC, scf_penalty_id ASC"
            ).fetchall()
        return [
            TrussKitPenaltyRecord(
                scf_penalty_id=r[0],
                scf_event_key=r[1],
                kit_id=r[2],
                scf_receipt_id=r[3],
                scf_report_kind=r[4],
                scf_penalty_points=float(r[5]),
                scf_reason=r[6] or "",
                scf_reported_at=r[7],
            )
            for r in scf_rows
        ]
