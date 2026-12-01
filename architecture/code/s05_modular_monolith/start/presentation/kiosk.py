"""표현 계층: 키오스크 화면에서 온 사전을 받아 주문한다."""

from application.order_service import OrderService
from domain.order import OrderError


def order_from_kiosk(payload: dict, service: OrderService) -> dict:
    """payload 예: {"customer": "kim", "items": {"americano": 2}, "coupon": "WELCOME1000"}"""
    if not isinstance(payload.get("customer"), str) or not isinstance(payload.get("items"), dict):
        return {"error": "customer(이름)와 items(메뉴별 잔 수)가 필요합니다."}
    try:
        result = service.place_order(payload["customer"], dict(payload["items"]), payload.get("coupon"))
    except OrderError as error:
        return {"error": str(error)}
    return {"order_id": result["order_id"], "total": result["total"]}
