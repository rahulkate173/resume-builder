"""Custom domain exceptions and FastAPI error handlers."""

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse


class ScraperBaseError(Exception):
    """Base exception for all scraper service errors."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code: str = "INTERNAL_ERROR"

    def __init__(self, message: str, *, details: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class InvalidProfileURLError(ScraperBaseError):
    """Raised when the provided LinkedIn profile URL is invalid or represents bulk input."""

    status_code = 422
    error_code = "INVALID_PROFILE_URL"


class ConfigurationError(ScraperBaseError):
    """Raised when required configuration (such as APIFY_TOKEN) is missing."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "CONFIGURATION_ERROR"


class ProfileNotFoundError(ScraperBaseError):
    """Raised when Apify returns no profile record for the requested URL."""

    status_code = status.HTTP_404_NOT_FOUND
    error_code = "PROFILE_NOT_FOUND"


class ApifyTimeoutError(ScraperBaseError):
    """Raised when an Apify actor run exceeds the configured timeout."""

    status_code = status.HTTP_504_GATEWAY_TIMEOUT
    error_code = "APIFY_TIMEOUT"


class ApifyServiceError(ScraperBaseError):
    """Raised when Apify fails to run or returns an unexpected error."""

    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "APIFY_UPSTREAM_ERROR"


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers on the FastAPI application."""

    @app.exception_handler(ScraperBaseError)
    async def handle_scraper_error(
        _request: Request, exc: ScraperBaseError
    ) -> JSONResponse:
        payload: dict[str, str] = {
            "error_code": exc.error_code,
            "detail": exc.message,
        }
        if exc.details:
            payload["details"] = exc.details
        return JSONResponse(status_code=exc.status_code, content=payload)
