"""Account-scoped provider usage for Ask. Only the server can create attempts."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Lock
from typing import Any
from uuid import uuid4

from app.agent.clock import utc_timestamp
from app.config import AGENT_MODEL_VALUES

logger = logging.getLogger(__name__)


def _field(value, key):
    return value.get(key) if isinstance(value, dict) else getattr(value, key, None)


def _count(value, *names):
    for name in names:
        count = _field(value, name)
        if type(count) is int and 0 <= count < 2**63:
            return count
    return None


def _tokens(usage):
    inputs = _count(usage, "input_tokens", "prompt_tokens")
    outputs = _count(usage, "output_tokens", "completion_tokens")
    total = _count(usage, "total_tokens")
    # Anthropic reports cache reads and writes outside its base input count.
    cache_read = _count(usage, "cache_read_input_tokens")
    cache_write = _count(usage, "cache_creation_input_tokens")
    if inputs is not None:
        inputs += (cache_read or 0) + (cache_write or 0)
    if inputs is not None and outputs is not None:
        state = "reported"
        if total is None:
            total = inputs + outputs
    elif any(
        value is not None for value in (inputs, outputs, total, cache_read, cache_write)
    ):
        state = "partial"
    else:
        state = "missing"
    return {
        "usage_status": state,
        "input_tokens": inputs,
        "output_tokens": outputs,
        "total_tokens": total,
    }


def _persist(uid: str, records: list[dict]) -> None:
    from google.api_core.retry import Retry

    from app.accounts import account_firestore
    from app.saved_library import owner_document

    # Stable document IDs and timestamps make commit retransmissions idempotent.
    client = account_firestore()
    attempts = owner_document(client, uid).collection("usage_attempts")
    for offset in range(0, len(records), 500):
        batch = client.batch()
        for record in records[offset : offset + 500]:
            batch.set(attempts.document(record["attempt_id"]), record)
        batch.commit(retry=Retry(initial=0.2, maximum=0.5, timeout=2), timeout=2)


def _flush(uid, records):
    if records:
        try:
            _persist(uid, records)
        except Exception:
            # Telemetry must never turn a completed provider call into a retry.
            logger.error("ask_account_usage_write_failed attempts=%d", len(records))


@dataclass
class _Recorder:
    uid: str
    request_id: str
    pending: list[dict] = field(default_factory=list)
    closed: bool = False
    lock: Any = field(default_factory=Lock)

    def record(self, attempt):
        with self.lock:
            if not self.closed:
                self.pending.append(attempt)
                return
        # A provider future can complete after the request timed out.
        _flush(self.uid, [attempt])

    def finish(self):
        with self.lock:
            self.closed = True
            pending, self.pending = self.pending, []
        _flush(self.uid, pending)


_RECORDER: ContextVar[_Recorder | None] = ContextVar("ask_account_usage", default=None)


@contextmanager
def account_usage_scope(uid: str | None, request_id: str):
    recorder = _Recorder(uid, request_id) if uid else None
    token = _RECORDER.set(recorder)
    try:
        yield
    finally:
        _RECORDER.reset(token)
        if recorder:
            recorder.finish()


@dataclass
class _Attempt:
    model: str
    started: bool
    usage: Any = None


_ATTEMPT: ContextVar[_Attempt | None] = ContextVar("ask_model_attempt", default=None)


def mark_transport_started(model):
    if attempt := _ATTEMPT.get():
        attempt.model = model
        attempt.started = True


def capture_usage(usage):
    if usage is not None and (attempt := _ATTEMPT.get()):
        attempt.usage = usage


def capture_interrupted_claude_stream(stream):
    # A message_start event confirms input usage. Its output count is only
    # provisional until message_stop, so do not add it to known output totals.
    attempt = _ATTEMPT.get()
    if attempt is None or attempt.usage is not None:
        return
    try:
        usage = stream.current_message_snapshot.usage
    except (AttributeError, AssertionError, RuntimeError):
        return  # No message_start event was received.
    attempt.usage = {
        name: _count(usage, name)
        for name in (
            "input_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        )
    }


@contextmanager
def model_attempt(provider, model, *, deferred):
    recorder = _RECORDER.get()
    if recorder is None:
        yield
        return
    attempt = _Attempt(model, started=not deferred)
    token = _ATTEMPT.set(attempt)
    occurred_at = utc_timestamp()
    outcome = "failed"
    try:
        yield
        outcome = "returned"
    finally:
        _ATTEMPT.reset(token)
        if attempt.started:
            allowed = AGENT_MODEL_VALUES.get(provider, ())
            recorder.record(
                {
                    "request_id": recorder.request_id,
                    "attempt_id": uuid4().hex,
                    "occurred_at": occurred_at,
                    "provider": provider if provider in AGENT_MODEL_VALUES else "other",
                    "model": attempt.model if attempt.model in allowed else "other",
                    "outcome": outcome,
                    **_tokens(attempt.usage),
                }
            )
