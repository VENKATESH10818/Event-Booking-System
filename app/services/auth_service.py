import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import create_access_token, hash_password, verify_password
from app.core.config import get_settings
from app.models.user import User, UserRole
from app.schemas.auth import LoginRequest, UserCreate

logger = logging.getLogger(__name__)


def register_user(db: Session, data: UserCreate) -> User:
    existing = db.scalar(select(User).where(User.email == data.email.lower()))
    if existing:
        raise ConflictError("An account with this email already exists.")

    # Role is never taken from the request payload. Public registration
    # always creates a customer; organizers are provisioned out-of-band.
    # Authorization decisions always read the role from the DB record.
    user = User(
        email=data.email.lower(),
        full_name=data.full_name,
        hashed_password=hash_password(data.password),
        role=UserRole.CUSTOMER,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError("An account with this email already exists.")
    db.refresh(user)
    logger.info("Registered user id=%s role=%s", user.id, user.role.value)
    return user


def authenticate_user(db: Session, data: LoginRequest) -> User:
    user = db.scalar(select(User).where(User.email == data.email.lower()))
    if not user or not verify_password(data.password, user.hashed_password):
        logger.warning("Failed login attempt")
        raise AuthenticationError("Incorrect email or password.")
    if not user.is_active:
        logger.warning("Blocked login for deactivated user id=%s", user.id)
        raise AuthenticationError("This account is deactivated.")
    return user


def issue_token(user: User) -> dict:
    settings = get_settings()
    token = create_access_token(subject=str(user.id), role=user.role.value)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    }
