"""兼容别名包：配货（allocation）实现位于 ``allocation_orders``。"""

from scaffoldkit.allocation_orders import *  # noqa: F401,F403
from scaffoldkit.allocation_orders.service import (  # noqa: F401
    TrussKitAllocationOrderNotFoundError,
    TrussKitAllocationOrderService,
    TrussKitOrderNotTransferableError,
)

TrussKitAllocationService = TrussKitAllocationOrderService
ScfAllocationService = TrussKitAllocationOrderService
