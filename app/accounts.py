"""Firebase Google sessions and the signed-in Ask library."""

import os
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import timedelta
from typing import Annotated, Any, TypeVar
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool

from app import following
from app import saved_library as library

SESSION_COOKIE = "__Host-ask_session"
SESSION_AGE = timedelta(days=7)
AUTH_TIME_SKEW_SECONDS = 5
NO_STORE = "private, no-store"
_init_lock = threading.Lock()
T = TypeVar("T", bound=library.InputModel)


def _public_config() -> dict[str, str] | None:
    fields = {
        "apiKey": "API_KEY",
        "projectId": "PROJECT_ID",
        "authDomain": "AUTH_DOMAIN",
        "appId": "APP_ID",
    }
    values = {
        key: os.getenv("NBA_FIREBASE_" + setting, "").strip()
        for key, setting in fields.items()
    }
    if not all(values.values()) or not _origins():
        return None
    return values


def _origins() -> set[str]:
    result = set()
    for entry in os.getenv("NBA_ACCOUNT_ORIGINS", "").split(","):
        origin = entry.strip().rstrip("/")
        try:
            url = urlsplit(origin)
            if (
                not url.hostname
                or url.username
                or url.password
                or origin != f"{url.scheme}://{url.netloc}"
            ):
                continue
            if url.scheme == "https" or (
                url.scheme == "http"
                and url.hostname in {"localhost", "127.0.0.1", "::1"}
            ):
                result.add(origin)
        except ValueError:
            continue
    return result


def require_account_write(request: Request) -> None:
    origins = request.headers.getlist("origin")
    hosts = request.headers.getlist("host")
    # The configured Origin carries the public TLS scheme even when the app
    # sees plain HTTP behind a TLS-terminating proxy. Forwarded hosts are ignored.
    if not (
        len(origins) == len(hosts) == 1
        and origins[0] in _origins()
        and urlsplit(origins[0]).netloc == hosts[0]
        and request.headers.getlist("sec-fetch-site") in ([], ["same-origin"])
        and request.headers.getlist("x-requested-with") == ["NBA Stats Desk"]
    ):
        raise HTTPException(403, "Use the account controls on this site.")


def _clear_cookie(response: Response) -> None:
    response.delete_cookie(
        SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax"
    )


class AccountRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                if request.method not in {"GET", "HEAD"}:
                    require_account_write(request)
                response = await handler(request)
            except HTTPException as error:
                response = JSONResponse(
                    {"detail": error.detail},
                    status_code=error.status_code,
                    headers=error.headers,
                )
            except RequestValidationError:
                response = JSONResponse(
                    {"detail": "Invalid account request."}, status_code=422
                )
            response.headers["Cache-Control"] = NO_STORE
            if getattr(request.state, "invalid_account_cookie", False):
                _clear_cookie(response)
            return response

        return handle


router = APIRouter(route_class=AccountRoute)


@contextmanager
def _service():
    try:
        yield
    except HTTPException:
        raise
    except Exception:
        # Provider exceptions can include claims, request content or private
        # resource names. The external response is deliberately constant.
        raise HTTPException(
            503, "Account service is temporarily unavailable."
        ) from None


def _firebase_app():
    import firebase_admin

    config = _public_config()
    if (
        config is None
        or os.getenv("FIREBASE_AUTH_EMULATOR_HOST")
        or os.getenv("FIRESTORE_EMULATOR_HOST")
    ):
        raise HTTPException(503, "Account service is unavailable.")
    with _init_lock:
        try:
            return firebase_admin.get_app("ask-accounts")
        except ValueError:
            return firebase_admin.initialize_app(
                options={"projectId": config["projectId"], "httpTimeout": 10},
                name="ask-accounts",
            )


def account_firestore():
    from firebase_admin import firestore

    return firestore.client(app=_firebase_app())


def _google_user(claims: dict) -> dict | None:
    uid = claims.get("uid")
    if (
        not isinstance(uid, str)
        or not 0 < len(uid) <= 128
        or uid == "@guest"
        or claims.get("firebase", {}).get("sign_in_provider") != "google.com"
    ):
        return None
    return {
        "uid": uid,
        "name": claims.get("name", ""),
        "email": claims.get("email", ""),
    }


def _verify_cookie(cookie: str):
    from firebase_admin import auth

    try:
        claims = auth.verify_session_cookie(
            cookie, check_revoked=True, app=_firebase_app()
        )
        user = _google_user(claims)
        # Keep the verified tenant marker server-side. A project-scoped
        # workspace must never accept a tenant-local subject with the same UID.
        if user and "tenant" in claims.get("firebase", {}):
            user["_tenant_scoped"] = True
        return user
    except auth.CertificateFetchError:
        raise
    except (
        auth.InvalidSessionCookieError,
        auth.RevokedSessionCookieError,
        auth.UserDisabledError,
        auth.UserNotFoundError,
        ValueError,
    ):
        return None


def _account_user(request: Request) -> dict | None:
    if hasattr(request.state, "account_user"):
        return request.state.account_user
    cookie = request.cookies.get(SESSION_COOKIE)
    user = None
    if cookie and _public_config():
        with _service():
            user = _verify_cookie(cookie) if len(cookie) <= 8192 else None
    request.state.invalid_account_cookie = bool(cookie and not user)
    request.state.account_user = user
    return user


def account_uid(request: Request) -> str | None:
    """Verified owner for the current request. This blocking call is request-cached."""
    user = _account_user(request)
    return user["uid"] if user else None


def _bound_uid(request: Request) -> str:
    uid = account_uid(request)
    if not uid:
        raise HTTPException(401, "Sign in to access your account.")
    if request.headers.getlist("x-ask-account") != [uid]:
        raise HTTPException(
            409, "Your signed-in account changed. Refresh and try again."
        )
    return uid


def _state(user: dict | None) -> dict:
    config = _public_config()
    if user and "_tenant_scoped" in user:
        user = {k: v for k, v in user.items() if k != "_tenant_scoped"}
    return {"enabled": bool(config), "firebase": config, "user": user}


class LoginInput(library.InputModel):
    id_token: str = Field(min_length=1, max_length=16000)


class SavedSearch(library.InputModel):
    q: str = Field(default="", max_length=200)
    kind: library.Kind | None = None
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=100)


class LogoutInput(library.InputModel):
    all_devices: bool = False


async def _read_input(request: Request, model: type[T], limit: int) -> T:
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "application/json"
    ):
        raise HTTPException(415, "Send application/json.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, "The request exceeds the size limit.")
        data.extend(chunk)
    try:
        return model.model_validate_json(data)
    except ValidationError:
        raise HTTPException(
            422, "Invalid fields or content exceeds the allowed limits."
        ) from None


def _new_session(token: str):
    from firebase_admin import auth

    app = _firebase_app()
    try:
        # SDK validates signature, issuer, audience and expiration against the
        # explicitly configured project. Recent auth_time prevents an aged ID
        # token from being exchanged for a fresh long-lived session.
        claims = auth.verify_id_token(token, app=app, check_revoked=True)
        user = _google_user(claims)
        if not user:
            raise HTTPException(401, "Sign in with Google.")
        auth_time = claims.get("auth_time")
        # Tolerate small differences in the verified authentication timestamp
        # without extending token validity or accepting older sign-ins.
        if (
            type(auth_time) is not int
            or not -AUTH_TIME_SKEW_SECONDS <= time.time() - auth_time <= 300
        ):
            raise HTTPException(401, "Sign in again to start a session.")
        cookie = auth.create_session_cookie(token, expires_in=SESSION_AGE, app=app)
        return user, cookie
    except auth.CertificateFetchError:
        raise
    except (
        auth.InvalidIdTokenError,
        auth.RevokedIdTokenError,
        auth.UserDisabledError,
        auth.UserNotFoundError,
        ValueError,
    ):
        raise HTTPException(401, "Sign in again with Google.") from None


@router.get("/api/account")
def account(request: Request):
    return _state(_account_user(request))


@router.post("/api/account/login")
async def login(request: Request, response: Response):
    if not _public_config():
        raise HTTPException(503, "Google sign-in is unavailable.")
    body = await _read_input(request, LoginInput, 16384)
    with _service():
        user, cookie = await run_in_threadpool(_new_session, body.id_token)
    response.set_cookie(
        SESSION_COOKIE,
        cookie,
        max_age=int(SESSION_AGE.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return _state(user)


def _revoke(uid: str):
    from firebase_admin import auth

    auth.revoke_refresh_tokens(uid, app=_firebase_app())


@router.post("/api/account/logout")
async def logout(request: Request, response: Response):
    body = await _read_input(request, LogoutInput, 256)
    user = await run_in_threadpool(_account_user, request)
    if user:
        uid = _bound_uid(request)
        if body.all_devices:
            with _service():
                await run_in_threadpool(_revoke, uid)
    _clear_cookie(response)
    return _state(None)


ItemId = Annotated[str, Path(pattern=r"^[a-f0-9]{64}$", min_length=64, max_length=64)]
Owner = Annotated[str, Depends(_bound_uid)]


def _storage_call(operation: Callable[..., Any], *args):
    with _service():
        return operation(account_firestore(), *args)


@router.get("/api/following")
def list_following(uid: Owner):
    return _storage_call(following.list_players, uid)


@router.post("/api/following")
async def set_following(request: Request, uid: Owner):
    change = await _read_input(request, following.FollowInput, 1024)
    return await run_in_threadpool(_storage_call, following.set_following, uid, change)


@router.post("/api/saved")
async def save(request: Request, uid: Owner):
    content = await _read_input(request, library.SavedInput, library.MAX_ITEM_BYTES)
    item = await run_in_threadpool(_storage_call, library.save_snapshot, uid, content)
    return {"item": item}


@router.get("/api/saved")
def list_saved(
    request: Request,
    uid: Owner,
    kind: library.Kind | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100),
):
    if "q" in request.query_params:
        raise HTTPException(422, "Use the search endpoint for private queries.")
    return _storage_call(library.list_snapshots, uid, "", kind, limit, offset)


@router.post("/api/saved/search")
async def search_saved(request: Request, uid: Owner):
    # Private free-text searches belong in the body, outside access-log URLs.
    body = await _read_input(request, SavedSearch, 4096)
    return await run_in_threadpool(
        _storage_call,
        library.list_snapshots,
        uid,
        body.q,
        body.kind,
        body.limit,
        body.offset,
    )


@router.get("/api/saved/{item_id}")
def get_saved(uid: Owner, item_id: ItemId):
    return {"item": _storage_call(library.read_snapshot, uid, item_id)}


@router.delete("/api/saved/{item_id}", status_code=204)
def delete_saved(uid: Owner, item_id: ItemId):
    _storage_call(library.delete_snapshot, uid, item_id)
    return Response(status_code=204)
