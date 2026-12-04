from dataclasses import dataclass, field
from typing import Any, Dict


@dataclass(frozen=True)
class TrussKitTelemetryPoint:
    kit_id: str
    scf_obs_val: float
    scf_obs_unit: str
    scf_schema_ver: str
    scf_sampled_at: str
    scf_arrived_at: str
    scf_exp_arm: str = ""
    scf_arm_impr: int = 0
    scf_arm_fail: int = 0

    def serialize_scf_point(self) -> Dict[str, Any]:
        return {
            "kit_id": self.kit_id,
            "raw_value": self.scf_obs_val,
            "unit": self.scf_obs_unit,
            "schema_ver": self.scf_schema_ver,
            "sampled_at": self.scf_sampled_at,
            "ingested_at": self.scf_arrived_at,
            "arm": self.scf_exp_arm,
            "exposures": self.scf_arm_impr,
            "failures": self.scf_arm_fail,
        }


@dataclass(frozen=True)
class TrussKitResolvedSignal:
    kit_id: str
    scf_canon_val: float
    scf_obs_unit: str
    scf_zscore: float
    scf_src_kind: str
    scf_schema_ver: str
    scf_fb_reason: str = ""
    scf_decay: float = 1.0

    def serialize_scf_signal(self) -> Dict[str, Any]:
        return {
            "kit_id": self.kit_id,
            "canonical_value": round(self.scf_canon_val, 6),
            "unit": self.scf_obs_unit,
            "z_score": round(self.scf_zscore, 6),
            "source_kind": self.scf_src_kind,
            "schema_ver": self.scf_schema_ver,
            "fallback_reason": self.scf_fb_reason,
            "decay_factor": round(self.scf_decay, 6),
        }


@dataclass(frozen=True)
class TrussKitGuardrailSummary:
    scf_ctrl_n: int = 0
    scf_trt_n: int = 0
    scf_trt_fail: int = 0
    scf_chi2: float = 0.0
    scf_fail_rate: float = 0.0
    scf_breached: bool = False
    scf_breach_msg: str = ""

    def serialize_scf_guardrail(self) -> Dict[str, Any]:
        return {
            "control_exposures": self.scf_ctrl_n,
            "treatment_exposures": self.scf_trt_n,
            "treatment_failures": self.scf_trt_fail,
            "srm_chi2": round(self.scf_chi2, 6),
            "failure_rate": round(self.scf_fail_rate, 6),
            "breached": self.scf_breached,
            "breach_reason": self.scf_breach_msg,
        }


@dataclass(frozen=True)
class TrussKitSignalBundle:
    scf_tel_gen: int
    scf_active_schema: str
    scf_signals: Dict[str, TrussKitResolvedSignal] = field(default_factory=dict)
    scf_guardrail: TrussKitGuardrailSummary = field(default_factory=TrussKitGuardrailSummary)

    def serialize_scf_bundle(self) -> Dict[str, Any]:
        return {
            "telemetry_generation": self.scf_tel_gen,
            "active_schema": self.scf_active_schema,
            "signals": {k: v.serialize_scf_signal() for k, v in sorted(self.scf_signals.items())},
            "guardrail": self.scf_guardrail.serialize_scf_guardrail(),
        }
