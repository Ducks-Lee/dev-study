"""주문 모듈의 공개 창구. 밖에 보여 줄 이름만 다시 내보낸다.

OrderService는 결과를 사전으로만 돌려주고 주문 객체(Order)를 밖으로 내보내지 않으므로, 그대로 공개한다.
"""

from orders.domain import OrderError
from orders.service import OrderService as OrdersApi

__all__ = ["OrdersApi", "OrderError"]
