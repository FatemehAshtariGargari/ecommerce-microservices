import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import config
from .database import SessionLocal, get_db, init_db, ping_db
from .models import User
from .observability import setup_observability
from .schemas import (
    LoginRequest,
    PasswordChange,
    RegisterRequest,
    TokenResponse,
    UserOut,
    UserUpdate,
)
from .security import (
    create_access_token,
    get_current_user,
    hash_password,
    require_admin,
    verify_password,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("user-service")


def seed_admin() -> None:
    if not (config.ADMIN_EMAIL and config.ADMIN_PASSWORD):
        return
    with SessionLocal() as db:
        exists = db.scalar(select(User).where(User.email == config.ADMIN_EMAIL.lower()))
        if exists is None:
            db.add(
                User(
                    email=config.ADMIN_EMAIL.lower(),
                    password_hash=hash_password(config.ADMIN_PASSWORD),
                    full_name="Administrator",
                    role="admin",
                )
            )
            db.commit()
            log.info("bootstrap administrator created")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    seed_admin()
    yield


app = FastAPI(
    title="User Service",
    version="1.0.0",
    description="Registration, JWT authentication and profile management.",
    docs_url="/api/users/docs",
    openapi_url="/api/users/openapi.json",
    lifespan=lifespan,
)
setup_observability(app)


@app.get("/health", tags=["ops"], summary="Liveness probe")
def health():
    return {"status": "ok", "service": config.SERVICE_NAME}


@app.get("/ready", tags=["ops"], summary="Readiness probe (checks the database)")
def ready():
    try:
        ping_db()
    except Exception:
        raise HTTPException(status_code=503, detail="database unavailable")
    return {"status": "ready"}


@app.post("/api/auth/register", response_model=UserOut, status_code=201, tags=["auth"])
def register(body: RegisterRequest, db: Session = Depends(get_db)):
    user = User(
        email=body.email.lower(),
        password_hash=hash_password(body.password),
        full_name=body.full_name,
        phone=body.phone,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered")
    db.refresh(user)
    return user


@app.post("/api/auth/login", response_model=TokenResponse, tags=["auth"])
def login(body: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    # Same error for unknown e-mail and wrong password (no user enumeration).
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid e-mail or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return TokenResponse(access_token=create_access_token(user), expires_in=config.JWT_EXPIRE_MINUTES * 60)


@app.get("/api/users/me", response_model=UserOut, tags=["profile"])
def read_me(user: User = Depends(get_current_user)):
    return user


@app.put("/api/users/me", response_model=UserOut, tags=["profile"])
def update_me(body: UserUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(user, field, value)
    db.commit()
    db.refresh(user)
    return user


@app.put("/api/users/me/password", status_code=204, tags=["profile"])
def change_password(body: PasswordChange, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    db.commit()


@app.delete("/api/users/me", status_code=204, tags=["profile"])
def delete_me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    db.delete(user)
    db.commit()


@app.get("/api/users/{user_id}", response_model=UserOut, tags=["admin"])
def read_user(user_id: str, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user
