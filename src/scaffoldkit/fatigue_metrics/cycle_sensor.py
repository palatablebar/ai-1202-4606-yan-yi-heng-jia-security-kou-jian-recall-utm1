from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import math
from typing import Dict, List, Sequence, Tuple

from scaffoldkit.truss_registry.contracts import TrussKitCatalogItem
from scaffoldkit.fatigue_metrics.contracts import (
    TrussKitGuardrailSummary,
    TrussKitResolvedSignal,
    TrussKitTelemetryPoint,
)

_SCF_PRI_UNIT = "kN"
_SCF_ALT_UNIT = "N"
_SCF_ALT_SCALE = Decimal("0.0010000000")


def scf_convert_to_canonical_unit(scf_val: float, scf_unit: str) -> Tuple[float, str]:
    scf_cu = scf_unit.strip()
    scf_dv = Decimal(str(scf_val))
    if scf_cu == _SCF_PRI_UNIT:
        scf_q = scf_dv.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        return float(scf_q), _SCF_PRI_UNIT
    if scf_cu == _SCF_ALT_UNIT:
        scf_c = (scf_dv * _SCF_ALT_SCALE).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        return float(scf_c), _SCF_PRI_UNIT
    raise ValueError(f"SCF_UNSUPPORTED_UNIT: {scf_cu}")


def scf_welford_standardize(scf_vals: Dict[str, float], scf_eps: float = 1e-9) -> Dict[str, float]:
    if not scf_vals:
        return {}
    scf_keys = sorted(scf_vals)
    scf_n = 0
    scf_mu = 0.0
    scf_m2 = 0.0
    for scf_k in scf_keys:
        scf_x = float(scf_vals[scf_k])
        scf_n += 1
        scf_d1 = scf_x - scf_mu
        scf_mu += scf_d1 / scf_n
        scf_d2 = scf_x - scf_mu
        scf_m2 += scf_d1 * scf_d2
    scf_var = max(0.0, scf_m2 / scf_n)
    scf_den = math.sqrt(scf_var + scf_eps)
    return {scf_k: (float(scf_vals[scf_k]) - scf_mu) / scf_den for scf_k in scf_keys}


def scf_time_decay(scf_samp_iso: str, scf_at: str, scf_hl_h: float = 24.0) -> float:
    scf_t0 = datetime.fromisoformat(scf_samp_iso.replace("Z", "+00:00"))
    scf_t1 = datetime.fromisoformat(scf_at.replace("Z", "+00:00"))
    scf_age = max(0.0, (scf_t1 - scf_t0).total_seconds() / 3600.0)
    return math.exp(-math.log(2.0) * scf_age / max(1.0, scf_hl_h))


def scf_compute_srm_guardrail(
    scf_readings: Sequence[TrussKitTelemetryPoint],
    scf_at: str,
) -> TrussKitGuardrailSummary:
    _ = (scf_readings, scf_at)
    return TrussKitGuardrailSummary()


def scf_resolve_point_in_time_signals(
    rig_packs: Sequence[TrussKitCatalogItem],
    scf_readings: Sequence[TrussKitTelemetryPoint],
    scf_at: str,
) -> Dict[str, TrussKitResolvedSignal]:
    scf_latest: Dict[str, TrussKitTelemetryPoint] = {}
    scf_late = set()
    for scf_obs in scf_readings:
        if scf_obs.scf_sampled_at <= scf_at and scf_obs.scf_arrived_at <= scf_at:
            scf_prev = scf_latest.get(scf_obs.kit_id)
            if scf_prev is None or (scf_obs.scf_sampled_at, scf_obs.scf_arrived_at) >= (scf_prev.scf_sampled_at, scf_prev.scf_arrived_at):
                scf_latest[scf_obs.kit_id] = scf_obs
        else:
            scf_late.add(scf_obs.kit_id)

    scf_nums: Dict[str, float] = {}
    scf_st: Dict[str, Tuple[str, str, str, float]] = {}
    for rig_pack in sorted(rig_packs, key=lambda x: x.kit_id):
        scf_obs = scf_latest.get(rig_pack.kit_id)
        if scf_obs is not None:
            try:
                scf_cv, _ = scf_convert_to_canonical_unit(scf_obs.scf_obs_val, scf_obs.scf_obs_unit)
                scf_dc = scf_time_decay(scf_obs.scf_sampled_at, scf_at)
                scf_nums[rig_pack.kit_id] = scf_cv
                scf_st[rig_pack.kit_id] = ("telemetry_live", scf_obs.scf_schema_ver, "", scf_dc)
                continue
            except ValueError:
                pass
        scf_fbr = "SCF_TELEMETRY_LATE_FALLBACK" if rig_pack.kit_id in scf_late else "SCF_CATALOG_NOMINAL_FALLBACK"
        scf_nums[rig_pack.kit_id] = float(rig_pack.safe_load_kn)
        scf_st[rig_pack.kit_id] = ("catalog_fallback", "nominal", scf_fbr, 1.0)

    scf_zmap = scf_welford_standardize(scf_nums)
    scf_res: Dict[str, TrussKitResolvedSignal] = {}
    for scf_iid in sorted(scf_nums):
        scf_sk, scf_sv, scf_fb, scf_dc = scf_st[scf_iid]
        scf_res[scf_iid] = TrussKitResolvedSignal(
            kit_id=scf_iid,
            scf_canon_val=scf_nums[scf_iid],
            scf_obs_unit=_SCF_PRI_UNIT,
            scf_zscore=scf_zmap.get(scf_iid, 0.0),
            scf_src_kind=scf_sk,
            scf_schema_ver=scf_sv,
            scf_fb_reason=scf_fb,
            scf_decay=scf_dc,
        )
    return scf_res
