"""演艺桁架安全扣件召回后端服务包。"""

from scaffoldkit.db_store import StageRigLedger, resolve_scf_db_path
from scaffoldkit.pipeline import KitDispatchPipeline
from scaffoldkit.seed_loader import load_scf_baseline_seed, load_scf_dirty_bundle
from scaffoldkit.allocation_orders import (
    TrussKitAllocationOrder,
    TrussKitAllocationOrderService,
    TrussKitAllocationOrderNotFoundError,
    TrussKitOrderNotTransferableError,
    TrussKitPenaltyLedger,
)
from scaffoldkit.operator_auth import TrussKitOperatorAuthError

PACKAGE_NAME = "scaffoldkit"
SERVICE_TITLE = "演艺桁架安全扣件召回"
DEFAULT_PORT = 18245
DEFAULT_ENDPOINT = "/api/v1/kits"
METRIC_FIELD = "safe_load_kn"
METRIC_UNIT = "kN"
ALT_METRIC_UNIT = "N"
ZONE_FIELD = "truss_profile"
ARCHETYPE_MODE = "fulfillment"
RESULT_COLLECTION_KEY = "approved_kits"


def describe_scf_package() -> dict[str, object]:
    """返回服务包元信息，便于自检与路由清单核对。"""
    return {
        "package": PACKAGE_NAME,
        "title": SERVICE_TITLE,
        "port": DEFAULT_PORT,
        "endpoint": DEFAULT_ENDPOINT,
        "metric": METRIC_FIELD,
        "unit": METRIC_UNIT,
        "zone_field": ZONE_FIELD,
        "mode": ARCHETYPE_MODE,
    }


__all__ = [
    "ARCHETYPE_MODE",
    "DEFAULT_ENDPOINT",
    "DEFAULT_PORT",
    "METRIC_FIELD",
    "METRIC_UNIT",
    "PACKAGE_NAME",
    "RESULT_COLLECTION_KEY",
    "SERVICE_TITLE",
    "ZONE_FIELD",
    "StageRigLedger",
    "KitDispatchPipeline",
    "TrussKitAllocationOrder",
    "TrussKitAllocationOrderService",
    "TrussKitAllocationOrderNotFoundError",
    "TrussKitOrderNotTransferableError",
    "TrussKitOperatorAuthError",
    "TrussKitPenaltyLedger",
    "describe_scf_package",
    "load_scf_baseline_seed",
    "load_scf_dirty_bundle",
    "resolve_scf_db_path",
]
