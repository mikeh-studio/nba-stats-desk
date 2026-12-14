from dataclasses import replace

import pytest
from app import accounts, main
from tests.test_api import _test_settings, build_client


@pytest.fixture
def account_ask(monkeypatch, tmp_path):
    main._account_conversation_store.cache_clear()
    for key in ("API_KEY", "AUTH_DOMAIN", "APP_ID", "PROJECT_ID"):
        monkeypatch.setenv("NBA_FIREBASE_" + key, "fixture")
    monkeypatch.setenv("NBA_ACCOUNT_ORIGINS", "http://localhost")
    monkeypatch.setattr(
        accounts,
        "_verify_cookie",
        lambda cookie: {"uid": cookie} if cookie in {"alice", "bob"} else None,
    )
    settings = replace(
        _test_settings(),
        agent_history_enabled=True,
        agent_history_path=str(tmp_path / "history.jsonl"),
    )
    client = build_client(settings=settings, agent_client=object())

    def build(settings, repo, agent_client, store):
        assert store is not None

        class Agent:
            def answer(self, question, *, conversation_id, **options):
                history = store.get_turns(conversation_id, max_turns=8)
                previous = [turn.question for turn in history]
                store.append_turn(
                    conversation_id, question=question, answer="ok", max_turns=8
                )
                return {
                    "status": "ok",
                    "answer": "ok",
                    "previous": previous,
                    "conversation_id": conversation_id,
                }

        return Agent()

    monkeypatch.setattr(main, "_build_stats_agent", build)
    monkeypatch.setattr(
        main, "read_history", lambda *a, **k: pytest.fail("read guest history")
    )
    monkeypatch.setattr(
        main,
        "_record_agent_history",
        lambda *a, **k: pytest.fail("wrote guest history"),
    )
    yield client
    main._account_conversation_store.cache_clear()


def auth(uid):
    return {
        "Cookie": f"{accounts.SESSION_COOKIE}={uid}",
        "X-Ask-Account": uid,
        "Origin": "http://localhost",
        "X-Requested-With": "NBA Stats Desk",
    }


def test_account_turns_and_streams_are_isolated(account_ask):
    body = {"conversation_id": "same-browser-id", "question": "alice opener"}
    first = account_ask.post("/api/agent/ask", headers=auth("alice"), json=body)
    assert first.status_code == 200
    assert first.json()["previous"] == []
    assert first.headers["x-ask-private"] == "1"
    second = account_ask.post(
        "/api/agent/ask", headers=auth("bob"), json={**body, "question": "bob opener"}
    )
    assert second.json()["previous"] == []
    stream = account_ask.post(
        "/api/agent/ask/stream",
        headers=auth("alice"),
        json={**body, "question": "follow-up"},
    )
    assert stream.status_code == 200
    assert "alice opener" in stream.text and "bob opener" not in stream.text
    assert (
        stream.headers["x-ask-private"] == "1"
        and "no-store" in stream.headers["cache-control"]
    )
    assert (
        account_ask.get("/api/agent/history", headers=auth("alice")).status_code == 403
    )
    assert (
        account_ask.delete("/api/agent/history", headers=auth("alice")).status_code
        == 403
    )


@pytest.mark.parametrize(
    ("cookie", "expected", "status"),
    [
        ("alice", "bob", 409),
        ("alice", "@guest", 409),
        ("expired", "alice", 401),
    ],
)
@pytest.mark.parametrize("endpoint", ["ask", "ask/stream"])
def test_stale_ask_requests_stop_before_the_model(
    account_ask, cookie, expected, status, endpoint
):
    response = account_ask.post(
        f"/api/agent/{endpoint}",
        headers={**auth(cookie), "X-Ask-Account": expected},
        json={"question": "stats"},
    )
    assert response.status_code == status
    assert response.headers["X-Ask-Account-Changed"] == "1"
    assert response.headers["Cache-Control"] == "private, no-store"
