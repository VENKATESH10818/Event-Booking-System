from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1 import auth, bookings, events
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.scheduler import start_scheduler, stop_scheduler
from app.db.session import engine

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Reliable, limited-capacity event booking backend.",
    lifespan=lifespan,
)

register_exception_handlers(app)

api_prefix = settings.API_V1_PREFIX
app.include_router(auth.router, prefix=api_prefix)
app.include_router(events.router, prefix=api_prefix)
app.include_router(bookings.router, prefix=api_prefix)


@app.get("/health", tags=["meta"], summary="Health check")
def health() -> dict:
    """Liveness check including a database connectivity probe."""
    from sqlalchemy import text

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    return {"status": "ok" if db_ok else "degraded", "database": db_ok}
