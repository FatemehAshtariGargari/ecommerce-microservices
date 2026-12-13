"""Turns an order event into a human readable message."""
from typing import Optional, Tuple


def _lines(order: dict) -> str:
    return "\n".join(
        "  - %s x%d @ %.2f %s" % (i["name"], i["quantity"], i["unit_price"], order["currency"]) for i in order["items"]
    )


def render(event: dict) -> Optional[Tuple[str, str]]:
    """Returns (subject, body) or None when the event type needs no notification."""
    kind = event.get("type")
    order = event["order"]
    ref = order["id"][:8]
    total = "%.2f %s" % (order["total_amount"], order["currency"])

    if kind == "order.placed":
        return (
            "Order %s confirmed" % ref,
            "Thank you for your purchase!\n\nOrder %s was paid successfully.\n%s\nTotal: %s\n"
            % (ref, _lines(order), total),
        )
    if kind == "order.payment_failed":
        return (
            "Payment problem with order %s" % ref,
            "We could not charge your card for order %s (%s).\nReason: %s\nPlease retry with another card."
            % (ref, total, event.get("reason", "unknown")),
        )
    if kind == "order.cancelled":
        return ("Order %s cancelled" % ref, "Your order %s has been cancelled." % ref)
    if kind == "order.shipped":
        return ("Order %s is on its way" % ref, "Good news: order %s has been shipped." % ref)
    if kind == "order.delivered":
        return ("Order %s delivered" % ref, "Order %s has been delivered. Enjoy!" % ref)
    return None


def sms_text(subject: str) -> str:
    return subject[:140]
