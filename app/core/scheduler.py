"""APScheduler-backed hold expiration worker.

The worker runs inside the same process but uses an independent database
session so it does not interfere with request-handling sessions.

It runs every 60 seconds (configurable) and marks expired PENDING holds as
EXPIRED using the database clock, which is the authoritative time source.

If the application restarts, the worker recovers automatically on the next
tick — no state is kept in memory.

Relationship to confirmation:
  Both expire_holds and confirm_hold lock the event row before writing, so
  they cannot simultaneously operate on the same hold.  If expire_holds
  fires while confirm_hold is executing, it blocks until the confirmation
  commits (and then finds the hold already CONFIRMED, skipping it).
"""
import logging

from apscheduler.schedulers.background import BackgroundScheduler

from app.db.session import SessionLocal
from app.services.booking_service import expire_holds

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None


def _run_expiration() -> None:
    """Single execution of the expiration job."""
    db = SessionLocal()
    try:
        count = expire_holds(db)
        if count:
            logger.info("Expiration worker: marked %d hold(s) as EXPIRED.", count)
    except Exception:
        logger.exception("Expiration worker: unhandled error.")
        db.rollback()
    finally:
        db.close()


def start_scheduler() -> None:
    """Start the background expiration scheduler.

    Safe to call multiple times — subsequent calls are no-ops.
    """
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return
    _scheduler = BackgroundScheduler(daemon=True)
    _scheduler.add_job(
        _run_expiration,
        trigger="interval",
        seconds=60,
        id="expire_holds",
        replace_existing=True,
        misfire_grace_time=30,
    )
    _scheduler.start()
    logger.info("Hold expiration scheduler started (interval=60s).")


def stop_scheduler() -> None:
    """Gracefully stop the background scheduler."""
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Hold expiration scheduler stopped.")
    _scheduler = None
