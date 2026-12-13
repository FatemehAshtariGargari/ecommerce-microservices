from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class ProductCreate(BaseModel):
    sku: str = Field(min_length=1, max_length=64, examples=["KB-001"])
    name: str = Field(min_length=1, max_length=200, examples=["Mechanical keyboard"])
    description: str = Field(default="", max_length=2000)
    price: float = Field(gt=0, le=1_000_000, examples=[89.9])
    category: str = Field(default="general", max_length=64)
    stock: int = Field(default=0, ge=0, le=1_000_000)


class ProductUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    price: Optional[float] = Field(default=None, gt=0, le=1_000_000)
    category: Optional[str] = Field(default=None, max_length=64)
    stock: Optional[int] = Field(default=None, ge=0, le=1_000_000)


class ProductOut(BaseModel):
    id: str
    sku: str
    name: str
    description: str
    price: float
    category: str
    stock: int
    created_at: datetime
    updated_at: datetime


class ProductPage(BaseModel):
    items: List[ProductOut]
    total: int
    page: int
    size: int


class StockChange(BaseModel):
    quantity: int = Field(gt=0, le=10_000)
