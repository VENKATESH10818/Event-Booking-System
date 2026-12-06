from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.user import User, UserRole

# Absolute path of the form-based login endpoint, as served by the app.
# This is what Swagger UI's "Authorize" button posts to.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=True)


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Validate the JWT and load the server-side user record.

    The role used for authorization is ALWAYS read from the database, never
    from the token payload supplied by the client.
    """
    payload = decode_access_token(token)
    if payload is None or "sub" not in payload:
        raise AuthenticationError("Invalid or expired access token.")

    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError):
        raise AuthenticationError("Invalid token subject.")

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("User not found or deactivated.")
    return user


def require_organizer(user: User = Depends(get_current_user)) -> User:
    """Dependency enforcing organizer-only endpoints server-side."""
    if user.role != UserRole.ORGANIZER:
        raise AuthorizationError("Organizer role required.")
    return user


def require_customer(user: User = Depends(get_current_user)) -> User:
    """Dependency restricting booking operations to customer accounts.

    Organizers manage events, not bookings.  Attempting to use booking
    endpoints with an organizer account returns 403.
    """
    if user.role != UserRole.CUSTOMER:
        raise AuthorizationError(
            "Booking operations are restricted to customer accounts."
        )
    return user
