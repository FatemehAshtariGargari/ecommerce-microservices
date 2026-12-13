from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class OrderItemIn(BaseModel):
    product_id: str = Field(min_length=1, max_length=64)
    quantity: int = Field(gt=0, le=1000)


class OrderCreate(BaseModel):
    items: List[OrderItemIn] = Field(min_length=1, max_length=50)
    shipping_address: Optional[str] = Field(default=None, max_length=500)
    card_number: str = Field(
        pattern=r"^\d{12,19}$",
        description="Forwarded to the payment service and never stored. "
        "Test cards: ...0000 declined, ...1111 insufficient funds, ...9999 gateway error.",
        examples=["4242424242424242"],
    )


class PayRequest(BaseModel):
    card_number: str = Field(pattern=r"^\d{12,19}$", examples=["4242424242424242"])


class OrderUpdate(BaseModel):
    shipping_address: str = Field(min_length=1, max_length=500)


class StatusUpdate(BaseModel):
    status: str = Field(pattern="^(SHIPPED|DELIVERED)$")


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    product_id: str
    name: str
    unit_price: float
    quantity: int


class HistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: str
    note: Optional[str] = None
    created_at: datetime


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    status: str
    total_amount: float
    currency: str
    shipping_address: Optional[str] = None
    payment_id: Optional[str] = None
    failure_reason: Optional[str] = None
    items: List[OrderItemOut]
    created_at: datetime
    updated_at: datetime


class OrderPage(BaseModel):
    items: List[OrderOut]
    total: int
    page: int
    size: int
