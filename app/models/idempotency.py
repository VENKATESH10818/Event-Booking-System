from sqlalchemy import String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class IdempotencyRecord(Base, TimestampMixin):
    """Stores the outcome of a request so retries return the original result.

    Uniqueness is enforced at the database level on (idempotency_key, user_id)
    across all request paths, so a key cannot be reused for a different event.
    request_hash is a SHA-256 of the canonical request payload (hex-encoded);
    it lets us detect same-key-different-payload conflicts.
    """

    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint(
            "idempotency_key", "user_id", name="uq_idempotency_key_user"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(100), nullable=False)
    user_id: Mapped[int] = mapped_column(nullable=False)
    request_path: Mapped[str] = mapped_column(String(200), nullable=False)
    request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    response_status: Mapped[int] = mapped_column(nullable=False)
    response_body: Mapped[str | None] = mapped_column(Text, nullable=True)
