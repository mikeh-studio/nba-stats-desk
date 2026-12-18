from __future__ import annotations

import json
import logging
import os
import re
import time
from collections import OrderedDict
from collections.abc import MutableMapping
from contextlib import asynccontextmanager
from contextvars import copy_context
from copy import deepcopy
from datetime import UTC, date, datetime
from functools import lru_cache
from html import escape
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Annotated, Any, Literal, cast
from uuid import uuid4

from anyio.to_thread import current_default_thread_limiter
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, StrictInt, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import accounts, workspaces
from app.agent.account_usage import account_usage_scope
from app.agent.analytics import MetricRequest
from app.agent.capacity import CapacityExceeded, Delivery, admission
from app.agent.conversation import InMemoryConversationStore, get_conversation_store
from app.agent.execution import ExecutionFailure
from app.agent.followup import (
    analysis_context,
    hydrate_availability_context,
    successful_analysis,
)
from app.agent.history import (
    append_history_turn,
    clear_history,
    read_history,
    saved_context_question,
)
from app.agent.observability import LOGGER_NAME, AgentTrace
from app.agent.private_traces import PrivateCapture
from app.agent.service import AgentDisabledError, StatsAgent
from app.config import (
    AGENT_MODEL_OPTIONS,
    AGENT_MODEL_VALUES,
    Settings,
    get_settings,
)
from app.following import MAX_PLAYERS
from app.rate_limit import get_agent_rate_limiter
from app.repository import (
    BigQueryWarehouseRepository,
    CompareFocus,
    CompareWindow,
    WarehouseRepository,
    get_compare_focus_options,
    get_compare_window_options,
)
from app.research import (
    ResearchQuery,
    available_research,
    breakdown,
    load_context,
    load_research_evidence,
)
from app.research_studies import catalog as research_catalog
from app.seasons import (
    DEFAULT_SEASON,
    SEASONS,
    _selected_season,
    current_season,
    settings_for_season,
    validate_season,
)
from app.security import is_direct_local, rate_limit_identity, require_local_history
from app.serving.contract import ServingError
from app.serving.published_player import (
    PublishedPlayerGameNotFound,
    PublishedPlayerScope,
    player_search_items,
)
from app.site import (
    REPO_URL,
    ROBOTS_TXT,
    SITE_DESCRIPTION,
    SITE_NAME,
    CompressionMiddleware,
    HeadAsGetMiddleware,
    SecurityHeadersMiddleware,
    absolute_url,
    error_page_copy,
    wants_html_page,
)
from app.telemetry import instrument_compare_view, instrument_player_view
from app.what_changed import ComparisonPeriod, SeasonPhase, WhatChangedUnavailable

BASE_DIR = Path(__file__).resolve().parent
STATIC_VERSION = "20261218-durable-workspaces"


def _static_js_modules() -> tuple[str, ...]:
    return tuple(path.name for path in sorted((BASE_DIR / "static").glob("*.js")))


STATIC_JS_MODULES = _static_js_modules()
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.globals["static_version"] = STATIC_VERSION
templates.env.globals["static_js_modules"] = STATIC_JS_MODULES
templates.env.globals["available_seasons"] = SEASONS
templates.env.globals["site_name"] = SITE_NAME
templates.env.globals["site_description"] = SITE_DESCRIPTION
templates.env.globals["repo_url"] = REPO_URL
templates.env.globals["absolute_url"] = absolute_url
TRACKING_CAP = MAX_PLAYERS
HEALTH_CACHE_TTL_SECONDS = 60
PERFORMANCE_CACHE_TTL_SECONDS = 900
PERFORMANCE_STALE_TTL_SECONDS = 3600
PLAYER_DETAIL_CACHE_TTL_SECONDS = 300
PLAYER_DETAIL_STALE_TTL_SECONDS = 900
PERFORMANCE_INITIAL_DEFAULT_LIMIT = 240
PAYLOAD_CACHE_MAX_ENTRIES = 256
_health_cache: dict[int, tuple[float, dict[str, Any]]] = {}
_payload_cache: dict[tuple[Any, ...], tuple[float, Any]] = {}
_payload_cache_lock = Lock()
_payload_refreshing: set[tuple[Any, ...]] = set()
_payload_building: dict[tuple[Any, ...], Event] = {}
_repo_refs: dict[int, Any] = {}
app_logger = logging.getLogger(__name__)


class CacheControlledStaticFiles(StaticFiles):
    async def get_response(
        self, path: str, scope: MutableMapping[str, Any]
    ) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            query = (scope.get("query_string") or b"").decode("utf-8", "ignore")
            cache_control = (
                "public, max-age=31536000, immutable"
                if "v=" in query
                else "public, max-age=300"
            )
            response.headers.setdefault("Cache-Control", cache_control)
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
        return response


class PriorPlayer(BaseModel):
    player_id: int = Field(ge=1)
    player_name: str = Field(min_length=1, max_length=80)
    role: Literal["focal", "teammate"] | None = None


class PriorStatFilter(BaseModel):
    component: Literal[
        "pts",
        "reb",
        "ast",
        "stl",
        "blk",
        "tov",
        "min",
        "fgm",
        "fga",
        "fg3m",
        "fg3a",
        "ftm",
        "fta",
        "oreb",
        "dreb",
        "pf",
        "plus_minus",
    ]
    op: Literal["gt", "gte", "lt", "lte", "eq"]
    value: float = Field(strict=True, allow_inf_nan=False)


class PriorScope(BaseModel):
    report_baseline: Literal["season", "prior-year"] | None = None
    season: str | None = Field(default=None, max_length=7)
    start: date | None = None
    end: date | None = None
    start_date: date | None = None
    as_of: date | None = None
    season_type: Literal["Regular Season", "Playoffs", "Both"] | None = None
    playoff_round: (
        Literal[
            "first_round",
            "conference_semifinals",
            "conference_finals",
            "nba_finals",
        ]
        | None
    ) = None
    phases: list[Literal["Regular Season", "Playoffs", "Both"]] = Field(
        default_factory=list, max_length=2
    )
    team_abbr: str | None = Field(default=None, pattern=r"^[A-Z]{2,4}$")
    opponent_abbr: str | None = Field(default=None, pattern=r"^[A-Z]{2,4}$")
    home_away: Literal["HOME", "AWAY"] | None = None
    game_result: Literal["W", "L"] | None = None
    weekdays: list[Annotated[StrictInt, Field(ge=0, le=6)]] | None = Field(
        default=None, min_length=1, max_length=7
    )
    stat_filters: list[PriorStatFilter] | None = Field(
        default=None, min_length=1, max_length=8
    )
    window: (
        Literal[
            "season_to_date",
            "last_n_games",
            "prior_n_games",
            "last_n_days",
            "last_n_months",
            "last_week",
            "last_month",
            "date_range",
        ]
        | None
    ) = None
    n: StrictInt | None = Field(default=None, ge=1, le=10000)
    seasons: list[str] | None = Field(default=None, max_length=4)

    @model_validator(mode="after")
    def _validate_playoff_round_phase(self) -> PriorScope:
        if self.playoff_round is not None and (
            self.season_type not in (None, "Playoffs")
            or any(phase != "Playoffs" for phase in self.phases)
        ):
            raise ValueError("playoff_round requires Playoffs scope")
        return self


class PriorAvailability(BaseModel):
    player_id: int = Field(ge=1)
    teammate_id: int = Field(ge=1)
    season: str = Field(max_length=7)
    phase: Literal["Regular Season", "Playoffs", "Both"]
    explicit_phase: bool = False
    start: date | None = None
    end: date | None = None
    home_away: Literal["home", "away"] | None = None
    opponent: str | None = Field(default=None, max_length=3)
    metrics: list[str] = Field(max_length=24)
    aggregation: Literal["average", "total"] = "average"
    include_limited_minutes: bool = False
    minutes_threshold: float = Field(default=0.5, gt=0, le=1)


class PriorAward(BaseModel):
    award_key: str = Field(min_length=1, max_length=32)
    season: str = Field(pattern=r"^20\d{2}-\d{2}$")
    performance_phase: Literal["Regular Season", "Playoffs", "Finals"]


class PriorPublicationIdentity(PriorPlayer):
    mention: str = Field(min_length=1, max_length=80)


class PriorAnalysis(BaseModel):
    restore_publication_clarification: Literal[True] | None = None
    publication_id: str | None = Field(default=None, pattern=r"^pub_[0-9a-f]{16}$")
    publication_identity_choices: list[PriorPublicationIdentity] | None = Field(
        default=None, max_length=6
    )
    publication_comparison_choices: (
        dict[Literal["0", "1"], Annotated[int, Field(ge=1)]] | None
    ) = Field(default=None, max_length=2)
    question: str = Field(min_length=1, max_length=4000)
    players: list[PriorPlayer] = Field(default_factory=list, max_length=2)
    scope: PriorScope = Field(default_factory=PriorScope)
    metrics: list[str] = Field(default_factory=list, max_length=24)
    availability_scope: PriorAvailability | None = None
    split_question: str | None = Field(default=None, max_length=4000)
    opponent_splits_question: str | None = Field(default=None, max_length=4000)
    reference_question: str | None = Field(default=None, max_length=4000)
    award_reference: PriorAward | None = None
    analysis_type: (
        Literal[
            "availability",
            "summary",
            "comparison",
            "appearances",
            "player_split",
            "opponent_splits",
            "derived_series",
            "game_log",
            "game_performance",
        ]
        | None
    ) = None


class AgentAskRequest(BaseModel):
    # Question length policy lives in _validate_agent_question so every
    # violation gets the same 400 with a readable detail message.
    question: str
    conversation_id: str | None = Field(default=None, max_length=80)
    previous_context: PriorAnalysis | None = None
    # Set when the user clicks a clarification option; the agent resumes the
    # pending question with this player pinned instead of re-resolving.
    selected_player_id: int | None = Field(default=None, ge=1)
    selected_player_name: str | None = Field(default=None, max_length=80)
    # Which LLM backend answers this question; defaults to OpenAI.
    provider: Literal["openai", "claude", "openrouter"] | None = None
    # Concrete model id for the selected provider; env defaults apply when empty.
    model: str | None = Field(default=None, max_length=80)


class WeeklyPTSRequest(BaseModel):
    player_id: int = Field(ge=1)
    aggregation: Literal["total", "average"] = "average"


def _selected_player(payload: AgentAskRequest) -> dict[str, Any] | None:
    name = (payload.selected_player_name or "").strip()
    if not name:
        return None
    return {"player_id": payload.selected_player_id, "player_name": name}


def _selected_agent_provider(
    payload: AgentAskRequest,
) -> Literal["openai", "claude", "openrouter"]:
    return payload.provider or "openai"


def _selected_agent_model(payload: AgentAskRequest, settings: Settings) -> str:
    provider = _selected_agent_provider(payload)
    requested = (payload.model or "").strip()
    if requested:
        if requested not in AGENT_MODEL_VALUES[provider]:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported {provider} model: {requested}",
            )
        return requested
    if provider == "openrouter":
        return settings.openrouter_agent_model
    return (
        settings.anthropic_agent_model
        if provider == "claude"
        else settings.openai_agent_model
    )


def _time_ago(value: str | None) -> str:
    if not value:
        return "unavailable"
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        diff = datetime.now(UTC) - dt
        seconds = int(diff.total_seconds())
        if seconds < 60:
            return "just now"
        if seconds < 3600:
            m = seconds // 60
            return f"{m} minute{'s' if m != 1 else ''} ago"
        if seconds < 86400:
            h = seconds // 3600
            return f"{h} hour{'s' if h != 1 else ''} ago"
        d = seconds // 86400
        return f"{d} day{'s' if d != 1 else ''} ago"
    except (ValueError, TypeError):
        return str(value)


templates.env.filters["time_ago"] = _time_ago


def _configure_weekly_snapshot(application: FastAPI) -> None:
    """Attach the locally installed weekly build when present at startup."""
    if getattr(application.state, "weekly_pts", None) is not None:
        return
    configured = os.environ.get("NBA_WEEKLY_SNAPSHOT_ROOT")
    if (
        configured
        and (Path(configured) / "reports/weekly-snapshots/app-selection.json").is_file()
    ):
        from app.serving.local_weekly import LocalWeeklyPTS

        application.state.weekly_pts = LocalWeeklyPTS(configured)


@asynccontextmanager
async def _lifespan(application: FastAPI):
    from app.agent.intelligence import get_provider
    from app.agent.runtime_policy import get_runtime_policy

    settings = _dependency_override_value(get_settings) or get_settings()
    runtime = get_runtime_policy()
    if runtime is not None:
        runtime.validate_settings(settings)
    get_provider(settings)
    _configure_weekly_snapshot(application)
    _start_cache_prewarm()
    if not workspaces.enabled():
        if os.getenv("NBA_WORKSPACES") == "local":
            logging.getLogger(__name__).warning(
                "Private workspaces stay disabled: %s. The pilot keeps state "
                "in one process.",
                workspaces.shared_deployment_reason(),
            )
        yield
        return
    import asyncio

    async def reap():
        while True:
            await asyncio.sleep(60)
            try:
                await asyncio.to_thread(workspaces.cleanup)
            except HTTPException:
                logging.getLogger(__name__).warning(
                    "Workspace cleanup unavailable. Retrying in one minute."
                )

    job = asyncio.create_task(reap())
    try:
        yield
    finally:
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)


app = FastAPI(title="NBA Stats Desk Public API", version="1.0.0", lifespan=_lifespan)
app.include_router(accounts.router)
app.include_router(workspaces.router)
app.mount(
    "/static",
    CacheControlledStaticFiles(directory=str(BASE_DIR / "static")),
    name="static",
)
agent_logger = logging.getLogger(LOGGER_NAME)

_PLAYER_PAGE_PATH = re.compile(r"/players/\d+(?:/content)?$")


async def _published_player_request(request: Request, path: str):
    if (
        request.method != "GET"
        or request.scope.get("offline_pts_candidate")
        or (
            path not in {"/players", "/api/players/search"}
            and not _PLAYER_PAGE_PATH.fullmatch(path)
        )
    ):
        return False
    state = request.app.state
    if not getattr(state, "production_publication_enabled", False):
        return False
    # The canonical HTML shell contains no player facts. Its content request
    # selects and verifies the current serving mode when the browser asks for data.
    if not request.query_params and re.fullmatch(r"/players/\d+", path):
        return False
    # Explicit publication links stay on the publication path even in legacy mode.
    pinned = bool(_PLAYER_PAGE_PATH.fullmatch(path)) and (
        "publication_id" in request.query_params or "game_id" in request.query_params
    )
    if (
        not pinned
        and request.query_params.get("season", DEFAULT_SEASON) != DEFAULT_SEASON
    ):
        return False
    reader = getattr(state, "publication_player_mode", None)
    mode = await reader() if reader else None
    request.scope["published_player_mode"] = mode
    return pinned or mode != "legacy"


class SeasonMiddleware:
    """Keep season context through actual delivery without buffering responses."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        path = request.url.path.rstrip("/")
        published_player = await _published_player_request(request, path)
        if published_player:
            scope["published_player_read"] = True
        # Historical scope belongs to Ask questions or explicit API reads, not tabs.
        if (
            request.method == "GET"
            and not request.url.path.startswith(("/api/", "/static/"))
            and "season" in request.query_params
            and not published_player
            and not scope.get("offline_pts_candidate", False)
        ):
            url = request.url.remove_query_params("season")
            response = RedirectResponse(
                url.path + ("?" + url.query if url.query else "")
            )
            await response(scope, receive, send)
            return
        try:
            season = validate_season(request.query_params.get("season", DEFAULT_SEASON))
        except ValueError as exc:
            response = JSONResponse(status_code=422, content={"detail": str(exc)})
            await response(scope, receive, send)
            return
        token = _selected_season.set(season)
        try:
            await self.app(scope, receive, send)
        finally:
            _selected_season.reset(token)


class LocalDevSourceBoundary:
    """Pure ASGI guard: preserve streaming send/backpressure semantics."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and get_settings().ask_local_espn_dev:
            request = Request(scope)
            if not is_direct_local(request):
                response = JSONResponse(
                    status_code=403,
                    content={
                        "detail": "ESPN dev review requires direct localhost access"
                    },
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class TrustedRuntimeBoundary:
    """Reject background/catalog requests before FastAPI dependencies execute."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        from app.agent.runtime_policy import get_runtime_policy, runtime_policy_scope

        runtime = get_runtime_policy()
        if runtime is None or scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method, path = scope["method"], scope["path"]
        allowed = (
            method == "GET" and (path in {"/", "/ask"} or path.startswith("/static/"))
        ) or (method == "POST" and path in {"/api/agent/ask", "/api/agent/ask/stream"})
        if not allowed:
            await JSONResponse(
                status_code=403,
                content={"detail": "Operation is outside the runtime policy."},
            )(scope, receive, send)
            return
        with runtime_policy_scope(runtime):
            if method != "POST":
                await self.app(scope, receive, send)
                return
            from app.agent.runtime_policy import CURRENT_ADMISSION, admit_runtime

            # Parse and authorize before any FastAPI dependency can construct a
            # repository or client. Replay the bounded body for normal validation.
            messages, body = [], b""
            while True:
                message = await receive()
                if message["type"] != "http.request":
                    return
                messages.append(message)
                body += message.get("body", b"")
                if len(body) > 32768:
                    await JSONResponse(
                        status_code=403,
                        content={"detail": "Request denied by runtime policy."},
                    )(scope, receive, send)
                    return
                if not message.get("more_body", False):
                    break
            try:
                payload = AgentAskRequest.model_validate_json(body)
                settings = _dependency_override_value(get_settings) or get_settings()
                runtime.validate_settings(settings)
                if (
                    payload.previous_context is not None
                    or payload.selected_player_id is not None
                    or payload.selected_player_name is not None
                ):
                    raise ExecutionFailure("runtime_context_denied")
                admitted = admit_runtime(
                    question=payload.question,
                    streaming=path.endswith("/stream"),
                    provider=_selected_agent_provider(payload),
                    model=_selected_agent_model(payload, settings),
                )
            except Exception:
                await JSONResponse(
                    status_code=403,
                    content={"detail": "Request denied by runtime policy."},
                )(scope, receive, send)
                return
            token = CURRENT_ADMISSION.set(admitted)

            async def replay():
                return messages.pop(0) if messages else await receive()

            try:
                await self.app(scope, replay, send)
            finally:
                CURRENT_ADMISSION.reset(token)
                if admitted is not None and not admitted.worker_started:
                    admitted.cancelled.set()
                    admitted.finish("admission_error")


app.add_middleware(LocalDevSourceBoundary)
app.add_middleware(SeasonMiddleware)
app.add_middleware(TrustedRuntimeBoundary)
# Outermost last: HEAD becomes GET before compression and headers apply.
app.add_middleware(CompressionMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(HeadAsGetMiddleware)


def _error_page(request: Request, status_code: int) -> HTMLResponse:
    title, message = error_page_copy(status_code)
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            "request": request,
            "page_title": title,
            "error_title": title,
            "error_message": message,
            "status_code": status_code,
        },
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


@app.exception_handler(StarletteHTTPException)
async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
    # Browser navigations get a page; API clients and tests keep JSON details.
    if exc.status_code in {404, 405} or exc.status_code >= 500:
        if wants_html_page(request):
            return _error_page(
                request, 404 if exc.status_code == 405 else exc.status_code
            )
    return await http_exception_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError) -> Response:
    # A malformed page URL such as /players/abc is a missing page to a visitor.
    if wants_html_page(request):
        return _error_page(request, 404)
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(Exception)
async def _unhandled_error(request: Request, exc: Exception) -> Response:
    if wants_html_page(request):
        return _error_page(request, 500)
    return PlainTextResponse("Internal Server Error", status_code=500)


@app.get("/robots.txt", include_in_schema=False)
def robots_txt() -> Response:
    return Response(
        ROBOTS_TXT,
        media_type="text/plain",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> RedirectResponse:
    return RedirectResponse(
        f"/static/icons/favicon.svg?v={STATIC_VERSION}", status_code=301
    )


def _dependency_override_value(callable_: Any) -> Any | None:
    override = app.dependency_overrides.get(callable_)
    if override is None:
        return None
    return override()


@lru_cache(maxsize=8)
def _cached_repository(settings: Settings) -> BigQueryWarehouseRepository:
    return BigQueryWarehouseRepository(settings)


def get_repository(
    settings: Annotated[Settings, Depends(get_settings)],
    request: Request,
) -> WarehouseRepository | None:
    if request.scope.get("published_player_read"):
        return None
    return _warehouse_repository(settings)


def _warehouse_repository(settings: Settings) -> WarehouseRepository:
    from app.agent.runtime_policy import get_runtime_policy

    runtime = get_runtime_policy()
    if runtime is not None and runtime.source_policy is None:
        raise HTTPException(
            status_code=403, detail="A trusted source policy is required."
        )
    repo = _cached_repository(settings_for_season(settings, current_season()))
    repo.active_three_point_leaders = getattr(
        app.state, "active_three_point_leaders", None
    )
    repo.ask_publication_source = (
        getattr(app.state, "ask_publication_source", None)
        if getattr(app.state, "production_publication_enabled", False)
        else None
    )
    repo.ask_publication_serving_mode = getattr(
        app.state, "ask_publication_serving_mode", "off"
    )
    return repo


def get_agent_client() -> Any | None:
    return None


def get_candidate_service() -> Any | None:
    """Trusted process composition only; never selected from HTTP or env."""
    return None


def _weekly_pts(request, operation, *args):
    """Use the configured local build separately from warehouse-backed fields."""
    service = getattr(request.app.state, "weekly_pts", None)
    if service is None:
        return None
    try:
        result = getattr(service, operation)(*args)
        if result["binding"]["scope"]["season"] != current_season():
            return None
        return result
    except (ServingError, OSError, ValueError, KeyError, TypeError):
        app_logger.warning("Weekly PTS snapshot unavailable")
        return None


@app.post("/api/weekly-pts/ask")
def api_weekly_pts_ask(request: Request, payload: WeeklyPTSRequest) -> Response:
    result = _weekly_pts(request, "ask", payload.player_id, payload.aggregation)
    if result is None:
        raise HTTPException(status_code=503, detail="Weekly PTS snapshot unavailable.")
    return _CandidateResponse(
        JSONResponse(result).body,
        request.app.state.weekly_pts,
        (),
        payload=result,
        media_type="application/json",
    )


def _candidate_season(request: Request) -> str:
    seasons = request.query_params.getlist("season")
    if (
        len(seasons) != 1
        or seasons[0] not in ("2025-26", "2026-27")
        or any(
            len(request.query_params.getlist(key)) != 1 for key in request.query_params
        )
    ):
        raise HTTPException(
            status_code=400, detail="Select an explicit supported season."
        )
    return seasons[0]


def _candidate_body_send(send, candidate, *, payload=None, seasons=()):
    """Abort an already-started response if its authority changes before a body."""

    async def checked_send(message):
        if message["type"] == "http.response.body":
            try:
                if payload is None:
                    await run_in_threadpool(candidate.check, seasons)
                else:
                    await run_in_threadpool(candidate.check_payload, payload)
            except Exception:
                # Headers have already been handed off; a new 503 response is no
                # longer legal. Abort instead of completing a stale 200 response.
                raise RuntimeError("candidate_authority_changed") from None
        await send(message)

    return checked_send


class _CandidateResponse(Response):
    """Recheck offline pins immediately before sending a candidate response."""

    def __init__(self, content, candidate, seasons, *, payload=None, **kwargs):
        super().__init__(content, **kwargs)
        self.candidate = candidate
        self.seasons = tuple(seasons)
        self.payload = payload
        self.headers["Cache-Control"] = "no-store"
        self.headers["X-Content-Type-Options"] = "nosniff"

    async def __call__(self, scope, receive, send):
        try:
            if self.payload is None:
                await run_in_threadpool(self.candidate.check, self.seasons)
            else:
                await run_in_threadpool(self.candidate.check_payload, self.payload)
        except Exception:
            await JSONResponse(
                {
                    "status": "unavailable",
                    "reason": "candidate_authority_changed",
                    "runtime_eligible": False,
                },
                status_code=503,
                headers={
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )(scope, receive, send)
            return
        await super().__call__(
            scope,
            receive,
            _candidate_body_send(
                send, self.candidate, payload=self.payload, seasons=self.seasons
            ),
        )


def _candidate_result(candidate, seasons, operation):
    from app.serving.contract import ServingError, canonical_json

    try:
        payload = operation()
        data = canonical_json(payload)
    except ServingError as exc:
        raise HTTPException(status_code=503, detail=exc.code) from None
    response = _CandidateResponse(
        data, candidate, seasons, payload=payload, media_type="application/json"
    )
    response.headers["X-Offline-Evidence-Kind"] = candidate.evidence_kind
    return response


def _candidate_html(title: str, payload: dict, candidate) -> str:
    scope = payload["binding"]["scope"]
    if payload["consumer"] == "player":
        profile = payload["player_profile"]
        rows = [
            [
                profile["player_id"],
                profile["total_pts"],
                profile["average_pts"],
                profile["observed_games"],
                profile["valid_games"],
                profile["missing_component_games"],
            ]
        ]
        labels = [
            "Player ID",
            "Points total",
            "Points per valid appearance",
            "Observed appearances",
            "Valid PTS appearances",
            "Missing PTS appearances",
        ]
    else:
        table = payload["tables"][0]
        rows = table["rows"]
        labels = [column["label"] for column in table["columns"]]
    visible = [i for i in range(len(labels)) if any(row[i] is not None for row in rows)]
    head = "".join(f"<th>{escape(str(labels[i]))}</th>" for i in visible)
    body = "".join(
        "<tr>"
        + "".join(
            f"<td>{escape(str(row[i])) if row[i] is not None else ''}</td>"
            for i in visible
        )
        + "</tr>"
        for row in rows
    )
    limitations = ", ".join(payload["limitations"])
    evidence = payload["semantic_evidence"]
    if "sides" in evidence:
        evidence = evidence["sides"][0]
    clocks = evidence.get("evidence_clocks", {})
    current_evidence = evidence.get("current_evidence", {})
    authority = payload["authority"]
    fields = [
        ("Snapshot", payload["binding"]["snapshot_id"]),
        ("Evidence kind", candidate.evidence_kind),
        ("Source", current_evidence.get("provider")),
        ("Source captured", clocks.get("source_captured_at")),
        ("Discovered", clocks.get("discovered_at")),
        ("Revalidated", clocks.get("revalidated_at")),
        ("Reviewed", clocks.get("reviewed_at")),
        ("Source expiry", clocks.get("hard_expiry")),
        ("Status checked", authority.get("status_checked_at")),
        ("Freshness checked", authority.get("freshness_checked_at")),
        ("Binding expires", candidate.binding_expires_at),
    ]
    qualifiers = "".join(
        f"<dt>{escape(label)}</dt><dd>{escape(str(value))}</dd>"
        for label, value in fields
        if value is not None
    )
    return (
        "<!doctype html><html lang='en'><meta charset='utf-8'><title>"
        + escape(title)
        + "</title>"
        + "<main><h1>"
        + escape(title)
        + "</h1><p>Offline PTS candidate; no runtime approval or league ranking.</p>"
        + '<p><a href="/ask">Ask or select another player or comparison</a></p>'
        + "<p>"
        + escape(
            f"{scope['season']} · {scope['phase']} · {scope['start_date']} through {scope['end_date']}"
        )
        + "</p>"
        + "<dl>"
        + qualifiers
        + "</dl>"
        + "<p>Limitations: "
        + escape(limitations)
        + "</p><table><thead><tr>"
        + head
        + "</tr></thead><tbody>"
        + body
        + "</tbody></table></main></html>"
    )


def _repo_cache_token(repo: WarehouseRepository) -> int:
    # Cache keys embed id(repo); pin the repo so CPython cannot recycle this
    # id for a different repository while keyed cache entries are still alive.
    token = id(repo)
    _repo_refs[token] = repo
    return token


def _get_cached_health(repo: WarehouseRepository) -> dict[str, Any]:
    key = _repo_cache_token(repo)
    now = time.monotonic()
    cached = _health_cache.get(key)
    if cached is not None:
        cached_at, payload = cached
        if now - cached_at < HEALTH_CACHE_TTL_SECONDS:
            return dict(payload)
    payload = repo.get_health()
    _health_cache[key] = (now, dict(payload))
    return payload


def _performance_initial_cache_key(
    repo: WarehouseRepository,
    *,
    game_date: str | None,
    game_id: str | None,
    limit: int,
) -> tuple[Any, ...]:
    return (_repo_cache_token(repo), "performance_initial", game_date, game_id, limit)


def _player_detail_cache_key(
    repo: WarehouseRepository, player_id: int
) -> tuple[Any, ...]:
    return (_repo_cache_token(repo), "player_detail", player_id)


def _store_payload_locked(key: tuple[Any, ...], payload: Any) -> None:
    # A deep copy is stored so later builder/caller mutations cannot reach the
    # cache; reads hand out the cached object directly, so handlers must treat
    # cached payloads as immutable.
    # Keys embed user-controlled query params (game_id, limit, dates), so the
    # cache must stay bounded; evict the oldest entries past the cap.
    _payload_cache[key] = (time.monotonic(), deepcopy(payload))
    while len(_payload_cache) > PAYLOAD_CACHE_MAX_ENTRIES:
        oldest_key = min(_payload_cache, key=lambda item: _payload_cache[item][0])
        _payload_cache.pop(oldest_key, None)


def _get_cached_payload(
    key: tuple[Any, ...],
    ttl_seconds: int,
    builder: Any,
    *,
    stale_ttl_seconds: int = 0,
) -> Any:
    now = time.monotonic()
    with _payload_cache_lock:
        cached = _payload_cache.get(key)
        if cached is not None:
            cached_at, payload = cached
            if now - cached_at < ttl_seconds:
                return payload
            if stale_ttl_seconds and now - cached_at < stale_ttl_seconds:
                if key not in _payload_refreshing:
                    _payload_refreshing.add(key)
                    Thread(
                        target=_refresh_cached_payload,
                        args=(key, builder),
                        daemon=True,
                    ).start()
                return payload

        building = _payload_building.get(key)
        if building is None:
            building = Event()
            _payload_building[key] = building
            should_build = True
        else:
            should_build = False

    if not should_build:
        building.wait(timeout=min(max(1, ttl_seconds), 30))
        with _payload_cache_lock:
            cached = _payload_cache.get(key)
            if cached is not None:
                return cached[1]
        return _get_cached_payload(
            key,
            ttl_seconds,
            builder,
            stale_ttl_seconds=stale_ttl_seconds,
        )

    try:
        payload = builder()
        with _payload_cache_lock:
            _store_payload_locked(key, payload)
        return payload
    finally:
        with _payload_cache_lock:
            building.set()
            _payload_building.pop(key, None)


def _refresh_cached_payload(key: tuple[Any, ...], builder: Any) -> None:
    try:
        payload = builder()
        with _payload_cache_lock:
            _store_payload_locked(key, payload)
    except Exception:
        app_logger.warning("stale payload cache refresh failed", exc_info=True)
        return
    finally:
        with _payload_cache_lock:
            _payload_refreshing.discard(key)


def _set_public_cache_header(response: Response, ttl_seconds: int) -> None:
    response.headers["Cache-Control"] = f"public, max-age={ttl_seconds}"


def _get_cached_player_detail(
    repo: WarehouseRepository, player_id: int
) -> dict[str, Any] | None:
    return _get_cached_payload(
        _player_detail_cache_key(repo, player_id),
        PLAYER_DETAIL_CACHE_TTL_SECONDS,
        lambda: repo.get_player_detail(player_id),
        stale_ttl_seconds=PLAYER_DETAIL_STALE_TTL_SECONDS,
    )


def _agent_rate_limit_key(request: Request, settings: Settings) -> str:
    return rate_limit_identity(request, settings.agent_trusted_proxy_cidrs)


def _check_agent_rate_limit(request: Request, settings: Settings) -> None:
    if not settings.openai_agent_enabled:
        return

    key = _agent_rate_limit_key(request, settings)
    limiter = get_agent_rate_limiter(settings.agent_rate_limit_redis_url)
    decision = limiter.check(
        key=key,
        per_minute=settings.agent_rate_limit_per_minute,
        per_day=settings.agent_rate_limit_daily,
    )
    if not decision.allowed:
        if decision.scope == "day":
            detail = "Ask NBA Stats daily request limit exceeded. Try again tomorrow."
        else:
            detail = "Ask NBA Stats rate limit exceeded. Try again in a minute."
        raise HTTPException(status_code=429, detail=detail)


def _request_id() -> str:
    # Client-supplied identifiers can contain private text; log a server ID only.
    return uuid4().hex


def _conversation_id(value: str | None) -> str:
    return value or f"agent-{uuid4().hex}"


def _validate_agent_question(question: str, settings: Settings) -> str:
    cleaned = question.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Question must not be blank")
    if len(cleaned) > settings.agent_question_max_chars:
        raise HTTPException(
            status_code=400,
            detail=(
                "Question is too long. "
                f"Limit is {settings.agent_question_max_chars} characters."
            ),
        )
    return cleaned


def _sse(event: str, data: dict[str, Any], *, allow_nan: bool = True) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str, allow_nan=allow_nan)}\n\n"


def _agent_terminal_bytes(terminal: dict[str, Any], *, streaming: bool) -> bytes:
    # Validate/encode on the worker before history is saved. JSON retains the
    # framework's encoder semantics; neither transport permits non-finite values.
    encoded = jsonable_encoder(terminal)
    if streaming:
        return _sse(encoded["type"], encoded, allow_nan=False).encode()
    content = (
        encoded["payload"]
        if encoded["type"] == "final"
        else {
            "detail": encoded["detail"],
            **({"code": encoded["code"]} if "code" in encoded else {}),
        }
    )
    return bytes(JSONResponse(content).body)


def _emit_agent_trace(trace: AgentTrace, *, private: bool = True) -> None:
    # A logging sink failure must not change the response or strand a lease.
    try:
        trace.emit()
    except Exception:
        pass
    if private and trace.private_capture is not None:
        trace.private_capture.finish(trace)


async def _emit_agent_trace_off_loop(trace: AgentTrace) -> None:
    try:
        await run_in_threadpool(_emit_agent_trace, trace)
    except Exception:
        # Thread exhaustion can prevent even best-effort logging after startup
        # failed. Keep the authored failure envelope and released lease intact.
        pass


def _answer_delta_chunks(answer: str, *, chunk_size: int = 120):
    text = str(answer or "")
    for index in range(0, len(text), chunk_size):
        yield text[index : index + chunk_size]


AGENT_UNAVAILABLE_DETAIL = "Ask NBA Stats is unavailable."


def _agent_unavailable_detail(payload: AgentAskRequest, settings: Settings) -> str:
    if (
        payload.provider == "openrouter"
        and settings.openai_agent_enabled
        and not settings.openrouter_api_key
    ):
        return "OpenRouter is not configured. Add OPENROUTER_API_KEY to the server environment and restart."
    return AGENT_UNAVAILABLE_DETAIL


AGENT_FAILED_DETAIL = (
    "Ask NBA Stats failed while generating an answer. Try again shortly."
)


def _fail_trace(trace: AgentTrace, exc: Exception) -> None:
    if trace.outcome not in {
        "request_timeout",
        "provider_timeout",
        "provider_failure",
        "provider_unavailable",
        "invalid_provider_output",
        "budget_exhausted",
        "invalid_plan",
        "invalid_response",
    }:
        trace.outcome = "error"
        trace.error_type = type(exc).__name__


@lru_cache(maxsize=3)
def _season_conversation_store(season: str):
    if season == DEFAULT_SEASON:
        return get_conversation_store()
    return InMemoryConversationStore()


@lru_cache(maxsize=64)
def _account_conversation_store(uid: str, season: str) -> InMemoryConversationStore:
    # Working conversation state is ephemeral. Only an explicit Save is durable.
    return InMemoryConversationStore(max_conversations=24)


def _build_stats_agent(
    settings: Settings,
    repo: WarehouseRepository,
    agent_client: Any | None,
    account_store: InMemoryConversationStore | None = None,
) -> StatsAgent:
    from app.agent.runtime_policy import get_runtime_policy

    return StatsAgent(
        settings_for_season(settings, current_season()),
        repo,
        client=agent_client,
        conversation_store=None
        if get_runtime_policy() is not None
        else account_store or _season_conversation_store(current_season()),
    )


def _prepare_agent_request(
    request: Request,
    payload: AgentAskRequest,
    settings: Settings,
) -> tuple[str, str, str, AgentTrace]:
    from app.agent.runtime_policy import get_runtime_policy

    # Cookies are shared across localhost ports. Restricted Ask services have
    # no account routes and must never resolve a session against Firebase.
    guest_only = (
        request.scope.get("offline_pts_candidate") or get_runtime_policy() is not None
    )
    uid = None if guest_only else accounts.account_uid(request)
    if not guest_only and accounts.SESSION_COOKIE in request.cookies and uid is None:
        raise HTTPException(
            401,
            "Your account session expired. Sign in again.",
            headers={"X-Ask-Account-Changed": "1", "Cache-Control": accounts.NO_STORE},
        )
    expected = request.headers.getlist("x-ask-account")
    if uid is not None:
        accounts.require_account_write(request)
    if (uid is not None or expected) and expected != [uid or "@guest"]:
        raise HTTPException(
            409,
            "Your account changed. Refresh and try again.",
            headers={"X-Ask-Account-Changed": "1", "Cache-Control": accounts.NO_STORE},
        )
    if uid is None:
        require_local_history(request, settings)
    request.state.ask_uid = uid
    request_id = _request_id()
    conversation_id = _conversation_id(payload.conversation_id)
    trace = AgentTrace(
        request_id=request_id,
        question=payload.question,
        model="unvalidated",
        conversation_id=conversation_id,
    )
    if uid is None and settings.agent_trace_enabled and is_direct_local(request):
        try:
            trace.private_capture = PrivateCapture(
                settings_for_season(settings, current_season()),
                trace,
                provider=payload.provider,
                transport="sse" if request.url.path.endswith("/stream") else "json",
                static_version=STATIC_VERSION,
                selected_player=_selected_player(payload),
            )
        except Exception:
            try:
                app_logger.warning("private_trace_init_failed")
            except Exception:
                pass
    try:
        trace.model = _selected_agent_model(payload, settings)
        question = _validate_agent_question(payload.question, settings)
        _check_agent_rate_limit(request, settings)
    except HTTPException as exc:
        trace.outcome = "error"
        trace.error_type = f"HTTP_{exc.status_code}"
        exc.headers = {**(exc.headers or {}), "X-Request-ID": request_id}
        _emit_agent_trace(trace)
        raise
    return request_id, conversation_id, question, trace


def _restore_agent_context(
    payload: AgentAskRequest,
    settings: Settings,
    conversation_id: str,
    account_store: InMemoryConversationStore | None = None,
) -> None:
    # The local history file survives server restarts; recover conversational
    # context without rerunning saved analyses or exposing history remotely.
    store = account_store or _season_conversation_store(current_season())
    if (
        account_store is None
        and payload.conversation_id
        and settings.agent_history_enabled
        and not store.get_turns(conversation_id, max_turns=1)
        and not store.get_pending_clarification(conversation_id)
    ):
        saved = read_history(
            settings_for_season(settings, current_season()).agent_history_path,
            conversation_id=conversation_id,
            limit=1,
        ).get("conversations", [])
        if saved:
            recovered_context: dict[str, Any] = {}
            for turn in saved[0]["turns"]:
                stored_payload = turn["payload"]
                if stored_payload.get("status") == "clarification_required":
                    from app.agent.overview_clarification import restored_overview_plan

                    store.set_pending_clarification(
                        conversation_id,
                        question=stored_payload.get("clarification_question")
                        or turn["question"],
                        query_plan=restored_overview_plan(stored_payload)
                        or stored_payload.get("semantic_plan"),
                        # History saved before route labels has no ask_route.
                        route=(stored_payload.get("ask_route") or {}).get("route"),
                        candidates=stored_payload.get("clarification_options"),
                        publication_id=stored_payload.get("publication_id"),
                    )
                elif successful_analysis(stored_payload):
                    next_context = analysis_context(turn["question"], stored_payload)
                    if next_context.get("availability_scope"):
                        try:
                            next_context = hydrate_availability_context(
                                next_context, settings.research_availability_path
                            )
                        except (ValueError, OSError, KeyError):
                            continue
                    if not next_context.get("players"):
                        next_context["players"] = recovered_context.get("players", [])
                    recovered_context = next_context
                    store.clear_pending_clarification(conversation_id)
                    store.append_turn(
                        conversation_id,
                        question=saved_context_question(
                            turn["question"], stored_payload
                        ),
                        answer=str(stored_payload.get("answer", "")),
                        max_turns=settings.agent_conversation_max_turns,
                        context=recovered_context,
                    )
    pending = store.get_pending_clarification(conversation_id)
    if payload.previous_context and payload.previous_context.publication_id:
        turns = store.get_turns(conversation_id, max_turns=1)
        pinned = (turns[0].context.get("publication_id") if turns else None) or (
            pending.publication_id if pending else None
        )
        if pinned and pinned != payload.previous_context.publication_id:
            raise HTTPException(
                409,
                "This conversation uses a different publication. Start a new analysis to change sources.",
            )
    previous = payload.previous_context
    if previous and previous.restore_publication_clarification:
        if not previous.publication_id or previous.question != payload.question.strip():
            raise HTTPException(
                400,
                "Saved clarification requires the original question and publication.",
            )
        same_prompt = (
            pending
            if pending
            and pending.publication_id == previous.publication_id
            and pending.question == previous.question
            else None
        )
        pending_plan = (same_prompt.query_plan or {}) if same_prompt else {}
        # Restore the prompt as pending work. Its choices will be checked against
        # the pinned source before the planner can use them.
        store.set_pending_clarification(
            conversation_id,
            question=previous.question,
            query_plan={
                "publication_retry": True,
                "choices": pending_plan.get(
                    "choices",
                    {
                        choice.mention: choice.model_dump(exclude_none=True)
                        for choice in previous.publication_identity_choices or ()
                    },
                ),
                "comparison_choices": pending_plan.get(
                    "comparison_choices", previous.publication_comparison_choices
                ),
            },
            route=same_prompt.route if same_prompt else None,
            candidates=same_prompt.candidates if same_prompt else (),
            publication_id=previous.publication_id,
        )
        return
    # Older chats exist only in browser storage. Recover bounded conversational
    # hints, never cached numbers, and never overwrite successful server state.
    if (
        payload.conversation_id
        and payload.previous_context
        and not (pending and pending.publication_id and payload.selected_player_name)
        and not any(
            turn.context
            for turn in store.get_turns(
                conversation_id, max_turns=settings.agent_conversation_max_turns
            )
        )
    ):
        context = payload.previous_context.model_dump(mode="json", exclude_none=True)
        from app.agent.award_lookup import hydrate_award_context
        from app.agent.opponent_splits import hydrate_opponent_splits_context
        from app.agent.semantics import SemanticError

        try:
            context = hydrate_award_context(context)
        except (ValueError, KeyError, SemanticError) as exc:
            raise HTTPException(
                status_code=400,
                detail="Saved award context could not be validated. Restate the award and season.",
            ) from exc
        try:
            context = hydrate_opponent_splits_context(context, current_season())
        except (ValueError, KeyError, SemanticError) as exc:
            raise HTTPException(
                status_code=400,
                detail="Saved opponent splits context could not be validated. Restate the player and scope.",
            ) from exc
        if payload.previous_context.availability_scope:
            # Preserve nullable filters when rebuilding an availability request.
            context["availability_scope"] = (
                payload.previous_context.availability_scope.model_dump(mode="json")
            )
            try:
                context = hydrate_availability_context(
                    context, settings.research_availability_path
                )
            except (ValueError, OSError, KeyError) as exc:
                raise HTTPException(
                    status_code=400,
                    detail="Saved conversation context could not be validated. Restate the player names.",
                ) from exc
        context["browser_recovered"] = True
        if not payload.selected_player_name:
            store.clear_pending_clarification(conversation_id)
        store.append_turn(
            conversation_id,
            question=context["question"],
            answer="",
            context=context,
            max_turns=settings.agent_conversation_max_turns,
        )
    # A legacy saved leaderboard may have scope but no reference identity.
    # Fill only that missing identity; keep the server's dates and metric scope.
    turns = store.get_turns(conversation_id, max_turns=1)
    if (
        turns
        and turns[0].context
        and not turns[0].context.get("players")
        and payload.previous_context
        and payload.previous_context.players
    ):
        context = {
            **turns[0].context,
            "players": [p.model_dump() for p in payload.previous_context.players],
            "browser_recovered": True,
        }
        store.append_turn(
            conversation_id,
            question=turns[0].question,
            answer=turns[0].answer,
            context=context,
            max_turns=settings.agent_conversation_max_turns,
        )


def _record_agent_history(
    settings: Settings,
    *,
    request_id: str,
    conversation_id: str,
    question: str,
    payload: dict[str, Any],
    provider: str,
    model: str,
) -> None:
    if not settings.agent_history_enabled:
        return
    append_history_turn(
        settings_for_season(settings, current_season()).agent_history_path,
        conversation_id=conversation_id,
        request_id=request_id,
        question=question,
        provider=provider,
        model=model,
        payload=payload,
    )


@app.get("/api/rankings")
def api_rankings(
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    limit: int = Query(25, ge=1, le=100),
) -> dict:
    return {"season": current_season(), "items": repo.get_rankings(limit=limit)}


@app.get("/api/players/search")
async def api_player_search(
    request: Request,
    repo: Annotated[WarehouseRepository | None, Depends(get_repository)],
    settings: Annotated[Settings, Depends(get_settings)],
    q: str = Query(min_length=1, max_length=64),
) -> Any:
    query = q.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Search query must not be blank")
    season = current_season()
    if request.scope.get("published_player_read"):
        if request.scope.get("published_player_mode") != "production":
            raise HTTPException(503, "Published player search is unavailable.")
        try:
            release = await request.app.state.publication_search(query, season)
            items = player_search_items(release, season, settings.max_search_results)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise HTTPException(
                503, "Published player search is unavailable."
            ) from None
        return JSONResponse(
            {"season": season, "query": query, "items": items},
            headers={
                "Cache-Control": "no-store",
                "X-Publication-ID": release["publication_id"],
            },
        )

    assert repo is not None
    items = await run_in_threadpool(
        repo.search_players, query, limit=settings.max_search_results
    )
    return {"season": season, "query": query, "items": items}


@app.get("/api/players/{player_id}")
def api_player_detail(
    player_id: int,
    request: Request,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    candidate: Annotated[Any | None, Depends(get_candidate_service)],
) -> Any:
    if candidate is not None:
        season = _candidate_season(request)
        if set(request.query_params) != {"season"}:
            raise HTTPException(status_code=400, detail="Unsupported candidate scope.")
        return _candidate_result(
            candidate, (season,), lambda: candidate.player(player_id, season)
        )
    assert repo is not None
    detail = _get_cached_player_detail(repo, player_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Player not found")
    result = {"season": current_season(), "item": detail}
    snapshot = _weekly_pts(request, "player", player_id)
    if snapshot is not None:
        result["weekly_pts"] = snapshot
        from fastapi.encoders import jsonable_encoder

        return _CandidateResponse(
            JSONResponse(jsonable_encoder(result)).body,
            request.app.state.weekly_pts,
            (),
            payload=snapshot,
            media_type="application/json",
        )
    return result


@app.get("/api/compare")
def api_compare(
    player_a_id: int,
    player_b_id: int,
    request: Request,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    candidate: Annotated[Any | None, Depends(get_candidate_service)],
    *,
    window: CompareWindow = Query(default="last_5"),
    focus: CompareFocus = Query(default="balanced"),
) -> Any:
    if candidate is not None:
        season = _candidate_season(request)
        if (
            window != "regular_season"
            or focus != "scoring"
            or set(request.query_params)
            != {"player_a_id", "player_b_id", "window", "focus", "season"}
        ):
            raise HTTPException(
                status_code=400,
                detail="Candidate comparisons require the explicit regular-season scoring scope.",
            )
        return _candidate_result(
            candidate,
            (season,),
            lambda: candidate.compare((player_a_id, player_b_id), season),
        )
    assert repo is not None
    if player_a_id == player_b_id:
        raise HTTPException(
            status_code=400,
            detail="Compare players must be different",
        )
    result = repo.get_compare(player_a_id, player_b_id, window=window, focus=focus)
    if window == "regular_season" and focus == "scoring":
        snapshot = _weekly_pts(request, "compare", (player_a_id, player_b_id))
        if snapshot is not None:
            result = {**result, "weekly_pts": snapshot}
            from fastapi.encoders import jsonable_encoder

            return _CandidateResponse(
                JSONResponse(jsonable_encoder(result)).body,
                request.app.state.weekly_pts,
                (),
                payload=snapshot,
                media_type="application/json",
            )
    return result


@app.get("/api/health")
def api_health(
    response: Response,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
) -> dict:
    _set_public_cache_header(response, HEALTH_CACHE_TTL_SECONDS)
    return _get_cached_health(repo)


@app.get("/", response_class=RedirectResponse)
def home() -> RedirectResponse:
    return RedirectResponse(
        url="/ask"
        if current_season() == DEFAULT_SEASON
        else f"/ask?season={current_season()}"
    )


@app.get("/players/{player_id}", response_class=HTMLResponse)
def player_shell(
    player_id: int,
    request: Request,
    candidate: Annotated[Any | None, Depends(get_candidate_service)],
) -> Response:
    if candidate is not None:
        season = _candidate_season(request)
        if set(request.query_params) != {"season"}:
            raise HTTPException(status_code=400, detail="Unsupported candidate scope.")
        try:
            value = candidate.player(player_id, season)
            page = _candidate_html("Player PTS", value, candidate)
        except Exception:
            raise HTTPException(
                status_code=503, detail="Candidate data unavailable."
            ) from None
        return _CandidateResponse(
            page, candidate, (season,), payload=value, media_type="text/html"
        )
    published = bool(request.scope.get("published_player_read"))
    publication_scope = None
    if published:
        try:
            publication_scope = PublishedPlayerScope.from_request(player_id, request)
        except ValueError:
            pass

    # No repository dependency: navigation never waits for warehouse queries.
    return templates.TemplateResponse(
        request,
        "player_shell.html",
        {
            "request": request,
            "page_title": "Player profile",
            "season": publication_scope.season
            if publication_scope
            else current_season(),
            "player_id": player_id,
            "published_profile": published,
            "publication_scope": publication_scope,
            "prefetch_profile_extras": (
                getattr(request.app.state, "production_publication_enabled", False)
                and not request.query_params
            )
            or (
                publication_scope
                and not publication_scope.game_id
                and not publication_scope.first
            ),
        },
        status_code=404 if published and publication_scope is None else 200,
        headers={"Cache-Control": "no-store"} if published else None,
    )


async def _published_player_page(
    player_id: int,
    request: Request,
) -> Response:
    from app.serving.production_application import PLAYER_TIMINGS

    status = 200
    profile = None
    headers = {"Cache-Control": "no-store"}
    try:
        scope = PublishedPlayerScope.from_request(player_id, request)
    except ValueError:
        status = 404
    else:
        read_player = getattr(request.app.state, "publication_player", None)
        try:
            if (
                read_player is None
                or request.scope.get("published_player_mode") != "production"
            ):
                raise ValueError("Published player reader unavailable")
            timings: list[str] = []
            handle = PLAYER_TIMINGS.set(timings)
            try:
                release = await read_player(
                    player_id, scope.season, scope.publication_id
                )
            finally:
                PLAYER_TIMINGS.reset(handle)
            if timings:
                headers["Server-Timing"] = ", ".join(timings)
            if request.headers.get("x-player-prefetch") == "1":
                return Response(status_code=204, headers=headers)
            profile = scope.view(release)
            headers["X-Publication-ID"] = profile["publication_id"]
        except HTTPException as exc:
            status = 404 if exc.status_code == 404 else 503
        except PublishedPlayerGameNotFound:
            status = 404
        except Exception:
            app_logger.warning("Published player release unavailable")
            status = 503
    return templates.TemplateResponse(
        request,
        "published_player.html",
        {"profile": profile},
        status_code=status,
        headers=headers,
    )


@app.get("/players/{player_id}/content", response_class=HTMLResponse)
async def player_page(
    player_id: int,
    request: Request,
    repo: Annotated[WarehouseRepository | None, Depends(get_repository)],
    candidate: Annotated[Any | None, Depends(get_candidate_service)],
) -> Response:
    if request.scope.get("published_player_read"):
        return await _published_player_page(player_id, request)
    if request.headers.get("x-player-prefetch") == "1":
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    return await run_in_threadpool(
        _standard_player_page, player_id, request, repo, candidate
    )


def _standard_player_page(
    player_id: int,
    request: Request,
    repo: WarehouseRepository | None,
    candidate: Any | None,
) -> Response:
    if candidate is not None:
        season = _candidate_season(request)
        if set(request.query_params) != {"season"}:
            raise HTTPException(status_code=400, detail="Unsupported candidate scope.")
        try:
            value = candidate.player(player_id, season)
            page = _candidate_html("Player PTS", value, candidate)
        except Exception:
            raise HTTPException(
                status_code=503, detail="Candidate data unavailable."
            ) from None
        return _CandidateResponse(
            page, candidate, (season,), payload=value, media_type="text/html"
        )
    assert repo is not None
    player_detail = _get_cached_player_detail(repo, player_id)
    if player_detail is None:
        raise HTTPException(status_code=404, detail="Player not found")
    instrument_player_view(
        route="/players/{player_id}",
        season=current_season(),
        player_detail=player_detail,
    )
    context = {
        "request": request,
        "page_title": f"{player_detail['player']['player_name']} Stats Outlook",
        "season": current_season(),
        "player_detail": player_detail,
        "fragment": True,
        "tracking_cap": TRACKING_CAP,
        "weekly_pts": _weekly_pts(request, "player", player_id),
    }
    response = templates.TemplateResponse(request, "player.html", context)
    if context["weekly_pts"] is not None:
        return _CandidateResponse(
            response.body,
            request.app.state.weekly_pts,
            (),
            payload=context["weekly_pts"],
            media_type="text/html",
        )
    return response


@app.get("/api/players/{player_id}/game-log")
def api_player_game_log(
    player_id: int,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    limit: int = Query(30, ge=1, le=82),
    start_date: date | None = Query(None),
    end_date: date | None = Query(None),
) -> dict:
    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(
            status_code=400,
            detail="start_date must be on or before end_date",
        )
    result = repo.get_player_game_log(
        player_id,
        limit=limit,
        start_date=start_date.isoformat() if start_date is not None else None,
        end_date=end_date.isoformat() if end_date is not None else None,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Player not found")
    return {"season": current_season(), "item": result}


def _build_performance_initial_payload(
    repo: WarehouseRepository,
    *,
    game_date: str | None,
    game_id: str | None,
    limit: int,
) -> dict[str, Any]:
    return repo.get_recent_performance_initial(
        game_date=game_date,
        game_id=game_id,
        limit=limit,
    )


def _prewarm_performance_flow(repo: WarehouseRepository) -> None:
    try:
        _get_cached_health(repo)
    except Exception:
        app_logger.warning("health cache prewarm failed", exc_info=True)

    try:
        _get_cached_payload(
            _performance_initial_cache_key(
                repo,
                game_date=None,
                game_id=None,
                limit=PERFORMANCE_INITIAL_DEFAULT_LIMIT,
            ),
            PERFORMANCE_CACHE_TTL_SECONDS,
            lambda: _build_performance_initial_payload(
                repo,
                game_date=None,
                game_id=None,
                limit=PERFORMANCE_INITIAL_DEFAULT_LIMIT,
            ),
            stale_ttl_seconds=PERFORMANCE_STALE_TTL_SECONDS,
        )
    except Exception:
        app_logger.warning("performance cache prewarm failed", exc_info=True)


def _start_cache_prewarm() -> None:
    from app.agent.runtime_policy import get_runtime_policy

    if get_runtime_policy() is not None:
        return
    settings = _dependency_override_value(get_settings) or get_settings()
    if not settings.performance_cache_prewarm_enabled:
        return

    repo = _dependency_override_value(get_repository)
    if repo is None:
        repo = _cached_repository(settings)

    Thread(target=_prewarm_performance_flow, args=(repo,), daemon=True).start()


@app.get("/api/performance/initial")
def api_performance_initial(
    response: Response,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    game_date: date | None = Query(None),
    game_id: str | None = Query(default=None, min_length=1, max_length=32),
    limit: int = Query(240, ge=1, le=500),
) -> dict:
    _set_public_cache_header(response, 60)
    game_date_value = game_date.isoformat() if game_date is not None else None
    return _get_cached_payload(
        _performance_initial_cache_key(
            repo,
            game_date=game_date_value,
            game_id=game_id,
            limit=limit,
        ),
        PERFORMANCE_CACHE_TTL_SECONDS,
        lambda: _build_performance_initial_payload(
            repo,
            game_date=game_date_value,
            game_id=game_id,
            limit=limit,
        ),
        stale_ttl_seconds=PERFORMANCE_STALE_TTL_SECONDS,
    )


@app.get("/api/performance/dates")
def api_performance_dates(
    response: Response,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
) -> dict:
    _set_public_cache_header(response, 60)
    return _get_cached_payload(
        (_repo_cache_token(repo), "performance_dates"),
        PERFORMANCE_CACHE_TTL_SECONDS,
        lambda: {
            "season": current_season(),
            "items": repo.get_recent_performance_dates(),
        },
        stale_ttl_seconds=PERFORMANCE_STALE_TTL_SECONDS,
    )


@app.get("/api/performance/games")
def api_performance_games(
    response: Response,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    game_date: date | None = Query(None),
) -> dict:
    _set_public_cache_header(response, 60)
    game_date_value = game_date.isoformat() if game_date is not None else None
    return _get_cached_payload(
        (_repo_cache_token(repo), "performance_games", game_date_value),
        PERFORMANCE_CACHE_TTL_SECONDS,
        lambda: {
            "season": current_season(),
            "game_date": game_date_value,
            "items": repo.get_recent_performance_games(game_date=game_date_value),
        },
        stale_ttl_seconds=PERFORMANCE_STALE_TTL_SECONDS,
    )


@app.get("/api/performance/players")
def api_performance_players(
    response: Response,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    game_date: date = Query(...),
    game_id: str | None = Query(default=None, min_length=1, max_length=32),
    limit: int = Query(240, ge=1, le=500),
) -> dict:
    _set_public_cache_header(response, 60)
    game_date_value = game_date.isoformat()
    return _get_cached_payload(
        (
            _repo_cache_token(repo),
            "performance_players",
            game_date_value,
            game_id,
            limit,
        ),
        PERFORMANCE_CACHE_TTL_SECONDS,
        lambda: {
            "season": current_season(),
            "game_date": game_date_value,
            "game_id": game_id,
            "items": repo.get_recent_performance_players(
                game_date=game_date_value,
                game_id=game_id,
                limit=limit,
            ),
        },
        stale_ttl_seconds=PERFORMANCE_STALE_TTL_SECONDS,
    )


@app.get("/api/performance/players/{player_id}")
def api_performance_player_detail(
    player_id: int,
    response: Response,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    game_id: str = Query(..., min_length=1, max_length=32),
) -> dict:
    _set_public_cache_header(response, 60)
    item = _get_cached_payload(
        (_repo_cache_token(repo), "performance_player_detail", player_id, game_id),
        PERFORMANCE_CACHE_TTL_SECONDS,
        lambda: repo.get_recent_performance_player(player_id, game_id=game_id),
        stale_ttl_seconds=PERFORMANCE_STALE_TTL_SECONDS,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Performance row not found")
    return {"season": current_season(), "item": item}


class _AgentStreamingResponse(StreamingResponse):
    """Detach even when ASGI send fails while the generator is suspended."""

    def __init__(self, content, delivery: Delivery, **kwargs):
        super().__init__(content, **kwargs)
        self.delivery = delivery

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.delivery.detach()
            await self.body_iterator.aclose()


class _AgentJSONResponse(Response):
    def __init__(
        self,
        content: bytes,
        delivery: Delivery,
        *,
        candidate=None,
        seasons=(),
        **kwargs,
    ):
        super().__init__(content, media_type="application/json", **kwargs)
        self.delivery = delivery
        self.candidate = candidate
        self.seasons = seasons

    async def __call__(self, scope, receive, send):
        try:
            if self.candidate is not None and self.status_code == 200:
                try:
                    payload = json.loads(self.body)
                    await run_in_threadpool(self.candidate.check_payload, payload)
                except Exception:
                    await JSONResponse(
                        {
                            "status": "unavailable",
                            "reason": "candidate_authority_changed",
                            "runtime_eligible": False,
                        },
                        status_code=503,
                        headers={
                            "Cache-Control": "no-store",
                            "X-Content-Type-Options": "nosniff",
                        },
                    )(scope, receive, send)
                    return
                send = _candidate_body_send(send, self.candidate, payload=payload)
            await super().__call__(scope, receive, send)
        finally:
            self.delivery.detach()


def _require_candidate_ask(payload: AgentAskRequest, candidate):
    if candidate is not None and any(
        value is not None
        for value in (
            payload.previous_context,
            payload.selected_player_id,
            payload.selected_player_name,
            payload.provider,
            payload.model,
        )
    ):
        raise HTTPException(
            status_code=400,
            detail="Candidate mode does not support follow-ups or model selection.",
        )


def _candidate_answer_seasons(wire: bytes):
    payload = json.loads(wire)
    members = payload["candidate_evidence"]
    if type(members) is not list or len(members) not in (1, 2):
        raise ValueError("invalid candidate evidence")
    return tuple(member["binding"]["scope"]["season"] for member in members)


async def _start_agent_execution(
    request, payload, repo, settings, agent_client, *, streaming, candidate=None
):
    from app.agent.runtime_policy import (
        CURRENT_ADMISSION,
        get_runtime_policy,
    )

    runtime = get_runtime_policy()
    if runtime is None:
        return await _execute_admitted_agent(
            request,
            payload,
            repo,
            settings,
            agent_client,
            streaming=streaming,
            candidate=candidate,
        )
    admitted = CURRENT_ADMISSION.get()
    if admitted is None or admitted.policy is not runtime:
        raise HTTPException(status_code=403, detail="Request denied by runtime policy.")
    token = CURRENT_ADMISSION.set(admitted)
    try:
        return await _execute_admitted_agent(
            request,
            payload,
            repo,
            settings,
            agent_client,
            streaming=streaming,
            candidate=candidate,
        )
    except BaseException:
        if admitted is not None:
            admitted.cancelled.set()
            admitted.finish("admission_error")
        raise
    finally:
        CURRENT_ADMISSION.reset(token)


async def _execute_admitted_agent(
    request: Request,
    payload: AgentAskRequest,
    repo: WarehouseRepository,
    settings: Settings,
    agent_client: Any | None,
    *,
    streaming: bool,
    candidate=None,
) -> tuple[str, str, Delivery]:
    # The configured rate limiter can perform synchronous Redis I/O. Preserve
    # the season context while keeping that I/O off the event loop.
    request_id, conversation_id, question, trace = await run_in_threadpool(
        _prepare_agent_request, request, payload, settings
    )
    limit = settings.agent_max_concurrent_requests
    if limit is None:
        limit = int(current_default_thread_limiter().total_tokens)
    trace.capacity["concurrency_limit"] = limit
    uid = request.state.ask_uid
    # A tagged tuple cannot collide with a guest's string conversation ID.
    admission_key = (uid, conversation_id) if uid is not None else conversation_id
    try:
        lease = admission.acquire(current_season(), admission_key, limit)
    except CapacityExceeded as exc:
        trace.outcome = trace.error_type = exc.code
        await _emit_agent_trace_off_loop(trace)
        detail = (
            "This conversation already has a request in progress. Wait for it to finish."
            if exc.code == "conversation_busy"
            else "Ask NBA Stats is busy. Try again after an active request finishes."
        )
        raise HTTPException(
            status_code=409 if exc.code == "conversation_busy" else 503,
            detail=detail,
            headers={"X-Request-ID": request_id},
        ) from exc
    trace.capacity["active_at_admission"] = lease.active
    try:
        from app.agent.runtime_policy import CURRENT_ADMISSION

        runtime_admission = CURRENT_ADMISSION.get()

        def detach():
            if runtime_admission is not None:
                runtime_admission.cancelled.set()
            lease.complete(delivery=True)

        delivery = Delivery(
            max_bytes=settings.agent_stream_buffer_bytes,
            max_events=settings.agent_stream_buffer_events,
            on_detach=detach,
        )
        request_context = copy_context()

        def progress(event: dict[str, Any]) -> None:
            delivery.put(_sse(str(event.get("type") or "progress"), event).encode())

        def worker() -> None:
            status = 502
            terminal = {
                "type": "error",
                "detail": AGENT_FAILED_DETAIL,
                "request_id": request_id,
            }
            wire = b""
            try:
                # Restore only after admission; rejected work cannot alter state.
                from app.agent.runtime_policy import get_runtime_policy

                account_store = (
                    _account_conversation_store(uid, current_season()) if uid else None
                )
                if candidate is None and get_runtime_policy() is None:
                    _restore_agent_context(
                        payload, settings, conversation_id, account_store
                    )
                if trace.private_capture is not None:
                    trace.private_capture.context(
                        _season_conversation_store(current_season()), conversation_id
                    )
                agent = (
                    _build_stats_agent(settings, repo, agent_client, account_store)
                    if candidate is None
                    else None
                )
                from app.agent.overview_tracking import (
                    overview_events,
                    requested_capabilities,
                )

                try:
                    trace.overview_tracking.extend(requested_capabilities(question))
                except Exception:
                    app_logger.warning("overview request tracking failed")
                if candidate is not None:
                    answer = candidate.ask(question, settings)
                else:
                    with account_usage_scope(uid, request_id):
                        answer = cast(StatsAgent, agent).answer(
                            question,
                            conversation_id=conversation_id,
                            trace=trace,
                            progress_callback=progress if streaming else None,
                            selected_player=_selected_player(payload),
                            provider=payload.provider,
                            model=payload.model,
                        )
                if trace.private_capture is not None:
                    trace.private_capture.answer(answer)
                answer["request_id"] = request_id
                if candidate is None:
                    answer["season"] = current_season()
                try:
                    trace.overview_tracking.extend(overview_events(answer))
                except Exception:
                    # Best-effort private telemetry cannot break answer delivery.
                    app_logger.warning("overview tracking collection failed")
                answer_streamed = answer.pop("answer_streamed", False)
                if streaming and not answer_streamed and candidate is None:
                    for chunk in _answer_delta_chunks(str(answer.get("answer") or "")):
                        if chunk:
                            progress({"type": "answer_delta", "delta": chunk})
                terminal = {"type": "final", "payload": answer}
                wire = _agent_terminal_bytes(terminal, streaming=streaming)
                if candidate is None and uid is None:
                    _record_agent_history(
                        settings,
                        request_id=request_id,
                        conversation_id=conversation_id,
                        question=question,
                        payload=answer,
                        provider=_selected_agent_provider(payload),
                        model=trace.model,
                    )
                status = 200
            except AgentDisabledError as exc:
                _fail_trace(trace, exc)
                agent_logger.warning("agent disabled: %s", type(exc).__name__)
                status = 503
                terminal = {
                    "type": "error",
                    "detail": _agent_unavailable_detail(payload, settings),
                    "request_id": request_id,
                }
            except ServingError as exc:
                trace.outcome = "error"
                trace.error_type = "candidate_unavailable"
                status = 503
                terminal = {
                    "type": "error",
                    "detail": "The offline PTS candidate could not answer this request.",
                    "code": exc.code,
                    "request_id": request_id,
                }
            except HTTPException as exc:
                trace.outcome = "error"
                trace.error_type = f"HTTP_{exc.status_code}"
                status = exc.status_code
                terminal = {
                    "type": "error",
                    "detail": exc.detail,
                    "request_id": request_id,
                }
            except Exception as exc:
                _fail_trace(trace, exc)
                status = 502
                terminal = {
                    "type": "error",
                    "detail": AGENT_FAILED_DETAIL,
                    "request_id": request_id,
                }
                if (
                    isinstance(exc, ExecutionFailure)
                    and exc.code == "provider_unavailable"
                ):
                    terminal.update(
                        code="provider_unavailable",
                        detail="The selected model provider is unavailable. Choose another model provider.",
                    )
                    agent_logger.warning("selected model provider unavailable")
                else:
                    agent_logger.error("agent execution failed: %s", type(exc).__name__)
            finally:
                try:
                    trace.capacity.update(delivery.metrics())
                    if runtime_admission is not None:
                        try:
                            runtime_admission.finish(
                                "cancelled"
                                if runtime_admission.cancelled.is_set()
                                else "success"
                                if status == 200
                                else "error"
                            )
                        except Exception:
                            status = 502
                            terminal = {
                                "type": "error",
                                "detail": AGENT_FAILED_DETAIL,
                                "request_id": request_id,
                            }
                            wire = b""
                    # Error envelopes are authored locally and always serializable.
                    if status != 200 or not wire:
                        wire = _agent_terminal_bytes(terminal, streaming=streaming)
                    # Normal telemetry remains inside worker admission.
                    _emit_agent_trace(trace, private=False)
                finally:
                    lease.complete(worker=True)
                    # Publish only after worker ownership ends, so a returned
                    # result cannot race logging on an immediate follow-up.
                    # Delivery still owns the slot until its ASGI send closes.
                    delivery.finish(wire, status)
                # Only private persistence may outlive admission; globally bounded.
                if trace.private_capture is not None:
                    trace.private_capture.finish(trace)

        Thread(target=request_context.run, args=(worker,), daemon=True).start()
        if runtime_admission is not None:
            runtime_admission.worker_started = True
    except BaseException as exc:
        lease.release()
        if not isinstance(exc, Exception):
            raise
        trace.outcome = trace.error_type = "worker_start_failure"
        await _emit_agent_trace_off_loop(trace)
        raise HTTPException(
            status_code=503,
            detail=AGENT_UNAVAILABLE_DETAIL,
            headers={"X-Request-ID": request_id},
        ) from None
    return request_id, conversation_id, delivery


@app.post("/api/agent/ask")
async def api_agent_ask(
    request: Request,
    payload: AgentAskRequest,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    settings: Annotated[Settings, Depends(get_settings)],
    agent_client: Annotated[Any | None, Depends(get_agent_client)],
    candidate: Annotated[Any | None, Depends(get_candidate_service)],
) -> Response:
    if candidate is not None and request.query_params:
        raise HTTPException(
            status_code=400, detail="Candidate scope must be stated in the question."
        )
    _require_candidate_ask(payload, candidate)
    request_id, _, delivery = await _start_agent_execution(
        request,
        payload,
        repo,
        settings,
        agent_client,
        streaming=False,
        candidate=candidate,
    )
    response_owns_delivery = False
    try:
        result = await delivery.next()
        assert result is not None
        wire, status = result
        seasons = (
            _candidate_answer_seasons(wire)
            if candidate is not None and status == 200
            else ()
        )
        result_response = _AgentJSONResponse(
            wire,
            delivery,
            status_code=status,
            headers={
                "X-Request-ID": request_id,
                **({"Cache-Control": "no-store"} if candidate is not None else {}),
                **(
                    {"X-Ask-Private": "1", "Cache-Control": accounts.NO_STORE}
                    if request.state.ask_uid
                    else {}
                ),
            },
            candidate=candidate,
            seasons=seasons,
        )
        response_owns_delivery = True
        return result_response
    finally:
        if not response_owns_delivery:
            delivery.detach()


@app.post("/api/agent/ask/stream")
async def api_agent_ask_stream(
    request: Request,
    payload: AgentAskRequest,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    settings: Annotated[Settings, Depends(get_settings)],
    agent_client: Annotated[Any | None, Depends(get_agent_client)],
    candidate: Annotated[Any | None, Depends(get_candidate_service)],
) -> StreamingResponse:
    if candidate is not None and request.query_params:
        raise HTTPException(
            status_code=400, detail="Candidate scope must be stated in the question."
        )
    _require_candidate_ask(payload, candidate)
    request_id, conversation_id, delivery = await _start_agent_execution(
        request,
        payload,
        repo,
        settings,
        agent_client,
        streaming=True,
        candidate=candidate,
    )

    async def event_stream():
        try:
            yield _sse(
                "meta", {"request_id": request_id, "conversation_id": conversation_id}
            )
            while (result := await delivery.next()) is not None:
                wire, status = result
                if candidate is not None and status == 200:
                    try:
                        terminal = json.loads(wire.decode().split("data: ", 1)[1])
                        _candidate_answer_seasons(
                            json.dumps(terminal["payload"]).encode()
                        )
                        await run_in_threadpool(
                            candidate.check_payload, terminal["payload"]
                        )
                    except Exception:
                        yield _sse(
                            "error",
                            {
                                "type": "error",
                                "detail": "Candidate authority changed.",
                                "code": "candidate_authority_changed",
                            },
                        ).encode()
                        break
                yield wire
        finally:
            delivery.detach()

    return _AgentStreamingResponse(
        event_stream(),
        delivery,
        media_type="text/event-stream",
        headers={
            "X-Request-ID": request_id,
            **({"Cache-Control": "no-store"} if candidate is not None else {}),
            **(
                {"X-Ask-Private": "1", "Cache-Control": accounts.NO_STORE}
                if request.state.ask_uid
                else {}
            ),
        },
    )


@app.get("/api/agent/history")
def api_agent_history(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    q: str = Query(default="", max_length=500),
    conversation_id: str | None = Query(default=None, max_length=200),
) -> dict:
    if accounts.SESSION_COOKIE in request.cookies:
        raise HTTPException(403, "Account chats use Saved.")
    require_local_history(request, settings)
    if not settings.agent_history_enabled:
        return {"conversations": []}
    return read_history(
        settings_for_season(settings, current_season()).agent_history_path,
        limit=limit,
        offset=offset,
        query=q,
        conversation_id=conversation_id,
    )


@app.delete("/api/agent/history")
def api_agent_history_clear(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict:
    if accounts.SESSION_COOKIE in request.cookies:
        raise HTTPException(403, "Account chats use Saved.")
    require_local_history(request, settings)
    if settings.agent_history_enabled:
        clear_history(
            settings_for_season(settings, current_season()).agent_history_path
        )
    return {"status": "ok"}


@app.get("/ask", response_class=HTMLResponse)
def ask_page(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    candidate: Annotated[Any | None, Depends(get_candidate_service)],
) -> Response:
    if candidate is not None:
        if request.query_params:
            raise HTTPException(
                status_code=400,
                detail="Candidate scope must be stated in the question.",
            )
        page = templates.get_template("pts_candidate.html").render(
            request=request,
            jobs_monitor=getattr(request.app.state, "jobs_monitor_enabled", False),
        )
        return _CandidateResponse(page, candidate, (), media_type="text/html")
    context = {
        "request": request,
        "page_title": "Ask NBA Stats",
        "season": current_season(),
        "production_publication_enabled": getattr(
            request.app.state, "production_publication_enabled", False
        ),
        "tracking_cap": TRACKING_CAP,
        "workspaces_enabled": workspaces.enabled(),
        "durable_workspaces": workspaces.workspace_db.configured(),
        "ask_claim_enforcement": settings.ask_claim_enforcement,
        "ask_local_espn_dev": settings.ask_local_espn_dev,
        "agent_enabled": settings.openai_agent_enabled,
        "agent_configured": bool(
            settings.openai_api_key
            or settings.anthropic_api_key
            or settings.openrouter_api_key
        ),
        # Choosing a provider/model is a developer control: show it only to
        # someone running the app on this machine, not to proxied visitors.
        "show_model_settings": is_direct_local(request),
        "server_history": settings.agent_history_enabled,
        "agent_model_options": AGENT_MODEL_OPTIONS,
        "agent_default_models": {
            "openai": settings.openai_agent_model,
            "claude": settings.anthropic_agent_model,
            "openrouter": settings.openrouter_agent_model,
        },
    }
    return templates.TemplateResponse(request, "ask.html", context)


@app.get("/weekly-pts", response_class=HTMLResponse)
def weekly_pts_page(request: Request) -> HTMLResponse:
    if getattr(request.app.state, "weekly_pts", None) is None:
        raise HTTPException(status_code=404, detail="Not Found")
    context = {
        "request": request,
        "page_title": "Weekly PTS snapshot",
        "season": current_season(),
        "weekly_pts_enabled": True,
        "jobs_monitor_enabled": getattr(
            request.app.state, "jobs_monitor_enabled", False
        ),
        "production_publication_enabled": getattr(
            request.app.state, "production_publication_enabled", False
        ),
    }
    return templates.TemplateResponse(request, "weekly_pts.html", context)


def _retired_page_redirect(request: Request) -> RedirectResponse:
    """Performance and Trending were folded into the Ask homepage highlight."""
    query = request.url.query
    return RedirectResponse(
        url="/ask" + (f"?{query}" if query else ""), status_code=307
    )


@app.get("/visualize", response_class=RedirectResponse)
def visualize_page(request: Request) -> RedirectResponse:
    return _retired_page_redirect(request)


@app.get("/performance", response_class=HTMLResponse)
def performance_page(
    request: Request,
) -> Response:
    # The verified-publication workflow keeps its Performance view; the public
    # app retired the page in favor of the Ask "This week" highlight.
    if not getattr(request.app.state, "production_publication_enabled", False):
        return _retired_page_redirect(request)
    context = {
        "request": request,
        "page_title": "Performance",
        "season": current_season(),
        "tracking_cap": TRACKING_CAP,
        "production_publication_enabled": getattr(
            request.app.state, "production_publication_enabled", False
        ),
    }
    return templates.TemplateResponse(request, "performance.html", context)


@app.get("/what-changed", response_class=RedirectResponse)
def what_changed_page(request: Request) -> RedirectResponse:
    return _retired_page_redirect(request)


@app.get("/api/what-changed")
def api_what_changed(
    response: Response,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    period: ComparisonPeriod = "four_games",
    season_type: SeasonPhase = "Regular Season",
    as_of: date | None = None,
) -> dict[str, Any]:
    cutoff = as_of.isoformat() if as_of else None
    try:
        payload = _get_cached_payload(
            (_repo_cache_token(repo), "what_changed", period, season_type, cutoff),
            900,
            lambda: repo.get_what_changed(
                period=period, season_type=season_type, as_of=cutoff
            ),
        )
    except WhatChangedUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Trending data is temporarily unavailable. Try again later.",
        ) from exc
    _set_public_cache_header(response, 60)
    return payload


@app.get("/api/ask/highlights")
def api_ask_highlights(
    response: Response,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
) -> dict:
    """Compact "This week" strip for the Ask homepage.

    Each source is optional: a failure in one leaves the other's cards.
    """
    from app.ask_highlights import build_ask_highlights

    token = _repo_cache_token(repo)
    trending: dict[str, Any] | None = None
    reader = (
        getattr(repo, "ask_publication_source", None)
        if current_season() == DEFAULT_SEASON
        else None
    )
    try:
        published = reader(None) if reader else None
        if published is not None:
            from app.what_changed import build_what_changed

            if (
                published.season != current_season()
                or published.phase != "Regular Season"
                or not published.evidence.complete
                or not published.evidence.cohort_complete
            ):
                raise WhatChangedUnavailable(
                    "Complete regular-season publication required"
                )
            trending = _get_cached_payload(
                (token, "published_highlights", published.publication_id),
                900,
                lambda: build_what_changed(list(published.evidence.rows), None),
            )
        else:
            # Same key and arguments as /api/what-changed, so the homepage shares
            # that server-side cache instead of rebuilding the league payload.
            trending = _get_cached_payload(
                (token, "what_changed", "four_games", "Regular Season", None),
                900,
                lambda: repo.get_what_changed(
                    period="four_games", season_type="Regular Season", as_of=None
                ),
            )
    except Exception:  # noqa: BLE001 - optional homepage highlight
        app_logger.warning("Ask highlights: trending source unavailable", exc_info=True)
    role_shift: dict[str, Any] | None = None
    try:
        shifts = _get_cached_payload(
            (token, "similarity_role_shifts", 1),
            900,
            lambda: repo.get_similarity_role_shifts(limit=1),
        )
        role_shift = shifts[0] if shifts else None
    except Exception:  # noqa: BLE001 - optional homepage highlight
        app_logger.warning(
            "Ask highlights: role-change source unavailable", exc_info=True
        )
    if reader:
        response.headers["Cache-Control"] = "no-store"
    else:
        _set_public_cache_header(response, 300)
    return build_ask_highlights(trending, role_shift)


@app.get("/api/players/{player_id}/bio")
def api_player_bio(
    player_id: int,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
) -> dict:
    from app.agent.source_policy import get_source_policy

    if get_source_policy(getattr(repo, "source_policy", None)) is None:
        preloaded = getattr(repo, "preloaded_player_bio", None)
        if preloaded is not None and (bio := preloaded(player_id)) is not None:
            return bio
        bio = _get_cached_payload(
            (_repo_cache_token(repo), "player_bio", player_id),
            PLAYER_DETAIL_CACHE_TTL_SECONDS,
            lambda: repo.get_player_bio(player_id),
        )
    else:
        bio = repo.get_player_bio(player_id)
    if bio is None:
        raise HTTPException(status_code=404, detail="Player biography unavailable.")
    return bio


@app.get("/api/similarity-map")
def api_similarity_map(
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
) -> dict:
    return repo.get_similarity_map()


@app.get("/api/players/{player_id}/matches")
def api_profile_matches(
    player_id: int, repo: Annotated[WarehouseRepository, Depends(get_repository)]
) -> dict:
    return repo.get_profile_matches(player_id)


@app.get("/api/similarity-map/neighbors/{player_id}")
def api_similarity_map_neighbors(
    player_id: int,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    limit: int = Query(default=8, ge=1, le=15),
) -> dict:
    return repo.get_similarity_neighbors(player_id, limit=limit)


@app.get("/api/similarity-map/orbit/{player_id}")
def api_similarity_map_orbit(
    player_id: int,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    lens: Literal["overall", "scoring", "creation", "interior", "size"] = "overall",
    limit: int = Query(default=18, ge=1, le=30),
) -> dict:
    return repo.get_similarity_orbit(player_id, lens=lens, limit=limit)


@app.get("/similarity-methodology", response_class=HTMLResponse)
def similarity_methodology_page(request: Request) -> HTMLResponse:
    from app.repository._constants import (
        SIMILARITY_FAMILY_LABELS,
        SIMILARITY_FAMILY_WEIGHTS,
        SIMILARITY_FEATURE_FAMILIES,
        SIMILARITY_LENS_LABELS,
        SIMILARITY_LENSES,
        SIMILARITY_TRAIT_LABELS,
    )

    families = [
        {
            "family": family,
            "label": label,
            "weight": SIMILARITY_FAMILY_WEIGHTS[family],
            "features": [
                {"name": name, "label": SIMILARITY_TRAIT_LABELS.get(name, name)}
                for name, owner in SIMILARITY_FEATURE_FAMILIES.items()
                if owner == family
            ],
        }
        for family, label in SIMILARITY_FAMILY_LABELS.items()
    ]
    return templates.TemplateResponse(
        request,
        "similarity_methodology.html",
        {
            "request": request,
            "season": current_season(),
            "page_title": "Player Comps — Methodology",
            "similarity_features": list(SIMILARITY_FEATURE_FAMILIES),
            "similarity_families": families,
            "similarity_lenses": [
                {
                    "label": SIMILARITY_LENS_LABELS[key],
                    "families": [SIMILARITY_FAMILY_LABELS[item] for item in value],
                }
                for key, value in SIMILARITY_LENSES.items()
            ],
        },
    )


@app.get("/comps", response_class=HTMLResponse)
def comps_page(
    request: Request,
) -> HTMLResponse:
    context = {
        "request": request,
        "page_title": "Player Comps",
        "season": current_season(),
    }
    return templates.TemplateResponse(request, "similarity_map.html", context)


@app.get("/similarity-map", response_class=RedirectResponse)
def similarity_map_page(request: Request) -> RedirectResponse:
    query = request.url.query
    return RedirectResponse(
        url="/comps" + (f"?{query}" if query else ""), status_code=307
    )


@app.get("/compare", response_class=HTMLResponse)
def compare_page(
    request: Request,
    repo: Annotated[WarehouseRepository, Depends(get_repository)],
    candidate: Annotated[Any | None, Depends(get_candidate_service)],
    player_a_id: int | None = None,
    player_b_id: int | None = None,
    window: CompareWindow = Query(default="last_5"),
    focus: CompareFocus = Query(default="balanced"),
) -> Response:
    if candidate is not None:
        season = _candidate_season(request)
        if (
            window != "regular_season"
            or focus != "scoring"
            or player_a_id is None
            or player_b_id is None
            or set(request.query_params)
            != {"player_a_id", "player_b_id", "window", "focus", "season"}
        ):
            raise HTTPException(
                status_code=400,
                detail="Candidate comparisons require two players and explicit regular-season scoring scope.",
            )
        try:
            value = candidate.compare((player_a_id, player_b_id), season)
            page = _candidate_html("PTS comparison", value, candidate)
        except Exception:
            raise HTTPException(
                status_code=503, detail="Candidate data unavailable."
            ) from None
        return _CandidateResponse(
            page, candidate, (season,), payload=value, media_type="text/html"
        )
    assert repo is not None
    compare_error: str | None = None
    comparison: dict | None = None
    health = repo.get_health()
    player_a_detail = (
        repo.get_player_detail(player_a_id) if player_a_id is not None else None
    )
    if player_a_id is not None and player_a_detail is None:
        raise HTTPException(status_code=404, detail="Player not found")
    if player_a_id is not None and player_b_id is not None:
        if player_a_id == player_b_id:
            compare_error = "Compare players must be different."
        else:
            comparison = repo.get_compare(
                player_a_id,
                player_b_id,
                window=window,
                focus=focus,
            )
    instrument_compare_view(
        route="/compare",
        season=current_season(),
        health=health,
        comparison=comparison,
    )
    context = {
        "request": request,
        "page_title": "Player Compare",
        "season": current_season(),
        "health": health,
        "player_a_detail": player_a_detail,
        "player_a_id": player_a_id,
        "player_b_id": player_b_id,
        "comparison": comparison,
        "compare_error": compare_error,
        "window": window,
        "window_label": next(
            option["label"]
            for option in get_compare_window_options()
            if option["key"] == window
        ),
        "focus": focus,
        "focus_label": next(
            option["label"]
            for option in get_compare_focus_options()
            if option["key"] == focus
        ),
        "compare_window_options": get_compare_window_options(),
        "compare_focus_options": get_compare_focus_options(),
        "tracking_cap": TRACKING_CAP,
        "production_publication_enabled": getattr(
            request.app.state, "production_publication_enabled", False
        ),
        "weekly_pts": (
            _weekly_pts(request, "compare", (player_a_id, player_b_id))
            if player_a_id is not None
            and player_b_id is not None
            and player_a_id != player_b_id
            and window == "regular_season"
            and focus == "scoring"
            else None
        ),
    }
    response = templates.TemplateResponse(request, "compare.html", context)
    if context["weekly_pts"] is not None:
        return _CandidateResponse(
            response.body,
            request.app.state.weekly_pts,
            (),
            payload=context["weekly_pts"],
            media_type="text/html",
        )
    return response


@app.get("/players", response_class=HTMLResponse)
@app.get("/research", response_class=HTMLResponse)
def research_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "research.html",
        {
            "request": request,
            "page_title": "Players",
            "season": current_season(),
            "published_player_search": bool(request.scope.get("published_player_read")),
        },
    )


@app.get("/api/research/players")
def research_players(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> dict:
    from app.agent.semantic_serving import source_players
    from app.agent.semantics import SemanticError

    _check_research_rate_limit(request, settings)
    try:
        repo = (
            None if settings.research_snapshot_path else _warehouse_repository(settings)
        )
        evidence, used = available_research(
            settings,
            repo,
            current_season(),
            fallback="season" not in request.query_params,
            loader=load_research_evidence,
        )
        result = {"players": source_players(evidence), "season": used}
        if used != current_season():
            from app.agent.semantic_serving import fallback_notice

            result["season_fallback"] = {"requested": current_season(), "used": used}
            result["notice"] = fallback_notice(current_season(), used)
        return result
    except SemanticError as exc:
        if exc.code == "unsupported_coverage":
            return {
                "players": [],
                "season": current_season(),
                "status": exc.code,
                "notice": str(exc),
            }
        raise HTTPException(503, "Research source is unavailable") from exc
    except Exception as exc:
        raise HTTPException(503, "Research source is unavailable") from exc


@app.post("/api/research/breakdown")
def research_breakdown(
    payload: ResearchQuery,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict:
    from app.agent.semantics import SemanticError

    if "season" in payload.model_fields_set and payload.season != current_season():
        raise HTTPException(400, "Request body and selected season disagree")
    _check_research_rate_limit(request, settings)
    try:
        repo = (
            None if settings.research_snapshot_path else _warehouse_repository(settings)
        )
        evidence, used = available_research(
            settings,
            repo,
            current_season(),
            loader=load_research_evidence,
            player_ids=payload.player_ids,
            phase=payload.phase,
            fallback=(
                "season" not in payload.model_fields_set
                and "season" not in request.query_params
                and not payload.start
                and not payload.end
            ),
        )
        result = breakdown(
            evidence,
            payload.model_copy(update={"season": used}),
            load_context(settings.research_context_path),
        )
        if used != current_season():
            from app.agent.semantic_serving import fallback_notice

            result["season_fallback"] = {"requested": current_season(), "used": used}
            result["notice"] = fallback_notice(current_season(), used)
        return result
    except SemanticError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, "Research evidence is unavailable or invalid") from exc


@app.get("/api/research/studies")
def research_studies(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> dict:
    _check_research_rate_limit(request, settings)
    try:
        return {"studies": research_catalog(settings.research_studies_path)}
    except Exception as exc:
        raise HTTPException(
            503, "Reviewed study catalog is unavailable or invalid"
        ) from exc


def _check_research_rate_limit(request: Request, settings: Settings) -> None:
    decision = get_agent_rate_limiter(settings.agent_rate_limit_redis_url).check(
        key="research:" + _agent_rate_limit_key(request, settings),
        per_minute=60,
        per_day=0,
    )
    if not decision.allowed:
        raise HTTPException(
            429, "Research request limit exceeded. Try again in a minute."
        )


@app.post("/api/agent/claim-observations")
async def claim_observations(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> dict:
    from app.agent.claim_rollout import ingest

    return await ingest(request, settings.ask_claim_enforcement)


@app.get("/api/analytics/metrics")
def analytics_metrics(q: str = ""):
    from app.agent.analytics import dictionary

    return {"metrics": dictionary(q)}


_ANALYTICS_ARCHIVES: OrderedDict[tuple, tuple[float, Any, Any]] = OrderedDict()
_ANALYTICS_ARCHIVES_LOCK = Lock()


def _analytics_snapshot_identity(path: str) -> tuple[int, ...]:
    info = os.stat(path)
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _analytics_archive_evidence(settings: Settings, repo: Any, season: str) -> Any:
    """Reuse snapshot decoding and warehouse capture validation for plain archives.

    The query still validates its selected evidence. A rich serving reference
    controls both publication selection and expiry, including when it currently
    routes to ordinary facts. Only the serving layer may cache that decision.
    """
    ttl = settings.agent_cache_ttl_seconds
    path = settings.research_snapshot_path
    if path:
        identity = _analytics_snapshot_identity(path)
        anchor: Any = None
        key: tuple = ("snapshot", path, identity, season)
    else:
        if (
            getattr(settings, "ask_serving_mode", "off") == "serve"
            and "rich" in settings.ask_serving_families
        ):
            return load_research_evidence(settings, repo, season)

        from app.agent.source_policy import get_source_policy

        policy = get_source_policy(getattr(repo, "source_policy", None))
        anchor = (repo, policy)
        key = ("warehouse", id(repo), id(policy), season)
    now = time.monotonic()
    with _ANALYTICS_ARCHIVES_LOCK:
        hit = _ANALYTICS_ARCHIVES.get(key)
        if hit and now - hit[0] < ttl:
            _ANALYTICS_ARCHIVES.move_to_end(key)
            return hit[2]
    evidence = load_research_evidence(settings, repo, season)
    if path and _analytics_snapshot_identity(path) != identity:
        from app.agent.semantics import SemanticError

        raise SemanticError("authority_changed", "Snapshot changed during load")
    if ttl > 0:
        with _ANALYTICS_ARCHIVES_LOCK:
            # The anchor keeps the keyed objects alive so their ids cannot be reused.
            _ANALYTICS_ARCHIVES[key] = (now, anchor, evidence)
            _ANALYTICS_ARCHIVES.move_to_end(key)
            while len(_ANALYTICS_ARCHIVES) > 4:
                _ANALYTICS_ARCHIVES.popitem(last=False)
    return evidence


@app.post("/api/analytics/query")
def analytics_query(
    payload: MetricRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    response: Response,
):
    from app.agent.analytics import execute
    from app.agent.semantics import SemanticError
    from app.seasons import DEFAULT_SEASON

    _check_research_rate_limit(request, settings)
    response.headers["Cache-Control"] = "no-store"
    archives = {}
    authorities = {}

    def resolve(scope):
        if scope.season == DEFAULT_SEASON:
            if not getattr(app.state, "production_publication_enabled", False):
                raise SemanticError(
                    "unsupported_coverage", "No verified selected release"
                )

            def enabled():
                return (
                    getattr(app.state, "production_publication_enabled", False)
                    and getattr(app.state, "ask_publication_serving_mode", "off")
                    == "serve"
                )

            current = app.state.ask_publication_source(None) if enabled() else None
            if current is None:
                raise SemanticError(
                    "publication_unavailable", "No verified publication"
                )
            if scope.first is None:
                raise SemanticError(
                    "explicit_window_required",
                    "Select dates inside the verified release",
                )
            current.check_phase([scope.phase])
            current.check_window(scope.first, scope.last)
            current.load([scope.season])

            def recheck():
                live = app.state.ask_publication_source(None) if enabled() else None
                if not enabled():
                    raise SemanticError("authority_changed", "Serving disabled")
                if live is None or (live.publication_id, live.evidence.snapshot_id) != (
                    current.publication_id,
                    current.evidence.snapshot_id,
                ):
                    raise SemanticError("authority_changed", "Selected release changed")

            authorities[scope.season] = {
                "source": "player_publication",
                "publication_id": current.publication_id,
            }
            return current.evidence, recheck
        if scope.season not in archives:
            repo = (
                None
                if settings.research_snapshot_path
                else _warehouse_repository(settings)
            )
            archives[scope.season] = _analytics_archive_evidence(
                settings, repo, scope.season
            )
            from app.agent.source_policy import get_source_policy

            policy = get_source_policy(getattr(repo, "source_policy", None))
            source = "gold_warehouse"
            if settings.research_snapshot_path:
                source = "research_snapshot"
            elif policy and policy.source_mode == "retained_local_review":
                source = "retained_local_review"
            authorities[scope.season] = {"source": source}
        return archives[scope.season], lambda: None

    from app.agent.formulas import formula_metadata_cache

    try:
        # Same opt-in formula cache as Ask. Without it, every row re-parses formulas.
        with formula_metadata_cache(settings.ask_formula_cache_enabled):
            result = execute(payload, resolve)
        for row in result["results"]:
            if "release_id" in row:
                # The legacy release_id identifies the evidence snapshot on this API.
                row["authority"] = {
                    **authorities[row["season"]],
                    "snapshot_id": row["release_id"],
                    "uses_archive_release_status": False,
                }
        return result
    except SemanticError as error:
        return {"status": "unavailable", "reason": error.code}
    except Exception as exc:
        raise HTTPException(503, "Verified evidence unavailable") from exc
