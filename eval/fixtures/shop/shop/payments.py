import json

from shop.models import Order


def record_charge(order: Order, provider_response: dict) -> None:
    order.provider_payload = json.dumps(provider_response)
    order.status = "paid"


def reconcile(order: Order) -> str:
    payload = json.loads(order.provider_payload)
    return payload["charge"]["id"]
