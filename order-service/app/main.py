import logging
import threading
from contextlib import asynccontextmanager
from decimal import Decimal
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from prometheus_client import Counter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import config, events
from .auth import Principal, get_principal, require_admin
from .clients import (
    DownstreamRejected,
    InsufficientStock,
    PaymentClient,
    ProductClient,
    ProductNotFound,
    build_payment_client,
    build_product_client,
)
from .database import get_db, init_db, ping_db
from .models import (
    CANCELLED,
    DELIVERED,
    PAID,
    PAYMENT_FAILED,
    PAYMENT_PENDING,
    PENDING,
    SHIPPED,
    Order,
    OrderEvent,
    OrderItem,
)
from .observability import setup_observability
from .resilience import CircuitOpenError, TransientError
from .schemas import (
    HistoryOut,
    OrderCreate,
    OrderOut,
    OrderPage,
    OrderUpdate,
    PayRequest,
    StatusUpdate,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("order-service")

ORDERS = Counter("orders_total", "Order state transitions", ["status"])

_stop = threading.Event()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    _stop.clear()
    start = events.start_relay(_stop)
    yield
    _stop.set()
    events.wakeup.set()
    if start:
        start.join(timeout=3)


app = FastAPI(
    title="Order Service",
    version="1.0.0",
    description="Order lifecycle. Calls the Product service (stock) and Payment service (charge) with retries and "
    "circuit breakers, and publishes domain events to RabbitMQ through a transactional outbox.",
    docs_url="/api/orders/docs",
    openapi_url="/api/orders/openapi.json",
    lifespan=lifespan,
)
setup_observability(app)

UNAVAILABLE = (TransientError, CircuitOpenError)


@lru_cache(maxsize=1)
def get_product_client() -> ProductClient:
    return build_product_client()


@lru_cache(maxsize=1)
def get_payment_client() -> PaymentClient:
    return build_payment_client()


# ------------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------------
def _set_status(order: Order, status: str, note: str) -> None:
    order.status = status
    order.history.append(OrderEvent(status=status, note=note))
    ORDERS.labels(status).inc()


def _load(db: Session, order_id: str, p: Principal) -> Order:
    order = db.get(Order, order_id)
    # 404 (not 403) for other people's orders so that ids cannot be probed.
    if order is None or (order.user_id != p.user_id and not p.is_admin):
        raise HTTPException(status_code=404, detail="Order not found")
    return order


def _release(products: ProductClient, lines: List[Tuple[str, int]]) -> None:
    """Compensation: give stock back. Best effort - a failure is logged for reconciliation."""
    for product_id, qty in lines:
        try:
            products.release(product_id, qty)
        except Exception as exc:
            log.error("could not release stock product=%s qty=%s: %s", product_id, qty, exc)


def _attempt_payment(db: Session, order: Order, card_number: str, payments: PaymentClient) -> None:
    key = "%s:%d" % (order.id, order.payment_attempt)
    try:
        result = payments.charge(
            order.id, order.user_id, float(order.total_amount), order.currency, card_number, key
        )
    except UNAVAILABLE as exc:
        log.warning("payment service unavailable for order %s: %s", order.id, exc)
        order.failure_reason = None
        _set_status(order, PAYMENT_PENDING, "Payment service unavailable - retry the payment later")
        db.commit()
        return
    except DownstreamRejected as exc:
        order.failure_reason = "Payment request rejected"
        order.payment_attempt += 1
        _set_status(order, PAYMENT_FAILED, str(exc))
        events.add_event(db, "order.payment_failed", order, {"reason": order.failure_reason})
        db.commit()
        events.wakeup.set()
        return

    if result["status"] == "SUCCEEDED":
        order.payment_id = result["id"]
        order.failure_reason = None
        _set_status(order, PAID, "Payment succeeded")
        events.add_event(db, "order.placed", order)
    else:
        order.payment_id = None
        order.failure_reason = result.get("failure_reason") or "Payment declined"
        order.payment_attempt += 1  # the next try is a new charge, not a replay
        _set_status(order, PAYMENT_FAILED, order.failure_reason)
        events.add_event(db, "order.payment_failed", order, {"reason": order.failure_reason})
    db.commit()
    events.wakeup.set()


# ------------------------------------------------------------------------------------------------------
# ops
# ------------------------------------------------------------------------------------------------------
@app.get("/health", tags=["ops"])
def health():
    return {"status": "ok", "service": config.SERVICE_NAME}


@app.get("/ready", tags=["ops"])
def ready():
    try:
        ping_db()
    except Exception:
        raise HTTPException(status_code=503, detail="database unavailable")
    return {"status": "ready"}


# ------------------------------------------------------------------------------------------------------
# orders
# ------------------------------------------------------------------------------------------------------
@app.post(
    "/api/orders",
    response_model=OrderOut,
    status_code=201,
    tags=["orders"],
    summary="Place an order (reserves stock, then charges the card)",
    responses={
        202: {"description": "Order stored, but the payment service is down: retry with POST /{id}/pay"},
        404: {"description": "Unknown product"},
        409: {"description": "Insufficient stock"},
        503: {"description": "Product service unavailable"},
    },
)
def create_order(
    body: OrderCreate,
    response: Response,
    p: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
    products: ProductClient = Depends(get_product_client),
    payments: PaymentClient = Depends(get_payment_client),
):
    wanted: Dict[str, int] = {}
    for line in body.items:
        wanted[line.product_id] = wanted.get(line.product_id, 0) + line.quantity

    reserved: List[Tuple[str, int, dict]] = []
    try:
        for product_id, qty in wanted.items():
            reserved.append((product_id, qty, products.reserve(product_id, qty)))
    except ProductNotFound as exc:
        _release(products, [(r[0], r[1]) for r in reserved])
        raise HTTPException(status_code=404, detail="Product %s not found" % exc)
    except InsufficientStock as exc:
        _release(products, [(r[0], r[1]) for r in reserved])
        raise HTTPException(status_code=409, detail="Insufficient stock for product %s" % exc)
    except UNAVAILABLE as exc:
        _release(products, [(r[0], r[1]) for r in reserved])
        log.error("product service unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Product service unavailable, please try again", headers={"Retry-After": "5"})
    except DownstreamRejected as exc:
        _release(products, [(r[0], r[1]) for r in reserved])
        raise HTTPException(status_code=502, detail=str(exc))

    # The price always comes from the product service, never from the client.
    total = sum((Decimal(str(doc["price"])) * qty for _, qty, doc in reserved), Decimal("0"))
    order = Order(
        user_id=p.user_id,
        user_email=p.email,
        user_phone=p.phone or None,
        status=PENDING,
        total_amount=total,
        currency="USD",
        shipping_address=body.shipping_address,
        items=[
            OrderItem(product_id=pid, name=doc["name"], unit_price=Decimal(str(doc["price"])), quantity=qty)
            for pid, qty, doc in reserved
        ],
    )
    order.history.append(OrderEvent(status=PENDING, note="Order created, stock reserved"))
    db.add(order)
    db.commit()
    ORDERS.labels(PENDING).inc()

    _attempt_payment(db, order, body.card_number, payments)
    if order.status == PAYMENT_PENDING:
        response.status_code = 202
    return order


@app.get("/api/orders", response_model=OrderPage, tags=["orders"])
def list_orders(
    status: Optional[str] = None,
    all: bool = Query(default=False, description="Administrators only: list every user's orders"),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    p: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    q = select(Order)
    if not (all and p.is_admin):
        q = q.where(Order.user_id == p.user_id)
    if status:
        q = q.where(Order.status == status.upper())
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(Order.created_at.desc()).offset((page - 1) * size).limit(size)).all()
    return OrderPage(items=[OrderOut.model_validate(r) for r in rows], total=total, page=page, size=size)


@app.get("/api/orders/{order_id}", response_model=OrderOut, tags=["orders"])
def get_order(order_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return _load(db, order_id, p)


@app.get("/api/orders/{order_id}/history", response_model=List[HistoryOut], tags=["orders"], summary="Order tracking")
def order_history(order_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return _load(db, order_id, p).history


@app.put("/api/orders/{order_id}", response_model=OrderOut, tags=["orders"], summary="Update the shipping address")
def update_order(
    order_id: str, body: OrderUpdate, p: Principal = Depends(get_principal), db: Session = Depends(get_db)
):
    order = _load(db, order_id, p)
    if order.status in (CANCELLED, SHIPPED, DELIVERED):
        raise HTTPException(status_code=409, detail="Order can no longer be modified (%s)" % order.status)
    order.shipping_address = body.shipping_address
    db.commit()
    return order


@app.post("/api/orders/{order_id}/pay", response_model=OrderOut, tags=["orders"], summary="(Re)try the payment")
def pay_order(
    order_id: str,
    body: PayRequest,
    response: Response,
    p: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
    payments: PaymentClient = Depends(get_payment_client),
):
    order = _load(db, order_id, p)
    if order.status not in (PAYMENT_PENDING, PAYMENT_FAILED):
        raise HTTPException(status_code=409, detail="Order is not awaiting payment (%s)" % order.status)
    _attempt_payment(db, order, body.card_number, payments)
    if order.status == PAYMENT_PENDING:
        response.status_code = 202
    return order


@app.post("/api/orders/{order_id}/cancel", response_model=OrderOut, tags=["orders"])
def cancel_order(
    order_id: str,
    p: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
    products: ProductClient = Depends(get_product_client),
):
    order = _load(db, order_id, p)
    # PAYMENT_PENDING is excluded on purpose: the charge might have gone through, so the customer must
    # retry the (idempotent) payment first to learn the real outcome.
    if order.status not in (PENDING, PAYMENT_FAILED):
        raise HTTPException(status_code=409, detail="Order cannot be cancelled in status %s" % order.status)
    _release(products, [(i.product_id, i.quantity) for i in order.items])
    _set_status(order, CANCELLED, "Cancelled by %s" % ("administrator" if p.is_admin else "customer"))
    events.add_event(db, "order.cancelled", order)
    db.commit()
    events.wakeup.set()
    return order


@app.put("/api/orders/{order_id}/status", response_model=OrderOut, tags=["admin"], summary="Mark as shipped/delivered")
def update_status(
    order_id: str, body: StatusUpdate, p: Principal = Depends(require_admin), db: Session = Depends(get_db)
):
    order = _load(db, order_id, p)
    allowed = {SHIPPED: (PAID,), DELIVERED: (SHIPPED,)}[body.status]
    if order.status not in allowed:
        raise HTTPException(status_code=409, detail="Cannot move %s -> %s" % (order.status, body.status))
    _set_status(order, body.status, "Updated by administrator")
    events.add_event(db, "order.%s" % body.status.lower(), order)
    db.commit()
    events.wakeup.set()
    return order
