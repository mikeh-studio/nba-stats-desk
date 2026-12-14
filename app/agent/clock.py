"""Semantic calendar dependency; execution deadlines keep their real clocks."""

from contextvars import ContextVar
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

semantic_date: ContextVar[date | None] = ContextVar("semantic_date", default=None)


def today() -> date:
    return semantic_date.get() or date.today()


def today_in(timezone: str) -> date:
    return semantic_date.get() or datetime.now(ZoneInfo(timezone)).date()


def utc_timestamp() -> datetime:
    """Actual event time for operational records, independent of basketball scope."""
    return datetime.now(UTC)
