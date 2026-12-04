"""兼容别名包（单数）：调拨/派工单实现位于 ``allocation_orders``。"""

from scaffoldkit.allocation_orders.service import (  # noqa: F401
    TrussKitAllocationOrderNotFoundError,
    TrussKitAllocationOrderService,
    TrussKitOrderNotTransferableError,
)

TrussKitDispatchOrderService = TrussKitAllocationOrderService
