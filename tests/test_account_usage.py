"""Provider accounting at Ask transport and worker boundaries, without network I/O."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from hashlib import sha256
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock

import httpx
import pytest
from app import accounts, main
from app.agent import account_usage as meter
from app.agent.execution import ExecutionFailure, create_response, request_policy
from app.agent.openrouter_client import OpenRouterResponsesClient
from app.agent.runtime_policy import (
    CURRENT_ADMISSION,
    RuntimeAdmission,
    runtime_policy_scope,
)
from tests.test_agent_capacity_endpoints import ASGIRequest
from tests.test_agent_openrouter import FORMAT, MODEL, completion
from tests.test_agent_service import _settings
from tests.test_api import build_client
from tests.test_runtime_policy import invoke, policy, response, sdk


@pytest.fixture
def records(monkeypatch):
    result = []

    def save(uid, rows):
        result.extend((uid, row) for row in rows)

    monkeypatch.setattr(meter, "_persist", save)
    return result


def test_retries_and_reported_zero_are_separate_attempts(records):
    client = Mock()
    client.with_options.return_value = client
    client.responses.create.side_effect = [
        TimeoutError("private provider details"),
        NS(usage=NS(input_tokens=0, output_tokens=0)),
    ]
    settings = _settings(
        openai_agent_max_retries=1, openai_agent_retry_base_delay_seconds=0
    )
    with meter.account_usage_scope("alice", "server-id"):
        create_response(client, settings=settings, model="gpt-5.4-mini")
    (owner1, failed), (owner2, ok) = records
    assert owner1 == owner2 == "alice"
    assert ok["attempt_id"] != failed["attempt_id"]
    assert ok["request_id"] == failed["request_id"] == "server-id"
    assert (failed["outcome"], failed["usage_status"], failed["total_tokens"]) == (
        "failed",
        "missing",
        None,
    )
    assert (ok["outcome"], ok["usage_status"], ok["total_tokens"]) == (
        "returned",
        "reported",
        0,
    )
    assert "private provider details" not in repr(records)


@pytest.mark.parametrize(
    "usage,expected",
    [
        (
            NS(
                input_tokens=10,
                cache_read_input_tokens=7,
                cache_creation_input_tokens=2,
                output_tokens=3,
            ),
            ("reported", 19, 3, 22),
        ),
        (
            {
                "prompt_tokens": 4,
                "completion_tokens": 2,
                "total_tokens": 6,
                "prompt_tokens_details": {"cached_tokens": 3},
            },
            ("reported", 4, 2, 6),
        ),
        (NS(input_tokens=0), ("partial", 0, None, None)),
        (NS(total_tokens=8), ("partial", None, None, 8)),
        (NS(input_tokens=False, output_tokens=-2), ("missing", None, None, None)),
        (None, ("missing", None, None, None)),
    ],
)
def test_usage_preserves_provider_token_semantics(usage, expected):
    fields = meter._tokens(usage)
    assert (
        fields["usage_status"],
        fields["input_tokens"],
        fields["output_tokens"],
        fields["total_tokens"],
    ) == expected


def test_adapter_retains_usage_before_validation_and_skips_preflight(records):
    client = Mock()
    client.with_options.return_value = client
    client.chat.completions.create.return_value = completion(
        content="private invalid response"
    )
    adapter = OpenRouterResponsesClient(client)
    with (
        meter.account_usage_scope("owner", "request"),
        request_policy(_settings(), "openrouter"),
    ):
        for model in ("unsupported-model", MODEL):
            with pytest.raises(ExecutionFailure):
                create_response(
                    adapter,
                    model=model,
                    input=[],
                    instructions="private prompt",
                    text=FORMAT,
                )
    assert client.chat.completions.create.call_count == len(records) == 1
    uid, row = records[0]
    assert (
        uid,
        row["provider"],
        row["model"],
        row["total_tokens"],
        row["outcome"],
    ) == ("owner", "openrouter", MODEL, 120, "failed")
    assert "private" not in repr(row)


def test_runtime_admission_rejections_do_not_create_attempts(records):
    runtime = policy()
    calls = []

    def http(req):
        calls.append(req)
        data = response()
        data["usage"] = {"input_tokens": 5, "output_tokens": 2, "total_tokens": 7}
        return httpx.Response(200, json=data)

    with meter.account_usage_scope("user", "request"), runtime_policy_scope(runtime):
        admission = RuntimeAdmission(runtime, "case")
        token = CURRENT_ADMISSION.set(admission)
        try:
            assert invoke(sdk(http)) == "{}"
            admission.cancelled.set()
            from app.agent.intelligence_contract import GatewayError

            with pytest.raises(GatewayError):
                invoke(sdk(http))
        finally:
            CURRENT_ADMISSION.reset(token)
    assert len(records) == len(calls) == 1
    assert records[0][1]["total_tokens"] == 7


def test_late_provider_future_persists_after_scope_closed(records):
    gate = Event()

    def delayed():
        assert gate.wait(5)
        return create_response(
            NS(responses=NS(create=lambda **kw: NS(usage=NS(input_tokens=3)))),
            settings=_settings(),
            model="gpt-5.4-mini",
        )

    with ThreadPoolExecutor() as pool:
        with meter.account_usage_scope("user", "request"):
            future = pool.submit(copy_context().run, delayed)
        assert records == []
        gate.set()
        future.result(5)
    assert len(records) == 1
    assert records[0][1]["usage_status"] == "partial"


def test_idempotent_firestore_paths(monkeypatch):
    paths = {}

    class Node:
        def __init__(self, path=""):
            self.path = path

        def collection(self, name):
            return Node(self.path + "/" + name)

        document = collection

    class Batch:
        def set(self, ref, record):
            paths[ref.path] = record

        def commit(self, **options):
            assert options["timeout"] > 0

    db = Node()
    db.batch = Batch
    monkeypatch.setattr(accounts, "account_firestore", lambda: db)
    rows = [{"attempt_id": "server-1", "total_tokens": 3}]
    for uid in ("a/b", "a/b", "b"):
        meter._persist(uid, rows)
    assert paths == {
        f"/ask_accounts/{sha256(uid.encode()).hexdigest()}/usage_attempts/server-1": rows[
            0
        ]
        for uid in ("a/b", "b")
    }


@pytest.mark.parametrize("streaming", [False, True])
def test_verified_ask_usage_survives_disconnected_delivery(
    monkeypatch, records, streaming
):
    settings = _settings()
    build_client(settings=settings)
    monkeypatch.setattr(accounts, "_public_config", lambda: {"projectId": "test"})
    monkeypatch.setattr(
        accounts,
        "_verify_cookie",
        lambda cookie: {"uid": "owner"} if cookie == "good" else None,
    )
    monkeypatch.setenv("NBA_ACCOUNT_ORIGINS", "http://localhost")
    started, release, persisted = Event(), Event(), Event()
    original = meter._persist

    def record(uid, rows):
        original(uid, rows)
        persisted.set()

    monkeypatch.setattr(meter, "_persist", record)

    def transport(**kwargs):
        started.set()
        assert release.wait(5)
        return NS(usage=NS(input_tokens=7, output_tokens=2))

    def answer(question, **kwargs):
        if question != "deterministic":
            create_response(
                NS(responses=NS(create=transport)),
                settings=settings,
                model="gpt-5.4-mini",
            )
        return {"status": "ok", "answer": "fixture"}

    monkeypatch.setattr(main, "_build_stats_agent", lambda *args: NS(answer=answer))
    headers = [
        (b"cookie", b"__Host-ask_session=good"),
        (b"x-ask-account", b"owner"),
        (b"origin", b"http://localhost"),
        (b"x-requested-with", b"NBA Stats Desk"),
    ]

    async def run():
        req = ASGIRequest("/api/agent/ask/stream" if streaming else "/api/agent/ask")
        req.request_headers = headers
        task = asyncio.create_task(req.run())
        try:
            assert await asyncio.to_thread(started.wait, 5)
            if streaming:
                await asyncio.wait_for(req.meta_sent.wait(), 5)
                await req.disconnect()
                await asyncio.wait_for(task, 5)
        finally:
            release.set()
        assert await asyncio.to_thread(persisted.wait, 5)
        await asyncio.wait_for(task, 5)
        assert req.status == 200
        assert "input_tokens" not in req.wire
        assert len(records) == 1
        owner, record = records[0]
        assert owner == "owner" and record["total_tokens"] == 9
        assert record["request_id"] == req.headers[b"x-request-id"].decode()
        assert "private synthetic request" not in repr(record)
        for question, extra, status in [
            ("deterministic", headers, 200),
            ("guest", [], 200),
            ("spoof", [(b"x-ask-account", b"owner")], 409),
        ]:
            follow = ASGIRequest("/api/agent/ask", conversation="follow")
            follow.payload = {"question": question, "conversation_id": question}
            follow.request_headers = extra
            await asyncio.wait_for(follow.run(), 5)
            assert follow.status == status
        assert len(records) == 1

    try:
        asyncio.run(run())
    finally:
        release.set()
        main.app.dependency_overrides.clear()


def test_partial_claude_stream_keeps_confirmed_input_only(records):
    from app.agent.claude_client import ClaudeResponsesClient

    class Stream:
        current_message_snapshot = NS(
            usage=NS(input_tokens=10, cache_read_input_tokens=5, output_tokens=1)
        )

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        @property
        def text_stream(self):
            yield "partial text"
            raise TimeoutError("transport failed")

    sdk = NS(messages=NS(stream=lambda **kwargs: Stream()))
    client = ClaudeResponsesClient(client=sdk, model="claude-sonnet-5")
    with (
        meter.account_usage_scope("user", "request"),
        request_policy(_settings(), "claude"),
    ):
        with pytest.raises(ExecutionFailure):
            create_response(client, model="claude-sonnet-5", input=[], text={})
    ((uid, record),) = records
    assert uid == "user" and record["outcome"] == "failed"
    assert record["usage_status"] == "partial" and record["input_tokens"] == 15
    assert record["output_tokens"] is None and record["total_tokens"] is None


def test_storage_failure_does_not_retry_provider_or_expose_private_data(
    monkeypatch, caplog
):
    def fail(uid, records):
        raise RuntimeError("private-connection-detail")

    monkeypatch.setattr(meter, "_persist", fail)
    create = Mock(return_value=NS(usage=NS(input_tokens=1, output_tokens=1)))
    with meter.account_usage_scope("private-uid", "request"):
        result = create_response(
            NS(responses=NS(create=create)), settings=_settings(), model="gpt-5.4-mini"
        )
    assert result.usage.output_tokens == 1
    assert create.call_count == 1
    assert "ask_account_usage_write_failed attempts=1" in caplog.text
    assert (
        "private-connection-detail" not in caplog.text
        and "private-uid" not in caplog.text
    )
