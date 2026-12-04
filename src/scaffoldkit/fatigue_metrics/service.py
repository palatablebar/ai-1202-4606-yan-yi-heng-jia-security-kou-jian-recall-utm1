import sqlite3
from typing import Any, Dict, List, Sequence

from scaffoldkit.truss_registry.contracts import TrussKitCatalogItem
from scaffoldkit.fatigue_metrics.contracts import TrussKitSignalBundle, TrussKitTelemetryPoint
from scaffoldkit.fatigue_metrics.cycle_sensor import (
    scf_compute_srm_guardrail,
    scf_convert_to_canonical_unit,
    scf_resolve_point_in_time_signals,
)


class TrussKitTelemetryService:
    def __init__(self, scf_conn: sqlite3.Connection) -> None:
        self._scf_conn = scf_conn

    def current_scf_tel_gen(self) -> int:
        scf_row = self._scf_conn.execute(
            "SELECT scf_generation FROM scf_edition_ledger WHERE scf_domain_slot = ?",
            ("telemetry",),
        ).fetchone()
        return int(scf_row[0]) if scf_row else 1

    def active_scf_schema(self) -> str:
        scf_row = self._scf_conn.execute(
            "SELECT scf_state_json FROM scf_runtime_state WHERE scf_state_key = ?",
            ("scf_telemetry_schema",),
        ).fetchone()
        return str(scf_row[0]) if scf_row else "v2"

    def list_scf_points(self) -> List[TrussKitTelemetryPoint]:
        scf_rows = self._scf_conn.execute(
            "SELECT kit_id, scf_obs_val, scf_obs_unit, scf_schema_ver, scf_sampled_at, scf_arrived_at, scf_exp_arm, scf_arm_impr, scf_arm_fail "
            "FROM scf_telemetry_feed ORDER BY scf_sampled_at ASC, scf_arrived_at ASC"
        ).fetchall()
        return [
            TrussKitTelemetryPoint(
                kit_id=r[0],
                scf_obs_val=float(r[1]),
                scf_obs_unit=r[2],
                scf_schema_ver=r[3],
                scf_sampled_at=r[4],
                scf_arrived_at=r[5],
                scf_exp_arm=r[6],
                scf_arm_impr=int(r[7]),
                scf_arm_fail=int(r[8]),
            )
            for r in scf_rows
        ]

    def ingest_scf_point(self, scf_payload: Dict[str, Any], scf_at: str) -> Dict[str, Any]:
        scf_tid = str(scf_payload.get("kit_id", scf_payload.get("item_id", ""))).strip()
        scf_u = str(scf_payload.get("unit", "kN")).strip()
        scf_sv = str(scf_payload.get("schema_ver", "v2")).strip()
        scf_sa = str(scf_payload.get("sampled_at", scf_at)).strip()
        scf_ia = str(scf_payload.get("ingested_at", scf_at)).strip()
        scf_rv = float(scf_payload.get("value", scf_payload.get("raw_value", 0.0)))
        scf_cv, scf_cu = scf_convert_to_canonical_unit(scf_rv, scf_u)
        scf_arm = str(scf_payload.get("arm", "")).strip()
        scf_exp = int(scf_payload.get("exposures", 0))
        scf_fl = int(scf_payload.get("failures", 0))
        if not scf_tid:
            raise ValueError("SCF_MISSING_TELEMETRY_ID")
        with self._scf_conn:
            self._scf_conn.execute(
                "INSERT INTO scf_telemetry_feed "
                "(kit_id, scf_obs_val, scf_obs_unit, scf_schema_ver, scf_sampled_at, scf_arrived_at, scf_exp_arm, scf_arm_impr, scf_arm_fail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (scf_tid, scf_rv, scf_u, scf_sv, scf_sa, scf_ia, scf_arm, scf_exp, scf_fl),
            )
            self._scf_conn.execute(
                "INSERT INTO scf_runtime_state (scf_state_key, scf_state_json, scf_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(scf_state_key) DO UPDATE SET scf_state_json=excluded.scf_state_json, scf_updated_at=excluded.scf_updated_at",
                ("scf_telemetry_schema", scf_sv, scf_at),
            )
            self._scf_conn.execute(
                "UPDATE scf_edition_ledger SET scf_generation = scf_generation + 1, scf_updated_at = ? WHERE scf_domain_slot = ?",
                (scf_at, "telemetry"),
            )
        return {
            "kit_id": scf_tid,
            "canonical_value": scf_cv,
            "canonical_unit": scf_cu,
            "schema_ver": scf_sv,
            "telemetry_generation": self.current_scf_tel_gen(),
        }

    def resolve_scf_bundle(self, rig_packs: Sequence[TrussKitCatalogItem], scf_at: str) -> TrussKitSignalBundle:
        scf_readings = self.list_scf_points()
        scf_res = scf_resolve_point_in_time_signals(rig_packs, scf_readings, scf_at)
        scf_grd = scf_compute_srm_guardrail(scf_readings, scf_at)
        return TrussKitSignalBundle(
            scf_tel_gen=self.current_scf_tel_gen(),
            scf_active_schema=self.active_scf_schema(),
            scf_signals=scf_res,
            scf_guardrail=scf_grd,
        )
