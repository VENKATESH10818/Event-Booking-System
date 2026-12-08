"""Trusted organizer provisioning CLI.

Public registration can only create customer accounts. To make an account
an organizer, run this script locally with database access:

    python scripts/provision_organizer.py <email>

The account must already exist (created via normal registration).
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select, update  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.user import User, UserRole  # noqa: E402


def promote(email: str) -> None:
    email = email.lower().strip()
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if not user:
            sys.exit(f"No account found for {email!r}. Register first.")
        if user.role == UserRole.ORGANIZER:
            print(f"{email} is already an organizer.")
            return
        db.execute(update(User).where(User.id == user.id).values(role=UserRole.ORGANIZER))
        db.commit()
        print(f"{email} promoted to organizer.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python scripts/provision_organizer.py <email>")
    promote(sys.argv[1])
