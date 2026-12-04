"""兼容别名包：配货单台（order desk）实现位于 ``allocation_orders``。"""

from scaffoldkit.allocation_orders.service import (  # noqa: F401
    TrussKitAllocationOrderNotFoundError,
    TrussKitAllocationOrderService,
    TrussKitOrderNotTransferableError,
)

TrussKitOrderDeskService = TrussKitAllocationOrderService
