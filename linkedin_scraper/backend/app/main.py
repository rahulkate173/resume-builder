"""FastAPI application entrypoint."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.health import router as health_router
from app.api.routes.profiles import router as profiles_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.services.apify_service import LinkedInApifyService


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application."""
    app_settings = settings or get_settings()
    configure_logging(app_settings.debug)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.apify_service = LinkedInApifyService(app_settings)
        yield

    application = FastAPI(
        title=app_settings.app_name,
        version=app_settings.app_version,
        description=(
            "Modular FastAPI backend for scraping a single LinkedIn profile at a time "
            "using Apify (HarvestAPI LinkedIn Profile Scraper)."
        ),
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(application)

    application.include_router(health_router, prefix=app_settings.api_v1_prefix)
    application.include_router(profiles_router, prefix=app_settings.api_v1_prefix)

    @application.get("/", tags=["Root"])
    async def root() -> dict[str, str]:
        return {
            "service": app_settings.app_name,
            "version": app_settings.app_version,
            "docs": "/docs",
            "health": f"{app_settings.api_v1_prefix}/health",
        }

    return application


app = create_app()
