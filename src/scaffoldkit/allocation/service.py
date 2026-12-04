"""``allocation.service`` 兼容再导出。"""

from scaffoldkit.allocation_orders.service import (  # noqa: F401
    TrussKitAllocationOrderNotFoundError,
    TrussKitAllocationOrderService,
    TrussKitOrderNotTransferableError,
)

TrussKitAllocationService = TrussKitAllocationOrderService
ScfAllocationService = TrussKitAllocationOrderService
