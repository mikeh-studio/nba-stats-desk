"""Account and library integration with a local Firebase transport double."""

import time
from types import SimpleNamespace

import pytest
from app import accounts, saved_library
from fastapi import FastAPI
from fastapi.testclient import TestClient
from firebase_admin import auth
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

ORIGIN = "https://ask.example"
WRITE = {"origin": ORIGIN, "x-requested-with": "NBA Stats Desk"}
ALICE = {**WRITE, "x-ask-account": "alice"}
TURN = {
    "question": "Which player had the most assists?",
    "answer": "Example player had 15 assists.",
    "season": "2025-26",
    "context": {"publication_id": "release-example", "source_label": "Weekly release"},
}
ITEM = {
    "kind": "question",
    "source_id": "local-turn",
    "title": "Assists",
    "turns": [TURN],
}


@pytest.fixture()
def service(monkeypatch):
    for name in ("API_KEY", "AUTH_DOMAIN", "PROJECT_ID", "APP_ID"):
        monkeypatch.setenv("NBA_FIREBASE_" + name, "public-value")
    monkeypatch.setenv("NBA_ACCOUNT_ORIGINS", ORIGIN)
    monkeypatch.setattr(accounts, "_firebase_app", lambda: "local-app")
    sessions = {}
    claims = {
        "uid": "alice",
        "name": "Alice",
        "email": "alice@example.invalid",
        "auth_time": int(time.time()),
        "firebase": {"sign_in_provider": "google.com"},
    }

    def verify_id_token(token, *, app, check_revoked):
        assert app == "local-app" and check_revoked is True
        if token != "signed":
            raise auth.InvalidIdTokenError("invalid")
        return claims

    def create_session_cookie(token, *, app, expires_in):
        assert app == "local-app" and token == "signed" and expires_in.days == 7
        cookie = "session-" + str(len(sessions))
        sessions[cookie] = claims.copy()
        return cookie

    def verify_session_cookie(cookie, *, app, check_revoked):
        assert app == "local-app" and check_revoked is True
        if cookie not in sessions:
            raise auth.InvalidSessionCookieError("invalid")
        return sessions[cookie]

    def revoke(uid, *, app):
        assert app == "local-app"
        for key, value in list(sessions.items()):
            if value["uid"] == uid:
                del sessions[key]

    monkeypatch.setattr(auth, "verify_id_token", verify_id_token)
    monkeypatch.setattr(auth, "create_session_cookie", create_session_cookie)
    monkeypatch.setattr(auth, "verify_session_cookie", verify_session_cookie)
    monkeypatch.setattr(auth, "revoke_refresh_tokens", revoke)
    app = FastAPI()
    app.include_router(accounts.router)
    client = TestClient(app, base_url=ORIGIN)

    def login(uid="alice", browser=client):
        claims["uid"] = uid
        return browser.post(
            "/api/account/login", headers=WRITE, json={"id_token": "signed"}
        )

    return SimpleNamespace(
        client=client, claims=claims, login=login, sessions=sessions, app=app
    )


@pytest.fixture()
def documents(monkeypatch):
    # Use real SDK reference paths, query construction and document snapshots.
    # Only reads and transaction writes are replaced by in-memory operations.
    client = firestore.Client(project="local-only", credentials=AnonymousCredentials())
    docs = {}
    monkeypatch.setattr(accounts, "account_firestore", lambda: client)
    monkeypatch.setattr(firestore, "transactional", lambda operation: operation)

    def get(ref, **kwargs):
        data = docs.get(ref.path)
        return firestore.DocumentSnapshot(ref, data, data is not None, None, None, None)

    def set_doc(transaction, ref, data, merge=False):
        docs[ref.path] = {**(docs.get(ref.path, {}) if merge else {}), **data}

    def stream(query):
        assert query._limit == saved_library.MAX_ITEMS
        fields = [field.field_path for field in query._projection.fields]
        assert "turns" not in fields
        for path, data in docs.items():
            ref = client.document(path)
            if ref.parent == query._parent:
                projection = {key: data[key] for key in fields}
                yield firestore.DocumentSnapshot(
                    ref, projection, True, None, None, None
                )

    monkeypatch.setattr(firestore.DocumentReference, "get", get)
    monkeypatch.setattr(firestore.Transaction, "set", set_doc)
    monkeypatch.setattr(
        firestore.Transaction, "delete", lambda tx, ref: docs.pop(ref.path)
    )
    monkeypatch.setattr(firestore.Query, "stream", stream)
    return docs


def test_configured_session_and_all_device_revocation(service):
    client = service.client
    assert client.get("/api/account").json()["user"] is None
    login = service.login()
    assert login.status_code == 200
    cookie = login.headers["set-cookie"]
    assert all(
        value in cookie
        for value in (
            "__Host-",
            "HttpOnly",
            "Secure",
            "SameSite=lax",
            "Path=/",
            "Max-Age=604800",
        )
    )
    assert "Domain=" not in cookie
    assert login.json()["user"] == client.get("/api/account").json()["user"]
    second = TestClient(service.app, base_url=ORIGIN)
    service.login(browser=second)
    assert client.post("/api/account/logout", headers=ALICE, json={}).status_code == 200
    assert second.get("/api/account").json()["user"]["uid"] == "alice"
    service.login()
    assert (
        client.post(
            "/api/account/logout", headers=ALICE, json={"all_devices": True}
        ).status_code
        == 200
    )
    expired = second.get("/api/saved", headers=ALICE)
    assert expired.status_code == 401
    assert "Max-Age=0" in expired.headers["set-cookie"]
    assert expired.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize(
    "override",
    [
        {"auth_time": int(time.time()) - 600},
        {"firebase": {"sign_in_provider": "password"}},
        {"auth_time": "recent"},
    ],
)
def test_only_verified_recent_google_login(service, override):
    service.claims.update(override)
    assert service.login().status_code == 401
    assert not service.sessions
    assert service.client.get("/api/account").json()["user"] is None


def test_guest_marker_excluded_and_unsigned_body_never_trusted(service):
    assert service.login("@guest").status_code == 401
    assert (
        service.client.post(
            "/api/account/login", headers=WRITE, json={"uid": "alice"}
        ).status_code
        == 422
    )
    assert (
        service.client.post(
            "/api/account/login", headers=WRITE, json={"id_token": "invalid"}
        ).status_code
        == 401
    )
    assert service.client.get("/api/saved", headers=ALICE).status_code == 401


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": ORIGIN},
        {"x-requested-with": "NBA Stats Desk"},
        {**WRITE, "origin": "null"},
        {**WRITE, "origin": "https://other.example"},
        {**WRITE, "host": "other.example"},
        {**WRITE, "sec-fetch-site": "cross-site"},
        [*WRITE.items(), ("origin", ORIGIN)],
    ],
)
def test_csrf_before_login(service, headers):
    res = service.client.post(
        "/api/account/login", headers=headers, json={"id_token": "signed"}
    )
    assert (
        res.status_code == 403 and res.headers["cache-control"] == "private, no-store"
    )
    assert not service.sessions


def test_tls_termination_uses_configured_origin_not_forwarded_host(service):
    backend = TestClient(service.app, base_url="http://ask.example")
    assert service.login(browser=backend).status_code == 200
    bad = {**WRITE, "host": "other.example", "x-forwarded-host": "ask.example"}
    assert (
        backend.post(
            "/api/account/login", headers=bad, json={"id_token": "signed"}
        ).status_code
        == 403
    )


def test_account_disabled_and_verifier_outage(service, monkeypatch):
    service.login()

    def unavailable(*args, **kwargs):
        raise RuntimeError("private provider error")

    monkeypatch.setattr(auth, "verify_session_cookie", unavailable)
    result = service.client.get("/api/account")
    assert result.status_code == 503 and "private provider" not in result.text
    assert "set-cookie" not in result.headers
    monkeypatch.delenv("NBA_FIREBASE_APP_ID")
    assert service.client.get("/api/account").json() == {
        "enabled": False,
        "firebase": None,
        "user": None,
    }


@pytest.mark.parametrize(
    "exception",
    [
        auth.ExpiredSessionCookieError("expired", None),
        auth.RevokedSessionCookieError("revoked"),
        auth.UserDisabledError("disabled"),
    ],
)
def test_expired_or_revoked_session_clears_cookie(service, monkeypatch, exception):
    service.login()

    def reject(*args, **kwargs):
        raise exception

    monkeypatch.setattr(auth, "verify_session_cookie", reject)
    response = service.client.get("/api/account")
    assert (
        response.json()["user"] is None
        and "Max-Age=0" in response.headers["set-cookie"]
    )


def test_save_search_open_update_remove(service, documents):
    client = service.client
    service.login()
    first = client.post("/api/saved", headers=ALICE, json=ITEM).json()["item"]
    assert first["created_at"] == first["updated_at"]
    assert first == client.post("/api/saved", headers=ALICE, json=ITEM).json()["item"]
    updated = client.post(
        "/api/saved", headers=ALICE, json={**ITEM, "title": "Playmaking"}
    ).json()["item"]
    assert updated["id"] == first["id"] and updated["created_at"] == first["created_at"]
    chat = {
        **ITEM,
        "kind": "chat",
        "turns": [
            {**TURN, "player_names": ["Jane Example"], "season": "2023-24"},
            {**TURN, "question": "What about turnovers?"},
        ],
    }
    chat_id = client.post("/api/saved", headers=ALICE, json=chat).json()["item"]["id"]
    assert chat_id != first["id"]
    found = client.post(
        "/api/saved/search",
        headers=ALICE,
        json={"q": "TURNOVERS 2023 jane", "kind": "chat"},
    ).json()
    assert found["total"] == 1 and found["items"][0]["id"] == chat_id
    assert "turns" not in found["items"][0] and "questions" not in found["items"][0]
    assert "player_names" not in found["items"][0]
    assert (
        client.post(
            "/api/saved/search", headers=ALICE, json={"q": "x" * 201}
        ).status_code
        == 422
    )
    assert (
        client.get("/api/saved", headers=ALICE, params={"q": "text"}).status_code == 422
    )
    assert client.get(
        "/api/saved", headers=ALICE, params={"kind": "question", "offset": 1}
    ).json() == {"total": 1, "items": []}
    detail = client.get(f"/api/saved/{chat_id}", headers=ALICE).json()["item"]
    assert detail["turns"][1]["context"]["publication_id"] == "release-example"
    assert detail["turns"][0]["answer"] == TURN["answer"]
    removed = client.delete(f"/api/saved/{chat_id}", headers=ALICE)
    assert removed.status_code == 204 and not removed.content
    assert client.get(f"/api/saved/{chat_id}", headers=ALICE).status_code == 404


def test_other_account_isolation_and_stale_tabs(service, documents):
    client = service.client
    service.login()
    item = client.post("/api/saved", headers=ALICE, json=ITEM).json()["item"]
    url = "/api/saved/" + item["id"]
    service.login("bob")
    bob = {**WRITE, "x-ask-account": "bob"}
    assert client.get("/api/saved", headers=bob).json() == {"items": [], "total": 0}
    assert client.post(
        "/api/saved/search", headers=bob, json={"q": "assists"}
    ).json() == {"items": [], "total": 0}
    assert (
        client.post(
            "/api/saved/search", headers=ALICE, json={"q": "assists"}
        ).status_code
        == 409
    )
    assert client.get(url, headers=bob).status_code == 404
    assert client.delete(url, headers=bob).status_code == 404
    assert client.get(url, headers=ALICE).status_code == 409
    assert client.post("/api/saved", headers=ALICE, json=ITEM).status_code == 409
    assert (
        client.post(
            "/api/account/logout", headers=ALICE, json={"all_devices": True}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/saved", headers=bob, json={**ITEM, "uid": "alice"}
        ).status_code
        == 422
    )
    saved_bob = client.post("/api/saved", headers=bob, json=ITEM).json()["item"]
    assert saved_bob["id"] != item["id"]
    service.login("alice")
    assert client.get(url, headers=ALICE).status_code == 200


def test_save_quota_retry_and_bounded_request(service, documents, monkeypatch):
    client = service.client
    monkeypatch.setattr(saved_library, "MAX_ITEMS", 1)
    service.login()
    first = client.post("/api/saved", headers=ALICE, json=ITEM).json()["item"]
    assert client.post("/api/saved", headers=ALICE, json=ITEM).status_code == 200
    new = {**ITEM, "source_id": "another"}
    assert client.post("/api/saved", headers=ALICE, json=new).status_code == 422
    assert client.delete("/api/saved/" + first["id"], headers=ALICE).status_code == 204
    assert client.post("/api/saved", headers=ALICE, json=new).status_code == 200
    invalid = {**ITEM, "turns": [{**TURN, "report_html": "sensitive report"}]}
    rejected = client.post("/api/saved", headers=ALICE, json=invalid)
    assert rejected.status_code == 422 and "sensitive report" not in rejected.text
    huge = {**ITEM, "turns": [{**TURN, "answer": "a" * 32000}] * 4, "kind": "chat"}
    assert client.post("/api/saved", headers=ALICE, json=huge).status_code == 413
    assert (
        client.post("/api/saved", headers=ALICE, data={"title": "form"}).status_code
        == 415
    )
    assert (
        client.get("/api/saved", headers=ALICE, params={"limit": 999}).status_code
        == 422
    )


def test_saved_import_accepts_plain_text_and_excludes_report_html(service, documents):
    service.login()

    def post(answer):
        item = {**ITEM, "turns": [{**TURN, "answer": answer}]}
        return service.client.post("/api/saved", headers=ALICE, json=item)

    assert post("Players with attempts < 20 and FG% > 45%.").status_code == 200
    assert post("<table><tr><td>Weekly report</td></tr></table>").status_code == 422


@pytest.mark.parametrize("kind", ["question", "chat"])
def test_saved_markdown_breaks_and_literal_angles(service, documents, kind):
    service.login()
    turn = {**TURN, "answer": "| Assists<br />per game | <league average> |"}
    turns = [turn] if kind == "question" else [TURN, turn]
    item = {**ITEM, "kind": kind, "turns": turns}
    saved = service.client.post("/api/saved", headers=ALICE, json=item)
    assert saved.status_code == 200
    item_id = saved.json()["item"]["id"]
    detail = service.client.get(f"/api/saved/{item_id}", headers=ALICE).json()["item"]
    assert detail["turns"][-1]["answer"] == "| Assists\nper game | <league average> |"


def test_sdk_verifies_project_issuer_and_audience_offline(monkeypatch):
    import firebase_admin
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    class LocalCredential(firebase_admin.credentials.Base):
        def get_credential(self):
            return AnonymousCredentials()

    local = firebase_admin.initialize_app(
        LocalCredential(), {"projectId": "test-project"}, name="ask-verifier-test"
    )
    monkeypatch.setattr(accounts, "_firebase_app", lambda: local)
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    claims = {
        "sub": "alice",
        "iat": now,
        "exp": now + 600,
        "auth_time": now,
        "iss": "https://securetoken.google.com/test-project",
        "aud": "test-project",
    }
    try:
        for change in (
            {"iss": "https://securetoken.google.com/other"},
            {"aud": "other"},
        ):
            # Fully signed credentials for an unrelated project fail the SDK's
            # project validation before certificate lookup or account access.
            token = jwt.encode(
                {**claims, **change}, key, algorithm="RS256", headers={"kid": "fixture"}
            )
            with pytest.raises(accounts.HTTPException) as error:
                accounts._new_session(token)
            assert error.value.status_code == 401
    finally:
        firebase_admin.delete_app(local)


def test_following_is_private_idempotent_and_bound_to_current_session(
    service, documents
):
    client = service.client
    path = "/api/following"
    player = {"player_id": 17, "player_name": "Avery Example"}
    change = {**player, "following": True}
    assert client.get(path, headers=ALICE).status_code == 401
    assert client.post(path, headers=ALICE, json=change).status_code == 401
    service.login()
    assert client.post(path, headers=WRITE, json=change).status_code == 409
    assert (
        client.post(path, headers={"x-ask-account": "alice"}, json=change).status_code
        == 403
    )
    for _ in range(2):
        result = client.post(path, headers=ALICE, json=change)
        assert result.json() == {"players": [player]}
        assert result.headers["cache-control"] == "private, no-store"
    assert len(documents) == 1
    assert next(iter(documents)).endswith("/preferences/following")
    second = TestClient(service.app, base_url=ORIGIN)
    service.login(browser=second)
    assert second.get(path, headers=ALICE).json() == {"players": [player]}
    service.login("bob")
    assert client.get(path, headers=ALICE).status_code == 409
    assert client.post(path, headers=ALICE, json=change).status_code == 409
    assert client.get(path, headers={"x-ask-account": "bob"}).json() == {"players": []}
    for _ in range(2):
        assert second.post(
            path, headers=ALICE, json={**change, "following": False}
        ).json() == {"players": []}


def test_following_validates_changes_and_enforces_limit(service, documents):
    service.login()

    def update(**fields):
        data = {"player_id": 1, "player_name": "Example", "following": True, **fields}
        return service.client.post("/api/following", headers=ALICE, json=data)

    for bad in (
        {"uid": "bob"},
        {"player_id": True},
        {"player_id": 0},
        {"player_id": "12"},
        {"player_name": " "},
        {"player_name": "<img>"},
        {"following": "true"},
    ):
        assert update(**bad).status_code == 422
    assert update(player_name="a" * 1024).status_code == 413
    assert not documents
    for player_id in range(1, 9):
        assert update(player_id=player_id).status_code == 200
    assert update(player_id=9).status_code == 422
    assert update(player_id=3).status_code == 200
    assert update(player_id=3, following=False).status_code == 200
    assert [p["player_id"] for p in update(player_id=9).json()["players"]] == [
        1,
        2,
        4,
        5,
        6,
        7,
        8,
        9,
    ]


@pytest.mark.parametrize(
    "offset, status", [(-301, 401), (-300, 200), (5, 200), (6, 401)]
)
def test_verified_login_auth_time_boundaries(service, monkeypatch, offset, status):
    now = int(time.time())
    monkeypatch.setattr(accounts, "time", SimpleNamespace(time=lambda: now))
    service.claims["auth_time"] = now + offset
    assert service.login().status_code == status
    assert bool(service.sessions) == (status == 200)


def test_four_season_answer_round_trips_without_truncation(service, documents):
    service.login()
    seasons = "2023-24, 2024-25, 2025-26, 2026-27"
    data = {**ITEM, "turns": [{**TURN, "season": seasons}]}
    saved = service.client.post("/api/saved", headers=ALICE, json=data)
    assert saved.status_code == 200
    item_id = saved.json()["item"]["id"]
    detail = service.client.get(f"/api/saved/{item_id}", headers=ALICE).json()["item"]
    assert detail["turns"][0]["season"] == seasons
    data["turns"][0]["season"] = "x" * 129
    assert (
        service.client.post("/api/saved", headers=ALICE, json=data).status_code == 422
    )
