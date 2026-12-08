import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.main import app


def test_reservation_ttl_defaults_to_five_minutes_and_must_be_positive():
    settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg2://user:pass@localhost/event_booking",
        JWT_SECRET_KEY="test-signing-key",
    )
    assert settings.RESERVATION_TTL_SECONDS == 300

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            DATABASE_URL="postgresql+psycopg2://user:pass@localhost/event_booking",
            JWT_SECRET_KEY="test-signing-key",
            RESERVATION_TTL_SECONDS=0,
        )


def test_cors_origins_parsing():
    settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg2://user:pass@localhost/event_booking",
        JWT_SECRET_KEY="test-signing-key",
        CORS_ORIGINS="https://app.example.com/, http://localhost:5173",
    )
    assert settings.cors_origins_list == [
        "https://app.example.com",
        "http://localhost:5173",
    ]

    json_settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg2://user:pass@localhost/event_booking",
        JWT_SECRET_KEY="test-signing-key",
        CORS_ORIGINS='["https://prod.example.com"]',
    )
    assert json_settings.cors_origins_list == ["https://prod.example.com"]


def test_cors_preflight_allows_configured_origin_and_idempotency_header(client):
    res = client.options(
        "/api/v1/events",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization,Content-Type,X-Idempotency-Key",
        },
    )
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") == "http://localhost:5173"
    allow_headers = (res.headers.get("access-control-allow-headers") or "").lower()
    assert "x-idempotency-key" in allow_headers


def test_unhandled_exception_does_not_leak_sensitive_details():
    @app.get("/__test_boom")
    def _boom():
        raise RuntimeError("secret-db-password-never-expose")

    try:
        with TestClient(app, raise_server_exceptions=False) as c:
            res = c.get("/__test_boom")
        assert res.status_code == 500
        body = res.json()
        assert body["error"]["code"] == "internal_error"
        assert "secret-db-password" not in res.text
    finally:
        app.router.routes = [r for r in app.router.routes if getattr(r, "path", None) != "/__test_boom"]


def test_database_url_scheme_normalization():
    s1 = Settings(
        _env_file=None,
        DATABASE_URL="postgres://user:pass@host:5432/event_booking",
        JWT_SECRET_KEY="test-signing-key",
    )
    assert s1.DATABASE_URL == "postgresql+psycopg2://user:pass@host:5432/event_booking"

    s2 = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://user:pass@host:5432/event_booking",
        JWT_SECRET_KEY="test-signing-key",
    )
    assert s2.DATABASE_URL == "postgresql+psycopg2://user:pass@host:5432/event_booking"
