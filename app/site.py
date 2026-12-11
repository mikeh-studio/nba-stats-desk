"""Site-wide web behavior: page metadata, error pages, and response hardening.

These pieces sit outside any single page so every HTML route gets the same
metadata, error handling and headers without each handler repeating them.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from starlette.middleware.gzip import GZipMiddleware

from app.config import get_settings

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

SITE_NAME = "NBA Stats Desk"
SITE_DESCRIPTION = (
    "Ask questions about NBA players and get answers built from box-score "
    "evidence, with comparisons, percentiles, charts and style comps."
)
REPO_URL = "https://github.com/mikeh-studio/nba-stats-desk"

# Paths that never serve HTML pages: errors there stay JSON for API clients.
_NON_PAGE_PREFIXES = ("/api/", "/static/", "/publication-core", "/jobs-monitor")

# Applied to every response. Each one is safe for the app as it stands: the
# app is never framed, needs no device APIs, and sends no cross-site referrers.
# A full Content-Security-Policy needs the inline import map and the Plotly CDN
# accounted for first, so only frame-ancestors is enforced here.
SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", b"frame-ancestors 'none'"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (
        b"permissions-policy",
        b"camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    ),
)

ROBOTS_TXT = """User-agent: *
Disallow: /api/
Disallow: /jobs-monitor/
Disallow: /publication-core
"""

ERROR_COPY = {
    404: (
        "Page not found",
        "That page doesn't exist or has moved. Search for a player above, or "
        "start from Ask.",
    ),
    405: (
        "Page not found",
        "That page doesn't exist or has moved. Search for a player above, or "
        "start from Ask.",
    ),
    500: (
        "Something went wrong",
        "The page hit an unexpected error. Try again in a moment; if it keeps "
        "happening, start a new question from Ask.",
    ),
    503: (
        "Temporarily unavailable",
        "The data behind this page is unavailable right now. Try again in a moment.",
    ),
}


def absolute_url(request: Any, path: str) -> str:
    """Absolute URL for page metadata, preferring the configured public origin."""
    base = get_settings().public_base_url
    if not base:
        base = f"{request.url.scheme}://{request.url.netloc}"
    return f"{base}{path if path.startswith('/') else '/' + path}"


def wants_html_page(request: Any) -> bool:
    """True for browser page navigations, which should get an HTML error page."""
    if request.method not in {"GET", "HEAD"}:
        return False
    path = request.url.path
    if path.startswith(_NON_PAGE_PREFIXES) or path in {"/robots.txt"}:
        return False
    return "text/html" in request.headers.get("accept", "")


def error_page_copy(status_code: int) -> tuple[str, str]:
    if status_code in ERROR_COPY:
        return ERROR_COPY[status_code]
    return ERROR_COPY[500] if status_code >= 500 else ERROR_COPY[404]


class SecurityHeadersMiddleware:
    """Add baseline security headers without overriding route-specific ones."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers.extend(
                    (name, value)
                    for name, value in SECURITY_HEADERS
                    if name not in present
                )
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)


class HeadAsGetMiddleware:
    """Answer HEAD for pages the way GET would, without a body.

    FastAPI only registers GET for page routes, so uptime checks and link
    previewers that send HEAD received 405. API routes are left alone so a
    HEAD never triggers warehouse work.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] != "HEAD"
            or scope["path"].startswith(_NON_PAGE_PREFIXES)
        ):
            await self.app(scope, receive, send)
            return

        async def send_without_body(message: Message) -> None:
            if message["type"] == "http.response.body":
                if message.get("more_body", False):
                    return
                message = {"type": "http.response.body", "body": b""}
            await send(message)

        await self.app(dict(scope, method="GET"), receive, send_without_body)


# Only these paths are compressed: versioned static assets and the read-only
# similarity data (1.6 MB of JSON for /api/similarity-map). Other responses
# stay unbuffered because gzip holds the response start until the first body
# chunk, and offline-candidate responses recheck authority right after their
# start is delivered. Pages themselves are ~15 KB, so little is lost.
COMPRESSED_PREFIXES = ("/static/", "/api/similarity-map")


class CompressionMiddleware:
    """Gzip static assets and similarity data over 1 KB."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1024)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith(COMPRESSED_PREFIXES):
            await self.gzip(scope, receive, send)
            return
        await self.app(scope, receive, send)
