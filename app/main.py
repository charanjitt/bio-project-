"""FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.database import get_connection, init_db
from app.routers import analytics, auth, blood_tests, patients, screenings


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Initialize SQLite schema and required directories on startup."""
    init_db()
    yield


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    app = FastAPI(
        title="Vitamin Deficiency AI Screening API",
        description=(
            "Backend API and SQLite database for non-invasive vitamin deficiency screening "
            "from clinical/smartphone images (nails, tongue, eyes, skin) and blood-test validation."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth.router)
    app.include_router(patients.router)
    app.include_router(screenings.router)
    app.include_router(blood_tests.router)
    app.include_router(analytics.router)

    @app.get("/health", tags=["System"])
    def health_check() -> dict[str, object]:
        """Verify API and database health and list loaded CNN checkpoints."""
        settings = get_settings()
        with get_connection() as conn:
            conn.execute("SELECT 1").fetchone()

        checkpoints = (
            sorted(p.name for p in settings.model_dir.glob("*.keras"))
            if settings.model_dir.exists()
            else []
        )
        return {
            "status": "ok",
            "database": str(settings.db_path),
            "trained_cnn_checkpoints": checkpoints,
        }

    return app


app = create_app()
