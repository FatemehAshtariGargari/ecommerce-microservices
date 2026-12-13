import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

from bson import ObjectId
from fastapi import Depends, FastAPI, HTTPException, Query
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from . import config
from .auth import require_admin, require_internal
from .database import init_db, ping_db, products
from .observability import setup_observability
from .schemas import ProductCreate, ProductOut, ProductPage, ProductUpdate, StockChange

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Product Service",
    version="1.0.0",
    description="Product catalog (MongoDB): CRUD, search and stock reservation.",
    docs_url="/api/products/docs",
    openapi_url="/api/products/openapi.json",
    lifespan=lifespan,
)
setup_observability(app)


def _out(doc: dict) -> ProductOut:
    return ProductOut(
        id=str(doc["_id"]),
        sku=doc["sku"],
        name=doc["name"],
        description=doc.get("description", ""),
        price=doc["price"],
        category=doc.get("category", "general"),
        stock=doc.get("stock", 0),
        created_at=doc["created_at"],
        updated_at=doc["updated_at"],
    )


def _oid(product_id: str) -> ObjectId:
    if not ObjectId.is_valid(product_id):
        raise HTTPException(status_code=404, detail="Product not found")
    return ObjectId(product_id)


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


@app.get("/api/products", response_model=ProductPage, tags=["products"], summary="Search and list products")
def list_products(
    q: Optional[str] = Query(default=None, max_length=100, description="Case-insensitive match on name/description/sku"),
    category: Optional[str] = None,
    min_price: Optional[float] = Query(default=None, ge=0),
    max_price: Optional[float] = Query(default=None, ge=0),
    in_stock: Optional[bool] = None,
    sort: str = Query(default="name", pattern="^(name|price|-price|-created_at)$"),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
):
    flt: dict = {}
    if q:
        rx = {"$regex": re.escape(q), "$options": "i"}  # escaped: no regex injection
        flt["$or"] = [{"name": rx}, {"description": rx}, {"sku": rx}]
    if category:
        flt["category"] = category
    price_cond = {}
    if min_price is not None:
        price_cond["$gte"] = min_price
    if max_price is not None:
        price_cond["$lte"] = max_price
    if price_cond:
        flt["price"] = price_cond
    if in_stock is True:
        flt["stock"] = {"$gt": 0}
    elif in_stock is False:
        flt["stock"] = 0

    field, direction = (sort[1:], -1) if sort.startswith("-") else (sort, 1)
    col = products()
    total = col.count_documents(flt)
    cursor = col.find(flt).sort(field, direction).skip((page - 1) * size).limit(size)
    return ProductPage(items=[_out(d) for d in cursor], total=total, page=page, size=size)


@app.get("/api/products/{product_id}", response_model=ProductOut, tags=["products"])
def get_product(product_id: str):
    doc = products().find_one({"_id": _oid(product_id)})
    if doc is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return _out(doc)


@app.post("/api/products", response_model=ProductOut, status_code=201, tags=["products"])
def create_product(body: ProductCreate, _: dict = Depends(require_admin)):
    now = datetime.now(timezone.utc)
    doc = {**body.model_dump(), "created_at": now, "updated_at": now}
    try:
        res = products().insert_one(doc)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="SKU already exists")
    doc["_id"] = res.inserted_id
    return _out(doc)


@app.put("/api/products/{product_id}", response_model=ProductOut, tags=["products"])
def update_product(product_id: str, body: ProductUpdate, _: dict = Depends(require_admin)):
    changes = body.model_dump(exclude_unset=True)
    changes["updated_at"] = datetime.now(timezone.utc)
    doc = products().find_one_and_update(
        {"_id": _oid(product_id)}, {"$set": changes}, return_document=ReturnDocument.AFTER
    )
    if doc is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return _out(doc)


@app.delete("/api/products/{product_id}", status_code=204, tags=["products"])
def delete_product(product_id: str, _: dict = Depends(require_admin)):
    if products().delete_one({"_id": _oid(product_id)}).deleted_count == 0:
        raise HTTPException(status_code=404, detail="Product not found")


@app.post(
    "/api/products/{product_id}/reserve",
    response_model=ProductOut,
    tags=["internal"],
    summary="Atomically decrement stock (service-to-service)",
)
def reserve_stock(product_id: str, body: StockChange, _: None = Depends(require_internal)):
    # The filter + $inc run as one atomic MongoDB operation, so concurrent orders can never oversell.
    doc = products().find_one_and_update(
        {"_id": _oid(product_id), "stock": {"$gte": body.quantity}},
        {"$inc": {"stock": -body.quantity}, "$set": {"updated_at": datetime.now(timezone.utc)}},
        return_document=ReturnDocument.AFTER,
    )
    if doc is None:
        if products().find_one({"_id": _oid(product_id)}) is None:
            raise HTTPException(status_code=404, detail="Product not found")
        raise HTTPException(status_code=409, detail="Insufficient stock")
    return _out(doc)


@app.post(
    "/api/products/{product_id}/release",
    response_model=ProductOut,
    tags=["internal"],
    summary="Give reserved stock back (compensating action)",
)
def release_stock(product_id: str, body: StockChange, _: None = Depends(require_internal)):
    doc = products().find_one_and_update(
        {"_id": _oid(product_id)},
        {"$inc": {"stock": body.quantity}, "$set": {"updated_at": datetime.now(timezone.utc)}},
        return_document=ReturnDocument.AFTER,
    )
    if doc is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return _out(doc)
