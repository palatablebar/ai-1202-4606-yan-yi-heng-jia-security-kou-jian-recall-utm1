"""兼容别名包：扣件配货单（kit orders）实现位于 ``allocation_orders``。"""

from scaffoldkit.allocation_orders.service import (  # noqa: F401
    TrussKitAllocationOrderNotFoundError,
    TrussKitAllocationOrderService,
    TrussKitOrderNotTransferableError,
)

TrussKitKitOrderService = TrussKitAllocationOrderService
