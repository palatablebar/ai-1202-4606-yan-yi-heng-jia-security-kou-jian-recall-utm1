"""``picking_orders.service`` 兼容再导出。"""

from scaffoldkit.allocation_orders.service import (  # noqa: F401
    TrussKitAllocationOrderNotFoundError,
    TrussKitAllocationOrderService,
    TrussKitOrderNotTransferableError,
)

TrussKitPickingOrderService = TrussKitAllocationOrderService
ScfPickingOrderService = TrussKitAllocationOrderService
