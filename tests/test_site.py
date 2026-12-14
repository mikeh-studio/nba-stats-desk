"""Site-wide web behavior: metadata, error pages, headers and compression."""

from __future__ import annotations

import asyncio
import gzip
from dataclasses import replace
from pathlib import Path

import pytest
from app.config import Settings, get_settings
from app.main import STATIC_VERSION, app, get_repository
from app.site import (
    ROBOTS_TXT,
    CompressionMiddleware,
    error_page_copy,
)
from fastapi.testclient import TestClient
from tests.test_api import FakeRepository

STATIC = Path(__file__).parents[1] / "app/static"
HTML = {"Accept": "text/html,application/xhtml+xml"}


@pytest.fixture
def client():
    app.dependency_overrides.clear()
    app.dependency_overrides[get_repository] = lambda: FakeRepository()
    yield TestClient(app)
    app.dependency_overrides.clear()


def local_client() -> TestClient:
    return TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))


def test_pages_carry_description_icons_and_link_preview(client, monkeypatch) -> None:
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    html = client.get("/ask").text

    assert "<title>Ask NBA Stats · NBA Stats Desk</title>" in html
    assert '<meta name="description" content="Ask questions about NBA players' in html
    assert f'href="/static/icons/favicon.svg?v={STATIC_VERSION}"' in html
    assert f'href="/static/icons/apple-touch-icon.png?v={STATIC_VERSION}"' in html
    assert '<meta property="og:title" content="Ask NBA Stats" />' in html
    assert (
        '<meta property="og:image" content="http://testserver/static/og-image.jpg" />'
        in html
    )
    assert '<meta name="twitter:card" content="summary_large_image" />' in html
    for asset in ("icons/favicon.svg", "icons/apple-touch-icon.png", "og-image.jpg"):
        assert (STATIC / asset).is_file()


def test_public_base_url_sets_absolute_metadata_links(client, monkeypatch) -> None:
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://stats.example.com/")
    html = client.get("/comps").text

    assert 'content="https://stats.example.com/static/og-image.jpg"' in html
    assert (
        '<meta property="og:url" content="https://stats.example.com/comps" />' in html
    )


def test_footer_states_independence_privacy_and_links(client) -> None:
    html = client.get("/ask").text
    footer = html.split('<footer class="site-footer">', 1)[1].split("</footer>", 1)[0]

    assert "not affiliated with or endorsed by the NBA" in footer
    assert '<details class="publication-health" data-publication-health>' in footer
    assert "<summary>Sources, coverage &amp; privacy</summary>" in footer
    assert "Guest chats and followed players are saved in this browser" in footer
    assert "save questions, chats and followed players to your account" in footer
    assert footer.strip().endswith("</details>")
    assert 'href="/similarity-methodology"' in footer
    assert "https://github.com/mikeh-studio/nba-stats-desk" in footer


def test_unknown_page_renders_html_404_for_browsers(client) -> None:
    response = client.get("/no-such-page", headers=HTML)

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    assert "Page not found" in response.text
    assert 'href="/ask"' in response.text
    assert '<nav class="nav"' in response.text


def test_malformed_page_url_renders_html_404(client) -> None:
    response = client.get("/players/not-a-number", headers=HTML)

    assert response.status_code == 404
    assert "Page not found" in response.text


def test_api_and_non_browser_errors_stay_json(client) -> None:
    api = client.get("/api/no-such-endpoint", headers=HTML)
    plain = client.get("/no-such-page")
    invalid = client.get("/api/players/not-a-number", headers=HTML)

    assert api.status_code == 404 and api.json() == {"detail": "Not Found"}
    assert plain.status_code == 404 and plain.json() == {"detail": "Not Found"}
    assert invalid.status_code == 422 and "detail" in invalid.json()


def test_unhandled_error_renders_html_500_for_browsers() -> None:
    def broken_page():
        raise RuntimeError("boom")

    def broken_api():
        raise RuntimeError("boom")

    app.add_api_route("/__test-broken-page", broken_page)
    app.add_api_route("/api/__test-broken", broken_api)
    try:
        client = TestClient(app, raise_server_exceptions=False)
        page = client.get("/__test-broken-page", headers=HTML)
        api = client.get("/api/__test-broken", headers=HTML)
    finally:
        app.router.routes[:] = [
            route
            for route in app.router.routes
            if getattr(route, "path", "")
            not in {"/__test-broken-page", "/api/__test-broken"}
        ]

    assert page.status_code == 500
    assert "Something went wrong" in page.text
    assert "boom" not in page.text
    assert api.status_code == 500 and api.text == "Internal Server Error"


def test_error_copy_covers_every_status() -> None:
    assert error_page_copy(404)[0] == "Page not found"
    assert error_page_copy(503)[0] == "Temporarily unavailable"
    assert error_page_copy(502)[0] == "Something went wrong"
    assert error_page_copy(410)[0] == "Page not found"


def test_robots_and_favicon(client) -> None:
    robots = client.get("/robots.txt")
    favicon = client.get("/favicon.ico", follow_redirects=False)

    assert robots.status_code == 200 and robots.text == ROBOTS_TXT
    assert "Disallow: /api/" in robots.text
    assert favicon.status_code == 301
    assert (
        favicon.headers["location"] == f"/static/icons/favicon.svg?v={STATIC_VERSION}"
    )


def test_security_headers_on_pages_api_and_static(client) -> None:
    for path in ("/ask", "/api/health", f"/static/base.css?v={STATIC_VERSION}"):
        response = client.get(path)
        assert response.headers["x-frame-options"] == "DENY", path
        assert response.headers["content-security-policy"] == "frame-ancestors 'none'"
        assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "camera=()" in response.headers["permissions-policy"]
        # Static files already set nosniff; the middleware must not duplicate it.
        assert response.headers.get_list("x-content-type-options") == ["nosniff"]


def test_head_answers_pages_without_body_and_leaves_api_alone(client) -> None:
    page = client.head("/ask")
    api = client.head("/api/health")

    assert page.status_code == 200
    assert page.content == b""
    assert page.headers["content-type"].startswith("text/html")
    assert api.status_code == 405


def test_static_assets_and_similarity_data_are_gzipped(client) -> None:
    script = client.get(
        f"/static/agent.js?v={STATIC_VERSION}", headers={"Accept-Encoding": "gzip"}
    )

    assert script.headers["content-encoding"] == "gzip"
    assert "max-age=31536000" in script.headers["cache-control"]


def test_compression_covers_only_static_and_similarity_paths() -> None:
    body = b"x" * 4096

    async def inner(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def run(path: str) -> dict:
        sent: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        scope = {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": [(b"accept-encoding", b"gzip")],
        }
        await CompressionMiddleware(inner)(scope, receive, send)
        return {
            "headers": dict(sent[0]["headers"]),
            "body": b"".join(m.get("body", b"") for m in sent[1:]),
        }

    for path in ("/api/similarity-map", "/static/agent.js"):
        compressed = asyncio.run(run(path))
        assert compressed["headers"][b"content-encoding"] == b"gzip", path
        assert gzip.decompress(compressed["body"]) == body
    # Pages, Ask (including its stream) and candidate-served routes stay
    # unbuffered so a response start reaches the client before its body.
    for path in ("/ask", "/api/agent/ask/stream", "/api/players/1", "/compare"):
        plain = asyncio.run(run(path))
        assert b"content-encoding" not in plain["headers"], path
        assert plain["body"] == body


def test_model_picker_shows_only_to_direct_local_visitors(client) -> None:
    public = client.get("/ask").text
    proxied = (
        local_client().get("/ask", headers={"X-Forwarded-For": "203.0.113.9"}).text
    )
    local = local_client().get("/ask").text

    assert "data-agent-provider" not in public
    assert "data-agent-provider" not in proxied
    assert "Model settings" in local and "data-agent-provider" in local


def test_history_copy_matches_where_chats_are_saved(client) -> None:
    public = client.get("/ask").text
    with_history = replace(Settings.from_env(), agent_history_enabled=True)
    app.dependency_overrides[get_settings] = lambda: with_history
    local = local_client().get("/ask").text

    assert "Chats are saved only in this browser." in public
    assert "history file" not in public
    assert "data-server-history" not in public
    assert "the local app’s history file" in local
    assert "data-server-history" in local
