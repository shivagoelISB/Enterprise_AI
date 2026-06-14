"""JWT authentication middleware and dependencies."""

import os
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from src.data.relational.database import get_db
from src.data.relational.models import User, UserGroupMembership, Group

SECRET_KEY = os.getenv("JWT_SECRET_KEY", "dev-secret-change-in-production")
ALGORITHM  = "HS256"
TOKEN_EXPIRE_HOURS = int(os.getenv("JWT_EXPIRE_HOURS", "8"))

# Group name → prompt role mapping
_GROUP_ROLE_MAP = {
    "finance":     "analyst",
    "legal":       "compliance",
    "engineering": "it_admin",
    "it":          "it_admin",
    "hr":          "general",
}

# Prompt role → max sensitivity levels visible
_ROLE_SENSITIVITY = {
    "executive":  {"public", "internal", "confidential", "restricted"},
    "compliance": {"public", "internal", "confidential"},
    "analyst":    {"public", "internal", "confidential"},
    "it_admin":   {"public", "internal", "confidential"},
    "general":    {"public", "internal"},
}

bearer_scheme = HTTPBearer(auto_error=False)


def _resolve_role(user: "User", db: Session) -> str:
    """Derive prompt role from user's group memberships. Superusers → executive."""
    if user.is_superuser:
        return "executive"
    memberships = (
        db.query(Group.group_name)
        .join(UserGroupMembership, UserGroupMembership.group_id == Group.group_id)
        .filter(UserGroupMembership.user_id == user.user_id)
        .all()
    )
    for (group_name,) in memberships:
        role = _GROUP_ROLE_MAP.get(group_name.lower())
        if role:
            return role
    return "general"


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode(), hashed.encode())


def create_access_token(user_id: str, username: str, role: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=TOKEN_EXPIRE_HOURS)
    return jwt.encode(
        {"sub": user_id, "username": username, "role": role, "exp": expire},
        SECRET_KEY,
        algorithm=ALGORITHM,
    )


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> Optional[dict]:
    """FastAPI dependency — returns decoded user dict or None if no token."""
    if not credentials:
        return None
    payload = decode_token(credentials.credentials)
    return payload


def require_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> dict:
    """FastAPI dependency — requires a valid token, raises 401 otherwise."""
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return decode_token(credentials.credentials)


def allowed_sensitivity_levels(role: Optional[str]) -> set:
    """Return the set of sensitivity levels visible to the given role."""
    return _ROLE_SENSITIVITY.get(role or "general", {"public", "internal"})
