from sqlalchemy import String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class IdempotencyRecord(Base, TimestampMixin):
    """Stores the outcome of a request so retries return the original result.

    Uniqueness is enforced at the database level on (idempotency_key, user_id)
    so concurrent duplicate requests cannot both insert a new record.
    request_hash is a SHA-256 of the canonical request payload (hex-encoded);
    it lets us detect same-key-different-payload conflicts.
    """

    __tablename__ = "idempotency_records"
    __table_args__ = (
        # Uniqueness scoped to (key, user, path): the same key may be reused
        # across different operations (different events, different endpoints)
        # because request_path already embeds the event_id.
        UniqueConstraint(
            "idempotency_key", "user_id", "request_path",
            name="uq_idempotency_key_user_path"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(100), nullable=False)
    user_id: Mapped[int] = mapped_column(nullable=False)
    request_path: Mapped[str] = mapped_column(String(200), nullable=False)
    request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    response_status: Mapped[int] = mapped_column(nullable=False)
    response_body: Mapped[str | None] = mapped_column(Text, nullable=True)
