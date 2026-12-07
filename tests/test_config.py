import pytest
from pydantic import ValidationError

from app.core.config import Settings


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
