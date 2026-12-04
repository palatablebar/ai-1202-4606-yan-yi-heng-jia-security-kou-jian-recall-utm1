"""``dispatch_order.service`` 兼容再导出。"""

from scaffoldkit.allocation_orders.service import TrussKitAllocationOrderService  # noqa: F401

TrussKitDispatchOrderService = TrussKitAllocationOrderService
