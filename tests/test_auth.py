import uuid
from datetime import datetime, timedelta, timezone

from jose import jwt
import pytest
from sqlalchemy import update

from app.core.config import get_settings
from app.models.user import User

API = "/api/v1"


def _unique_email():
    return f"user-{uuid.uuid4().hex[:10]}@example.com"


def _register(client, email=None, password="SuperSecret1!", name="Test User", role=None):
    payload = {
        "email": email or _unique_email(),
        "password": password,
        "full_name": name,
    }
    if role is not None:
        payload["role"] = role  # must be ignored by the server
    return client.post(f"{API}/auth/register", json=payload)


def _login(client, email, password):
    return client.post(f"{API}/auth/login", json={"email": email, "password": password})


def _register_and_login(client, role="customer", make_organizer=None, email=None):
    """Register a user, optionally promote them the trusted way, and log in.

    Returns (email, Authorization headers).
    """
    email = email or _unique_email()
    assert _register(client, email=email).status_code == 201
    if role == "organizer":
        assert make_organizer is not None, "organizers must be provisioned via the trusted path"
        make_organizer(email)
    res = _login(client, email, "SuperSecret1!")
    assert res.status_code == 200
    return email, {"Authorization": f"Bearer {res.json()['access_token']}"}


class TestRegistration:
    def test_register_success_creates_customer(self, client):
        email = _unique_email()
        res = _register(client, email=email)
        assert res.status_code == 201
        body = res.json()
        assert body["email"] == email
        assert body["role"] == "customer"
        assert body["is_active"] is True

    def test_role_field_is_ignored_cannot_self_assign_organizer(self, client):
        """Role escalation via the registration payload must be impossible."""
        res = _register(client, role="organizer")
        assert res.status_code == 201
        assert res.json()["role"] == "customer"

        res = _register(client, role="ORGANIZER")
        assert res.status_code == 201
        assert res.json()["role"] == "customer"

        res = _register(client, role="admin")
        assert res.status_code == 201
        assert res.json()["role"] == "customer"

    def test_no_password_hash_exposed_in_responses(self, client):
        email = _unique_email()
        _register(client, email=email)
        responses = [
            client.post(f"{API}/auth/login", json={"email": email, "password": "SuperSecret1!"}),
            client.post(f"{API}/auth/token", data={"username": email, "password": "SuperSecret1!"}),
        ]
        for res in responses:
            assert res.status_code == 200
            raw = res.text
            assert "hashed_password" not in raw
            assert "$2b$" not in raw  # bcrypt hash prefix must never leak

    def test_duplicate_email_rejected_with_409(self, client):
        email = _unique_email()
        assert _register(client, email=email).status_code == 201
        res = _register(client, email=email)
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "conflict"

    def test_duplicate_email_blocked_at_database_level(self, client, db_session):
        """The unique constraint itself must reject duplicates, not just the
        pre-check in the service (guards against race conditions)."""
        from sqlalchemy import insert
        from sqlalchemy.exc import IntegrityError

        email = _unique_email()
        assert _register(client, email=email).status_code == 201
        with pytest.raises(IntegrityError):
            db_session.execute(
                insert(User).values(
                    email=email,
                    full_name="Duplicate",
                    hashed_password="x",
                    role="customer",
                    is_active=True,
                )
            )
            db_session.commit()
        db_session.rollback()

    def test_invalid_email_rejected(self, client):
        res = _register(client, email="not-an-email")
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "validation_error"

    def test_short_password_rejected(self, client):
        res = _register(client, password="short")
        assert res.status_code == 422


class TestLogin:
    def test_login_success_returns_jwt(self, client):
        email = _unique_email()
        _register(client, email=email, password="SuperSecret1!")
        res = _login(client, email, "SuperSecret1!")
        assert res.status_code == 200
        body = res.json()
        assert body["token_type"] == "bearer"
        assert body["access_token"].count(".") == 2  # header.payload.signature
        assert body["expires_in"] > 0
        assert body["user"]["email"] == email
        assert "hashed_password" not in body["user"]

    def test_login_wrong_password(self, client):
        email = _unique_email()
        _register(client, email=email)
        res = _login(client, email, "WrongPassword1!")
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "authentication_failed"

    def test_login_unknown_user(self, client):
        res = _login(client, _unique_email(), "SuperSecret1!")
        assert res.status_code == 401

    def test_login_inactive_account_rejected(self, client, db_session):
        email = _unique_email()
        _register(client, email=email)
        db_session.execute(
            update(User).where(User.email == email).values(is_active=False)
        )
        db_session.commit()
        res = _login(client, email, "SuperSecret1!")
        assert res.status_code == 401
        assert "deactivated" in res.json()["error"]["message"]

    def test_oauth2_form_login_for_swagger(self, client):
        email = _unique_email()
        _register(client, email=email, password="SuperSecret1!")
        res = client.post(
            f"{API}/auth/token",
            data={"username": email, "password": "SuperSecret1!"},
        )
        assert res.status_code == 200
        assert res.json()["access_token"]


class TestJwtAuth:
    def _token_for(self, client, role="customer", make_organizer=None):
        _, headers = _register_and_login(
            client, role=role, make_organizer=make_organizer
        )
        return headers["Authorization"].split(" ", 1)[1]

    def test_me_with_valid_token(self, client):
        email, headers = _register_and_login(client)
        res = client.get(f"{API}/auth/me", headers=headers)
        assert res.status_code == 200
        assert res.json()["email"] == email

    def test_me_without_token_rejected(self, client):
        res = client.get(f"{API}/auth/me")
        assert res.status_code == 401

    def test_me_with_garbage_token_rejected(self, client):
        res = client.get(
            f"{API}/auth/me", headers={"Authorization": "Bearer not-a-real-token"}
        )
        assert res.status_code == 401

    def test_expired_token_rejected(self, client):
        token = self._token_for(client)
        # Craft an expired token with the same signing key.
        expired = jwt.encode(
            {
                "sub": "1",
                "role": "customer",
                "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
                "iat": datetime.now(timezone.utc) - timedelta(minutes=2),
            },
            get_settings().JWT_SECRET_KEY,
            algorithm=get_settings().JWT_ALGORITHM,
        )
        assert expired != token
        res = client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {expired}"})
        assert res.status_code == 401

    def test_token_with_tampered_role_claim_not_trusted(self, client):
        """A token whose role claim says organizer must NOT grant organizer
        permissions: authorization reads the role from the database."""
        email = _unique_email()
        assert _register(client, email=email).status_code == 201  # customer

        forged = jwt.encode(
            {
                "sub": str(_user_id(client, email)),  # sub must be a string (RFC 7519)
                "role": "organizer",
                "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
                "iat": datetime.now(timezone.utc),
            },
            get_settings().JWT_SECRET_KEY,
            algorithm=get_settings().JWT_ALGORITHM,
        )
        res = client.post(
            f"{API}/events",
            json={"title": "Escalation Attempt", "capacity": 10},
            headers={"Authorization": f"Bearer {forged}"},
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "forbidden"
        assert res.json()["error"]["code"] == "forbidden"

    def test_me_with_inactive_account_rejected(self, client, db_session):
        email, headers = _register_and_login(client)
        db_session.execute(
            update(User).where(User.email == email).values(is_active=False)
        )
        db_session.commit()
        res = client.get(f"{API}/auth/me", headers=headers)
        assert res.status_code == 401

    def test_organizer_promotion_takes_effect_on_existing_token(
        self, client, make_organizer
    ):
        """Authorization follows the CURRENT database role: a token issued
        while the user was a customer still works after trusted promotion."""
        email, headers = _register_and_login(client, role="customer")
        res = client.post(
            f"{API}/events",
            json={"title": "Before promotion", "capacity": 5},
            headers=headers,
        )
        assert res.status_code == 403

        make_organizer(email)
        res = client.post(
            f"{API}/events",
            json={"title": "After promotion", "capacity": 5},
            headers=headers,
        )
        assert res.status_code == 201


def _user_id(client, email: str) -> int:
    """Look up a user id by email through a fresh registration login flow."""
    res = _login(client, email, "SuperSecret1!")
    assert res.status_code == 200, "helper: user must be able to log in"
    token = res.json()["access_token"]
    me = client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    return me.json()["id"]
