from fastapi import APIRouter, Depends, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, TokenResponse, UserCreate, UserOut
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user",
)
def register(data: UserCreate, db: Session = Depends(get_db)) -> User:
    """Create a customer or organizer account. Emails must be unique."""
    return auth_service.register_user(db, data)


@router.post("/login", response_model=TokenResponse, summary="Login")
def login(data: LoginRequest, db: Session = Depends(get_db)) -> dict:
    """Authenticate with email + password and receive a JWT access token.

    Accepts either JSON body or OAuth2 form-encoded credentials.
    """
    user = auth_service.authenticate_user(db, data)
    token = auth_service.issue_token(user)
    return {**token, "user": user}


@router.get("/me", response_model=UserOut, summary="Current user")
def me(current_user: User = Depends(get_current_user)) -> User:
    return current_user


@router.post("/token", response_model=TokenResponse, summary="Login (OAuth2 form)")
def login_form(
    form: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
) -> dict:
    """OAuth2 password-flow login for Swagger UI's Authorize button."""
    user = auth_service.authenticate_user(
        db, LoginRequest(email=form.username, password=form.password)
    )
    token = auth_service.issue_token(user)
    return {**token, "user": user}
