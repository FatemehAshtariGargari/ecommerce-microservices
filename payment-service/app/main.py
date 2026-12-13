import logging
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from prometheus_client import Counter
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import config
from .auth import require_internal
from .database import get_db, init_db, ping_db
from .models import ChaosSetting, Payment
from .observability import setup_observability
from .schemas import ChaosConfig, PaymentOut, PaymentRequest
from .simulator import GatewayUnavailable, charge, chaos

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("payment-service")

def _chaos_snapshot(db: Session) -> dict:
    row = db.get(ChaosSetting, 1)
    if row is None:
        return chaos.snapshot()  # defaults from the environment
    return {"mode": row.mode, "failure_rate": row.failure_rate, "latency_ms": row.latency_ms}


PAYMENTS = Counter("payments_total", "Processed payments by outcome", ["status"])


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Payment Service",
    version="1.0.0",
    description="Simulated payment gateway with deterministic failures and run-time fault injection. "
    "Internal service: every endpoint needs the X-Internal-Token header.",
    docs_url="/api/payments/docs",
    openapi_url="/api/payments/openapi.json",
    lifespan=lifespan,
)
setup_observability(app)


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


@app.post(
    "/api/payments",
    response_model=PaymentOut,
    status_code=201,
    tags=["payments"],
    summary="Charge a card (idempotent)",
    dependencies=[Depends(require_internal)],
)
def create_payment(
    body: PaymentRequest,
    response: Response,
    idempotency_key: Optional[str] = Header(default=None, max_length=128),
    db: Session = Depends(get_db),
):
    key = idempotency_key or "%s:default" % body.order_id

    existing = db.scalar(select(Payment).where(Payment.idempotency_key == key))
    if existing is not None:
        response.status_code = 200  # replay: same result, nothing is charged twice
        return existing

    try:
        chaos.apply(_chaos_snapshot(db))
        outcome = charge(body.card_number, body.amount)
    except GatewayUnavailable as exc:
        PAYMENTS.labels("gateway_error").inc()
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "1"})

    payment = Payment(
        idempotency_key=key,
        order_id=body.order_id,
        user_id=body.user_id,
        amount=Decimal(str(body.amount)),
        currency=body.currency.upper(),
        status="SUCCEEDED" if outcome.approved else "FAILED",
        failure_code=outcome.failure_code,
        failure_reason=outcome.failure_reason,
        card_last4=body.card_number[-4:],
        provider_ref=outcome.provider_ref,
    )
    db.add(payment)
    try:
        db.commit()
    except IntegrityError:  # two concurrent requests with the same key: return the winner
        db.rollback()
        winner = db.scalar(select(Payment).where(Payment.idempotency_key == key))
        response.status_code = 200
        return winner
    db.refresh(payment)
    PAYMENTS.labels(payment.status.lower()).inc()
    log.info("payment %s order=%s status=%s", payment.id, payment.order_id, payment.status)
    return payment


@app.get("/api/payments/chaos", response_model=ChaosConfig, tags=["chaos"], dependencies=[Depends(require_internal)])
def get_chaos(db: Session = Depends(get_db)):
    return _chaos_snapshot(db)


@app.put(
    "/api/payments/chaos",
    response_model=ChaosConfig,
    tags=["chaos"],
    summary="Inject faults (none | error | slow | flaky)",
    dependencies=[Depends(require_internal)],
)
def set_chaos(body: ChaosConfig, db: Session = Depends(get_db)):
    row = db.get(ChaosSetting, 1) or ChaosSetting(id=1)
    row.mode, row.failure_rate, row.latency_ms = body.mode, body.failure_rate, body.latency_ms
    db.add(row)
    db.commit()  # stored in the database so that every replica sees the same setting
    log.warning("chaos mode set to %s", body.model_dump())
    return _chaos_snapshot(db)


@app.get(
    "/api/payments/order/{order_id}",
    response_model=List[PaymentOut],
    tags=["payments"],
    dependencies=[Depends(require_internal)],
)
def payments_for_order(order_id: str, db: Session = Depends(get_db)):
    rows = db.scalars(select(Payment).where(Payment.order_id == order_id).order_by(Payment.created_at)).all()
    return [PaymentOut.model_validate(r) for r in rows]


@app.get(
    "/api/payments/{payment_id}",
    response_model=PaymentOut,
    tags=["payments"],
    dependencies=[Depends(require_internal)],
)
def get_payment(payment_id: str, db: Session = Depends(get_db)):
    payment = db.get(Payment, payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment
