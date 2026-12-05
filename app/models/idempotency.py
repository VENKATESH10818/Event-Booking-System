from datetime import datetime

from sqlalchemy import DateTime, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class IdempotencyRecord(Base, TimestampMixin):
    """Stores the outcome of a request made with an Idempotency-Key header so
    retries (e.g. payment confirmations) cannot double-book seats."""

    __tablename__ = "idempotency_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(100), nullable=False)
    user_id: Mapped[int] = mapped_column(nullable=False)
    request_path: Mapped[str] = mapped_column(String(200), nullable=False)
    response_status: Mapped[int] = mapped_column(nullable=False)
    response_body: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime]  # TimestampMixin


Index("ix_idempotency_key_user", IdempotencyRecord.idempotency_key, IdempotencyRecord.user_id)
