"""Structured error taxonomy for backend failures.

Each subclass maps a class of HTTP/transport failure to an actionable message.
``classify_http`` turns a raw HTTP failure into the right typed error so callers
(and the retry layer) can branch on type instead of parsing strings.
"""

from __future__ import annotations

from collections.abc import Mapping

from higgsfield_mcp.backends.base import BackendError


class AuthError(BackendError):
    """401/403 with no bot-challenge signal: credentials are missing or invalid."""


class InsufficientCreditsError(BackendError):
    """403 from the official API when the account balance cannot cover the generation."""


class RequestConflictError(BackendError):
    """409: the request is still queued or in progress (e.g. deleting it too early)."""


class ModelUnavailableError(BackendError):
    """423/503: the model is temporarily blocked, disabled or not ready. Retry later."""


class RateLimitError(BackendError):
    """429: too many requests. ``retry_after`` is seconds from the Retry-After header."""

    def __init__(
        self,
        message: str,
        *,
        retry_after: float | None = None,
        status_code: int | None = None,
        body: str | None = None,
    ) -> None:
        super().__init__(message, status_code=status_code, body=body)
        self.retry_after = retry_after


class BotChallengeError(BackendError):
    """403 Cloudflare managed challenge (TLS fingerprint). Not an auth problem."""


class SchemaError(BackendError):
    """2xx response whose body is missing required fields (e.g. no job id)."""


class NetworkError(BackendError):
    """Transport-level failure (connection reset, timeout, DNS)."""


class CircuitOpenError(BackendError):
    """The circuit breaker is open: the backend is failing and is cooling down."""


def parse_retry_after(value: str | None) -> float | None:
    """Parse a Retry-After header value in delta-seconds form. HTTP-date form is ignored."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def classify_http(
    status_code: int,
    body: str | None = None,
    headers: Mapping[str, str] | None = None,
) -> BackendError:
    """Map an HTTP failure to a typed error."""
    headers = headers or {}
    lower_headers = {k.lower(): v for k, v in headers.items()}
    text = (body or "")[:500]
    if correlation_id := lower_headers.get("x-correlation-id"):
        text = f"{text} [X-Correlation-ID: {correlation_id}]".strip()

    if status_code == 403:
        cf = str(lower_headers.get("cf-mitigated", "")).lower()
        if "challenge" in cf or "just a moment" in text.lower():
            return BotChallengeError(
                "Cloudflare TLS-fingerprint challenge (HTTP 403). "
                "Upgrade curl-cffi or retry later from a residential IP.",
                status_code=status_code,
                body=text,
            )
        if "credit" in text.lower() or "balance" in text.lower():
            return InsufficientCreditsError(
                f"Insufficient credits (HTTP 403). Top up at https://console.higgsfield.ai. {text}",
                status_code=status_code,
                body=text,
            )
    if status_code in (401, 403):
        return AuthError(
            f"Authentication failed (HTTP {status_code}). Check credentials. {text}",
            status_code=status_code,
            body=text,
        )
    if status_code == 400 and "concurrent" in text.lower():
        return RateLimitError(
            f"Concurrency limit reached (HTTP 400). Wait for a running request to finish. {text}",
            status_code=status_code,
            body=text,
        )
    if status_code == 409:
        return RequestConflictError(
            f"Request still queued or in progress (HTTP 409). Wait for it to finish. {text}",
            status_code=status_code,
            body=text,
        )
    if status_code in (423, 503):
        return ModelUnavailableError(
            f"Model temporarily unavailable (HTTP {status_code}). Retry later. {text}",
            status_code=status_code,
            body=text,
        )
    if status_code == 429:
        return RateLimitError(
            "Rate limited (HTTP 429).",
            retry_after=parse_retry_after(lower_headers.get("retry-after")),
            status_code=status_code,
            body=text,
        )
    return BackendError(f"HTTP {status_code}: {text}", status_code=status_code, body=text)
