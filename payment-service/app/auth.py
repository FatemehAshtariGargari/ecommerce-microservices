import hmac
from typing import Optional

import jwt
from fastapi import Header, HTTPException, status

from . import config


def require_internal(
    x_internal_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
) -> None:
    """Payment endpoints are not public: callers must present the internal token (or an admin JWT)."""
    if x_internal_token and hmac.compare_digest(x_internal_token, config.INTERNAL_TOKEN):
        return
    if authorization and authorization.lower().startswith("bearer "):
        try:
            claims = jwt.decode(authorization[7:], config.JWT_SECRET, algorithms=[config.JWT_ALGORITHM])
            if claims.get("role") == "admin":
                return
        except jwt.PyJWTError:
            pass
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Internal endpoint")
