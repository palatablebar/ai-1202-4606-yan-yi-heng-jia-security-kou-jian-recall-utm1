"""``order_desk.service`` 兼容再导出。"""

from scaffoldkit.allocation_orders.service import TrussKitAllocationOrderService  # noqa: F401

TrussKitOrderDeskService = TrussKitAllocationOrderService
