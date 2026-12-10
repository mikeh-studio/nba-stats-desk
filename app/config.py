from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from ipaddress import ip_network

from dotenv import load_dotenv

from app.seasons import DEFAULT_SEASON

# Settings are read via os.getenv, so load .env here once: `uvicorn
# app.main:app` then works straight from the README without exporting the
# file manually. Real environment variables keep precedence.
load_dotenv()

SUPPORTED_SEASON = DEFAULT_SEASON

OPENAI_AGENT_MODEL_OPTIONS = (
    {"value": "gpt-6-astra", "label": "GPT-6 Astra"},
    {"value": "gpt-5.6-sol", "label": "GPT-5.6 Sol"},
    {"value": "gpt-5.6-terra", "label": "GPT-5.6 Terra"},
    {"value": "gpt-5.6-luna", "label": "GPT-5.6 Luna"},
    {"value": "gpt-5.5", "label": "GPT-5.5"},
    {"value": "gpt-5.4", "label": "GPT-5.4"},
    {"value": "gpt-5.4-mini", "label": "GPT-5.4 mini"},
)
ANTHROPIC_AGENT_MODEL_OPTIONS = (
    {"value": "claude-fable-5-1", "label": "Claude Fable 5.1"},
    {"value": "claude-opus-5", "label": "Claude Opus 5"},
    {"value": "claude-sonnet-5", "label": "Claude Sonnet 5"},
    {"value": "claude-fable-5", "label": "Claude Fable 5"},
    {"value": "claude-opus-4-8", "label": "Claude Opus 4.8"},
    {"value": "claude-sonnet-4-6", "label": "Claude Sonnet 4.6"},
    {"value": "claude-haiku-4-5", "label": "Claude Haiku 4.5"},
)
OPENROUTER_AGENT_MODEL_OPTIONS = (
    {"value": "deepseek/deepseek-v4.1-flash", "label": "DeepSeek V4.1 Flash"},
    {"value": "qwen/qwen3-235b-a22b-2507", "label": "Qwen3 235B Instruct"},
)
AGENT_MODEL_OPTIONS = {
    "openai": OPENAI_AGENT_MODEL_OPTIONS,
    "claude": ANTHROPIC_AGENT_MODEL_OPTIONS,
    "openrouter": OPENROUTER_AGENT_MODEL_OPTIONS,
}
OPENROUTER_AGENT_MODEL_VALUES = frozenset(
    option["value"] for option in OPENROUTER_AGENT_MODEL_OPTIONS
)
OPENAI_AGENT_MODEL_VALUES = frozenset(
    option["value"] for option in OPENAI_AGENT_MODEL_OPTIONS
)
ANTHROPIC_AGENT_MODEL_VALUES = frozenset(
    option["value"] for option in ANTHROPIC_AGENT_MODEL_OPTIONS
)
AGENT_MODEL_VALUES = {
    "openai": OPENAI_AGENT_MODEL_VALUES,
    "claude": ANTHROPIC_AGENT_MODEL_VALUES,
    "openrouter": OPENROUTER_AGENT_MODEL_VALUES,
}


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "t", "yes", "y", "on"}


ASK_SERVING_FAMILIES = ("points", "metrics", "rankings", "detail", "rich")


@dataclass(frozen=True)
class Settings:
    project_id: str
    gold_dataset: str
    metadata_dataset: str
    freshness_threshold_hours: int
    max_search_results: int
    ask_claim_enforcement: str = "enforce"

    ask_local_espn_dev: bool = False
    ask_intelligence_provider: str = "reference"
    ask_deterministic_planning_enabled: bool = False
    ask_formula_cache_enabled: bool = False
    ask_cohort_cache_enabled: bool = False
    ask_serving_families: tuple[str, ...] = ("points",)
    ask_serving_mode: str = "off"
    ask_serving_reference_path: str | None = None
    season: str = SUPPORTED_SEASON
    agent_dataset: str = "nba_agent"
    openai_api_key: str | None = None
    openai_agent_model: str = "gpt-5.6-luna"
    openrouter_api_key: str | None = None
    openrouter_agent_model: str = "deepseek/deepseek-v4.1-flash"
    openrouter_agent_timeout_seconds: float = 90.0
    anthropic_api_key: str | None = None
    anthropic_agent_model: str = "claude-opus-4-8"
    openai_agent_enabled: bool = True
    openai_agent_timeout_seconds: float = 20.0
    # Claude answers stream at large max_tokens and need a wider wall clock
    # than the OpenAI path.
    anthropic_agent_timeout_seconds: float = 90.0
    openai_agent_max_retries: int = 2
    anthropic_agent_max_retries: int = 2
    openrouter_agent_max_retries: int = 2
    agent_request_deadline_seconds: float = 120.0
    # None inherits the framework's existing sync-worker ceiling. This is a
    # compatibility bound, not a production throughput recommendation.
    agent_max_concurrent_requests: int | None = None
    # Largest complete incremental backlog in the public offline SSE corpus.
    # Overflow suppresses interim updates; the final evidence stays complete.
    agent_stream_buffer_bytes: int = 1650
    agent_stream_buffer_events: int = 9
    openai_agent_retry_base_delay_seconds: float = 0.5
    agent_planner_enabled: bool = True
    agent_planner_model: str | None = None
    agent_planner_timeout_seconds: float = 8.0
    agent_planner_min_confidence: float = 0.55
    agent_player_match_min_confidence: float = 0.78
    agent_max_tool_calls: int = 6
    agent_question_max_chars: int = 500
    agent_rate_limit_per_minute: int = 12
    agent_rate_limit_daily: int = 200
    agent_rate_limit_redis_url: str | None = None
    agent_trusted_proxy_cidrs: tuple[str, ...] = ()
    agent_conversation_max_turns: int = 6
    agent_cache_ttl_seconds: int = 300
    agent_position_context_path: str | None = None
    agent_teammate_study_path: str | None = None
    research_snapshot_path: str | None = None
    research_context_path: str | None = None
    research_studies_path: str | None = None
    research_availability_path: str | None = None
    agent_trace_enabled: bool = False
    agent_trace_directory: str = "local_notes/ask_traces"
    agent_trace_max_bytes: int = 65536
    agent_trace_max_records: int = 100
    agent_trace_retention_days: int = 7
    agent_history_enabled: bool = False
    # Public origin (e.g. https://stats.example.com) for absolute links in
    # page metadata; falls back to the request's own origin when unset.
    public_base_url: str | None = None
    agent_history_path: str = "local_notes/ask_history/ask_chat_history.jsonl"
    performance_cache_prewarm_enabled: bool = True
    freshness_offseason_start: date = date(2026, 6, 20)
    next_regular_season_start: date = date(2026, 10, 20)

    def __post_init__(self) -> None:
        if not set(self.ask_serving_families) <= set(ASK_SERVING_FAMILIES):
            raise ValueError("Unsupported serving query family")
        if self.ask_serving_mode not in {"off", "shadow", "serve"}:
            raise ValueError("ASK_SERVING_MODE must be off, shadow or serve")
        if self.ask_serving_mode != "off" and not self.ask_serving_reference_path:
            raise ValueError("Serving mode requires a trusted reference path")
        if self.ask_serving_mode == "serve" and self.ask_local_espn_dev:
            raise ValueError("Cannot mix promoted serving and local ESPN evidence")
        if self.ask_claim_enforcement not in {"log", "enforce"}:
            raise ValueError("ASK_CLAIM_ENFORCEMENT must be log or enforce")
        for name in (
            "agent_max_concurrent_requests",
            "agent_stream_buffer_bytes",
            "agent_stream_buffer_events",
        ):
            value = getattr(self, name)
            if value is None and name == "agent_max_concurrent_requests":
                continue
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        for name, minimum, maximum in (
            ("agent_trace_max_bytes", 2048, 1048576),
            ("agent_trace_max_records", 1, 10000),
            ("agent_trace_retention_days", 1, 365),
        ):
            value = getattr(self, name)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{name} outside supported bounds")
        if not self.agent_trace_directory.strip():
            raise ValueError("agent_trace_directory must not be empty")
        for value in self.agent_trusted_proxy_cidrs:
            network = ip_network(value)
            if network.prefixlen == 0:
                raise ValueError("Trust specific proxy networks, not every address")

    @classmethod
    def from_env(cls) -> Settings:
        return _settings_from_env(cls)


def get_settings() -> Settings:
    return Settings.from_env()


def _settings_from_env(settings_type: type[Settings]) -> Settings:
    espn_dev = _env_bool("ASK_LOCAL_ESPN_DEV", False)
    reference = os.getenv("ASK_SERVING_REFERENCE_PATH") or None
    families = os.getenv("ASK_SERVING_FAMILIES", "points")
    return settings_type(
        ask_local_espn_dev=espn_dev,
        ask_serving_mode=os.getenv("ASK_SERVING_MODE")
        or ("serve" if reference and not espn_dev else "off"),
        ask_serving_families=ASK_SERVING_FAMILIES
        if families.strip() == "all"
        else tuple(x.strip() for x in families.split(",") if x.strip()),
        ask_formula_cache_enabled=_env_bool("ASK_FORMULA_CACHE_ENABLED", False),
        ask_cohort_cache_enabled=_env_bool("ASK_COHORT_CACHE_ENABLED", False),
        ask_serving_reference_path=reference,
        ask_intelligence_provider=os.getenv("ASK_INTELLIGENCE_PROVIDER", "reference"),
        ask_deterministic_planning_enabled=_env_bool(
            "ASK_DETERMINISTIC_PLANNING_ENABLED", False
        ),
        ask_claim_enforcement=os.getenv("ASK_CLAIM_ENFORCEMENT", "enforce"),
        project_id=os.getenv("BQ_PROJECT", os.getenv("GCP_PROJECT_ID", "")),
        gold_dataset=os.getenv("BQ_DATASET_GOLD", "nba_gold"),
        agent_dataset=os.getenv("BQ_DATASET_AGENT", "nba_agent"),
        metadata_dataset=os.getenv("BQ_METADATA_DATASET", "nba_metadata"),
        freshness_threshold_hours=int(os.getenv("API_FRESHNESS_THRESHOLD_HOURS", "36")),
        max_search_results=int(os.getenv("API_MAX_SEARCH_RESULTS", "12")),
        freshness_offseason_start=date.fromisoformat(
            os.getenv("NBA_FRESHNESS_OFFSEASON_START", "2026-06-20")
        ),
        next_regular_season_start=date.fromisoformat(
            os.getenv("NBA_NEXT_REGULAR_SEASON_START", "2026-10-20")
        ),
        openai_api_key=os.getenv("OPENAI_API_KEY") or None,
        openai_agent_model=os.getenv("OPENAI_AGENT_MODEL", "gpt-5.6-luna"),
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY") or None,
        openrouter_agent_model=os.getenv(
            "OPENROUTER_AGENT_MODEL", "deepseek/deepseek-v4.1-flash"
        ),
        openrouter_agent_timeout_seconds=float(
            os.getenv("OPENROUTER_AGENT_TIMEOUT_SECONDS", "90")
        ),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
        anthropic_agent_model=os.getenv("ANTHROPIC_AGENT_MODEL", "claude-opus-4-8"),
        openai_agent_enabled=_env_bool("OPENAI_AGENT_ENABLED", True),
        openai_agent_timeout_seconds=float(
            os.getenv("OPENAI_AGENT_TIMEOUT_SECONDS", "20")
        ),
        anthropic_agent_timeout_seconds=float(
            os.getenv("ANTHROPIC_AGENT_TIMEOUT_SECONDS", "90")
        ),
        openai_agent_max_retries=int(os.getenv("OPENAI_AGENT_MAX_RETRIES", "2")),
        anthropic_agent_max_retries=int(os.getenv("ANTHROPIC_AGENT_MAX_RETRIES", "2")),
        openrouter_agent_max_retries=int(
            os.getenv("OPENROUTER_AGENT_MAX_RETRIES", "2")
        ),
        agent_request_deadline_seconds=float(
            os.getenv("AGENT_REQUEST_DEADLINE_SECONDS", "120")
        ),
        agent_max_concurrent_requests=(
            int(os.environ["AGENT_MAX_CONCURRENT_REQUESTS"])
            if os.getenv("AGENT_MAX_CONCURRENT_REQUESTS")
            else None
        ),
        agent_stream_buffer_bytes=int(os.getenv("AGENT_STREAM_BUFFER_BYTES", "1650")),
        agent_stream_buffer_events=int(os.getenv("AGENT_STREAM_BUFFER_EVENTS", "9")),
        openai_agent_retry_base_delay_seconds=float(
            os.getenv("OPENAI_AGENT_RETRY_BASE_DELAY_SECONDS", "0.5")
        ),
        agent_planner_enabled=_env_bool("AGENT_PLANNER_ENABLED", True),
        agent_planner_model=os.getenv("AGENT_PLANNER_MODEL") or None,
        agent_planner_timeout_seconds=float(
            os.getenv("AGENT_PLANNER_TIMEOUT_SECONDS", "8")
        ),
        agent_planner_min_confidence=float(
            os.getenv("AGENT_PLANNER_MIN_CONFIDENCE", "0.55")
        ),
        agent_player_match_min_confidence=float(
            os.getenv("AGENT_PLAYER_MATCH_MIN_CONFIDENCE", "0.78")
        ),
        agent_max_tool_calls=int(os.getenv("AGENT_MAX_TOOL_CALLS", "6")),
        agent_question_max_chars=int(os.getenv("AGENT_QUESTION_MAX_CHARS", "500")),
        agent_rate_limit_per_minute=int(os.getenv("AGENT_RATE_LIMIT_PER_MINUTE", "12")),
        agent_rate_limit_daily=int(os.getenv("AGENT_RATE_LIMIT_DAILY", "200")),
        agent_rate_limit_redis_url=os.getenv("AGENT_RATE_LIMIT_REDIS_URL") or None,
        agent_trusted_proxy_cidrs=tuple(
            value.strip()
            for value in os.getenv("AGENT_TRUSTED_PROXY_CIDRS", "").split(",")
            if value.strip()
        ),
        agent_conversation_max_turns=int(
            os.getenv("AGENT_CONVERSATION_MAX_TURNS", "6")
        ),
        agent_cache_ttl_seconds=int(os.getenv("AGENT_CACHE_TTL_SECONDS", "300")),
        agent_position_context_path=os.getenv("AGENT_POSITION_CONTEXT_PATH") or None,
        agent_teammate_study_path=os.getenv("AGENT_TEAMMATE_STUDY_PATH") or None,
        research_snapshot_path=os.getenv("RESEARCH_SNAPSHOT_PATH") or None,
        research_context_path=os.getenv("RESEARCH_CONTEXT_PATH") or None,
        research_studies_path=os.getenv("RESEARCH_STUDIES_PATH") or None,
        research_availability_path=os.getenv("RESEARCH_AVAILABILITY_PATH") or None,
        agent_trace_enabled=_env_bool("AGENT_TRACE_ENABLED", False),
        agent_trace_directory=os.getenv("AGENT_TRACE_DIRECTORY")
        or "local_notes/ask_traces",
        agent_trace_max_bytes=int(os.getenv("AGENT_TRACE_MAX_BYTES") or "65536"),
        agent_trace_max_records=int(os.getenv("AGENT_TRACE_MAX_RECORDS") or "100"),
        agent_trace_retention_days=int(os.getenv("AGENT_TRACE_RETENTION_DAYS") or "7"),
        agent_history_enabled=_env_bool("AGENT_HISTORY_ENABLED", False),
        public_base_url=(os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
        or None,
        agent_history_path=os.getenv(
            "AGENT_HISTORY_PATH",
            "local_notes/ask_history/ask_chat_history.jsonl",
        ),
        performance_cache_prewarm_enabled=_env_bool(
            "PERFORMANCE_CACHE_PREWARM_ENABLED",
            True,
        ),
    )
