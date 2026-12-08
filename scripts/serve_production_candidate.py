"""Explicit production composition; importing main.app keeps the legacy default.

Operator config and independently controlled authority files must be mounted
read-only. No .env files, implicit target, or automatic scheduler activation.
"""

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["PYTHON_DOTENV_DISABLED"] = "1"


def compose_legacy(app, config):
    """Preserve the existing, loopback-restricted Jobs monitor when configured."""
    if "jobs_state_dir" not in config:
        return app
    from app.jobs import create_jobs_app
    from fastapi import FastAPI

    @asynccontextmanager
    async def legacy_lifespan(_):
        async with app.router.lifespan_context(app):
            yield

    combined = FastAPI(lifespan=legacy_lifespan)
    combined.mount(
        "/jobs-monitor",
        create_jobs_app(
            config["jobs_state_dir"], snapshot_root=config.get("jobs_snapshot_root")
        ),
    )
    app.state.jobs_monitor_enabled = True
    combined.mount("/", app)
    return combined


def _refresh_player_controls(mode, authority, scope):
    if mode() == "production":
        authority.policy("serving")
        authority.authorize_scope("serving", scope)


def attach_publication(app, core, mode, *, prewarm=False, warm_player_extras=None):
    """Expose verified publication data alongside the existing app's own data."""
    from anyio.from_thread import BlockingPortal
    from app.serving.production_workers import PublicationWorkers
    from fastapi import HTTPException
    from starlette.responses import JSONResponse

    workers = PublicationWorkers()
    recent_player_scope = None
    # The verified Core reader supplies the publication reference for this path.
    # Off and shadow retain its governed fact execution for immediate rollback.
    wire_mode = os.getenv("ASK_SERVING_MODE")
    core_mode = os.getenv("ASK_PUBLICATION_SERVING_MODE") or wire_mode or "serve"
    if core_mode not in {"off", "shadow", "serve"}:
        raise ValueError("Publication serving mode must be off, shadow or serve")
    if wire_mode in {"serve", "shadow"} and not os.getenv("ASK_SERVING_REFERENCE_PATH"):
        # This launcher has a Core reader. Route the override to Core before
        # the legacy app resolves its independent Wire settings.
        os.environ["ASK_PUBLICATION_SERVING_MODE"] = core_mode
        os.environ["ASK_SERVING_MODE"] = "off"

    async def publication(scope, receive, send):
        return await workers.serve(serve, scope, receive, send)

    async def serve(scope, receive, send):
        try:
            current_mode = await workers.run(mode)
        except (OSError, ValueError, KeyError, TypeError):
            current_mode = None
        if current_mode == "legacy":
            return await JSONResponse(
                {"detail": "production publication disabled"}, status_code=409
            )(scope, receive, send)
        if current_mode != "production":
            return await JSONResponse(
                {"detail": "production publication unavailable"}, status_code=503
            )(scope, receive, send)
        return await core(scope, receive, send)

    def read_leaders():
        current_mode = mode()
        if current_mode == "legacy":
            return None
        if current_mode != "production":
            raise ValueError("Production publication unavailable")
        envelope = core.release(None)
        manifest = envelope["manifest"]
        from app.seasons import DEFAULT_SEASON

        if manifest["scope"]["season"] != DEFAULT_SEASON:
            raise ValueError("Active publication does not cover the selected season")
        answer = core.application(
            manifest["publication_id"]
        ).state.three_point_leaders()
        if mode() != "production" or core.release(None) != envelope:
            raise ValueError("Active publication changed during the request")
        if core.authority.check(manifest, envelope["binding"]) is not True:
            raise ValueError("Production release authority unavailable")
        return answer

    def read_ask_publication(publication_id):
        from app.seasons import DEFAULT_SEASON

        current_mode = mode()
        if current_mode == "legacy" and publication_id is None:
            return None
        if current_mode != "production":
            raise ValueError("Production publication unavailable")
        source = core.application(publication_id).state.ask_publication_source()
        if source.season != DEFAULT_SEASON:
            raise ValueError("Publication does not cover the active season")
        # A pinned read also serves as the final check before delivering Ask facts.
        if publication_id is not None and mode() != "production":
            raise ValueError("Production publication disabled during the request")
        return source

    def read_published_player(player_id, season, publication_id):
        nonlocal recent_player_scope
        player = core.application(publication_id).state.published_player(
            player_id, season
        )
        if mode() != "production" or (
            publication_id is not None and player["publication_id"] != publication_id
        ):
            raise ValueError("Production publication changed during the request")
        recent_player_scope = time.monotonic(), player["scope"]
        return player

    def read_published_search(query, season):
        nonlocal recent_player_scope
        result = core.application(None).state.published_search(query, season)
        if mode() != "production":
            raise ValueError("Production publication changed during the request")
        recent_player_scope = time.monotonic(), result["scope"]
        return result

    async def bounded_read(reader, *args):
        # JSON and streaming Ask both call from synchronous workers. Cold loads
        # share the publication core's admission and offload limits with HTTP.
        budget = core.workers
        budget.requests.acquire_nowait()
        try:
            return await budget.run(reader, *args)
        finally:
            budget.requests.release()

    portal = None
    previous_lifespan = app.router.lifespan_context

    async def refresh_while_browsing():
        nonlocal recent_player_scope
        while True:
            await asyncio.sleep(5)
            viewed = recent_player_scope
            if viewed is None or time.monotonic() - viewed[0] >= 90:
                continue
            try:
                # The source and mode readers share their ordinary short leases.
                # This path never reads a BigQuery pointer, snapshot, or player.
                await bounded_read(
                    _refresh_player_controls, mode, core.authority, viewed[1]
                )
            except Exception:
                # A later verified visit can resume warming after a failure.
                if recent_player_scope is viewed:
                    recent_player_scope = None

    @asynccontextmanager
    async def publication_lifespan(application):
        nonlocal portal
        async with previous_lifespan(application) as state, BlockingPortal() as active:
            portal = active
            refresher = None

            try:
                if prewarm:
                    try:
                        await bounded_read(warm_release)
                    except Exception:
                        logging.getLogger(__name__).warning(
                            "Publication prewarm unavailable", exc_info=True
                        )
                    refresher = asyncio.create_task(refresh_while_browsing())
                yield state
            finally:
                portal = None
                if refresher is not None:
                    refresher.cancel()
                    await asyncio.gather(refresher, return_exceptions=True)

    def warm_release():
        from app.seasons import DEFAULT_SEASON

        if mode() != "production":
            return
        # Materialization can outlast the mutable control leases. Exercise the
        # player gate on the current release again immediately before readiness.
        roster = core.application(None).state.season_player_ids(DEFAULT_SEASON)
        if warm_player_extras is not None and mode() == "production":
            try:
                warm_player_extras(roster)
            except Exception:
                logging.getLogger(__name__).warning(
                    "Player extras prewarm unavailable", exc_info=True
                )
        if mode() == "production":
            core.application(None).state.season_player_ids(DEFAULT_SEASON)

    def active_leaders():
        active = portal
        if active is None:
            raise ValueError("Publication reader unavailable")
        try:
            return active.call(bounded_read, read_leaders)
        except Exception as exc:
            raise ValueError("Publication reader unavailable") from exc

    def read_bounded(reader, *args):
        active = portal
        if active is None:
            raise ValueError("Publication reader unavailable")
        try:
            return active.call(bounded_read, reader, *args)
        except Exception as exc:
            raise ValueError("Publication reader unavailable") from exc

    async def publication_player(player_id, season, publication_id):
        return await publication_read(
            read_published_player, player_id, season, publication_id
        )

    async def publication_read(reader, *args):
        try:
            return await bounded_read(reader, *args)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise
            raise ValueError("Publication reader unavailable") from exc
        except Exception as exc:
            raise ValueError("Publication reader unavailable") from exc

    async def publication_search(query, season):
        return await publication_read(read_published_search, query, season)

    async def publication_player_mode():
        try:
            return await bounded_read(mode)
        except Exception:
            return None

    app.router.lifespan_context = publication_lifespan
    app.state.publication_player = publication_player
    app.state.publication_search = publication_search
    app.state.publication_player_mode = publication_player_mode
    app.state.active_three_point_leaders = active_leaders
    app.state.ask_publication_source = lambda publication_id: read_bounded(
        read_ask_publication, publication_id
    )
    app.state.ask_publication_serving_mode = core_mode
    app.mount("/publication-core", publication)
    app.state.production_publication_enabled = True


def create(config_path):
    return create_config(json.loads(Path(config_path).read_text()))


def create_config(config):
    from app.main import app as legacy
    from app.serving.production_application import ProductionApplication
    from app.serving.source_authority import ProviderAuthorities, SourceAuthority
    from google.cloud import bigquery

    def clock():
        return datetime.now(timezone.utc).isoformat()

    if "source_authorities" in config:
        authorities = {
            provider: SourceAuthority(
                policy_path=entry["policy_path"],
                policy_digest=entry["policy_digest"],
                registry_path=entry["registry_path"],
                clock=clock,
                cache_ttl=30,
            )
            for provider, entry in config["source_authorities"].items()
        }
        authority = ProviderAuthorities(authorities, clock=clock)
    else:
        authority = SourceAuthority(
            policy_path=config["policy_path"],
            policy_digest=config["policy_digest"],
            registry_path=config["registry_path"],
            clock=clock,
            cache_ttl=30,
        )
    release_client = bigquery.Client(project=config["project"])
    if hasattr(release_client, "default_job_creation_mode"):
        release_client.default_job_creation_mode = "JOB_CREATION_OPTIONAL"
    core = ProductionApplication(
        client=release_client,
        project=config["project"],
        namespace=config["namespace"],
        authority=authority,
    )
    # Reuse the generation-pinned, bounded GCS control reader used for source
    # controls; local paths remain supported for explicitly local operation.
    mode_reader = SourceAuthority(
        policy_path=config["mode_path"],
        policy_digest="",
        registry_path=config["mode_path"],
        clock=clock,
        cache_ttl=30,
    )

    def warm_player_extras(roster):
        from app.agent.runtime_policy import get_runtime_policy
        from app.main import (
            PLAYER_DETAIL_CACHE_TTL_SECONDS,
            _warehouse_repository,
            get_settings,
        )

        if get_runtime_policy() is None:
            _warehouse_repository(get_settings()).prewarm_player_extras(
                roster, PLAYER_DETAIL_CACHE_TTL_SECONDS
            )

    attach_publication(
        legacy,
        core,
        lambda: mode_reader.read_document(mode_reader.policy_path)["mode"],
        prewarm=True,
        warm_player_extras=warm_player_extras,
    )
    return compose_legacy(legacy, config)


if __name__ == "__main__":
    import uvicorn

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", required=True, type=Path)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8036)
    a = p.parse_args()
    uvicorn.run(create(a.config), host=a.host, port=a.port, proxy_headers=False)
