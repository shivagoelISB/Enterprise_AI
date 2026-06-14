"""Authentication routes — login and current user."""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from src.api.middleware.auth import (
    _resolve_role,
    allowed_sensitivity_levels,
    create_access_token,
    get_current_user,
    require_user,
    verify_password,
)
from src.data.relational.database import get_db
from src.data.relational.models import User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["Auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    role: str
    department: Optional[str]
    is_superuser: bool


class MeResponse(BaseModel):
    user_id: str
    username: str
    email: str
    department: Optional[str]
    role: str
    is_superuser: bool
    sensitivity_access: list[str]


@router.post("/login", response_model=LoginResponse)
def login(request: LoginRequest, db: Session = Depends(get_db)) -> LoginResponse:
    """Authenticate with username + password and return a JWT."""
    user = db.query(User).filter(
        User.username == request.username.strip().lower(),
        User.is_active == True,
    ).first()

    if not user or not user.password_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    if not verify_password(request.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    role = _resolve_role(user, db)
    token = create_access_token(
        user_id=str(user.user_id),
        username=user.username,
        role=role,
    )

    logger.info("Login: user=%s role=%s", user.username, role)
    return LoginResponse(
        access_token=token,
        username=user.username,
        role=role,
        department=user.department,
        is_superuser=user.is_superuser,
    )


@router.get("/me", response_model=MeResponse)
def me(
    current_user: dict = Depends(require_user),
    db: Session = Depends(get_db),
) -> MeResponse:
    """Return the authenticated user's profile and role."""
    user = db.query(User).filter_by(
        user_id=current_user["sub"], is_active=True
    ).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    role = current_user.get("role", "general")
    levels = sorted(allowed_sensitivity_levels(role))
    return MeResponse(
        user_id=str(user.user_id),
        username=user.username,
        email=user.email,
        department=user.department,
        role=role,
        is_superuser=user.is_superuser,
        sensitivity_access=levels,
    )
