"""``allocation_desk.service`` 兼容再导出。"""

from scaffoldkit.allocation_orders.service import (  # noqa: F401
    TrussKitAllocationOrderNotFoundError,
    TrussKitAllocationOrderService,
    TrussKitOrderNotTransferableError,
)

#: 参考命名别名
TrussKitAllocationDeskService = TrussKitAllocationOrderService
ScfAllocationDeskService = TrussKitAllocationOrderService
