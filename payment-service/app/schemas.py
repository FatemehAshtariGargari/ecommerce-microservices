from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class PaymentRequest(BaseModel):
    order_id: str = Field(min_length=1, max_length=64)
    user_id: str = Field(min_length=1, max_length=64)
    amount: float = Field(gt=0, le=100_000_000, examples=[129.99])
    currency: str = Field(default="USD", min_length=3, max_length=3)
    card_number: str = Field(
        pattern=r"^\d{12,19}$",
        description="Test cards: ...0000 declined, ...1111 insufficient funds, ...2222 expired, "
        "...9999 gateway error (HTTP 503), ...8888 gateway timeout (slow).",
        examples=["4242424242424242"],
    )


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    order_id: str
    user_id: str
    amount: float
    currency: str
    status: str
    failure_code: Optional[str] = None
    failure_reason: Optional[str] = None
    card_last4: str
    provider_ref: Optional[str] = None
    created_at: datetime


class ChaosConfig(BaseModel):
    mode: str = Field(default="none", pattern="^(none|error|slow|flaky)$")
    failure_rate: float = Field(default=0.3, ge=0, le=1)
    latency_ms: int = Field(default=3000, ge=0, le=60_000)
