"""兼容别名包：拣货/配货单（picking orders）实现位于 ``allocation_orders``。"""

from scaffoldkit.allocation_orders import *  # noqa: F401,F403
from scaffoldkit.allocation_orders.service import (  # noqa: F401
    TrussKitAllocationOrderNotFoundError,
    TrussKitAllocationOrderService,
    TrussKitOrderNotTransferableError,
)

TrussKitPickingOrderService = TrussKitAllocationOrderService
