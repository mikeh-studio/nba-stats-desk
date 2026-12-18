"""Disabled-by-default production composition with independently pinned authority.

The server supplies the exact project/control namespace and SourceAuthority.
Rehearsal receipts and caller-authored relation maps are never accepted.
"""

import json
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar

from starlette.responses import JSONResponse

from app.serving.control_cache import ControlCache
from app.serving.core_application import create_core_application
from app.serving.cutover import publication_token
from app.serving.production_workers import PublicationWorkers
from app.serving.publication import Resolver, ordered
from app.serving.publication_contract import digest, timestamp

# The player response reports durations only. Worker threads never publish
# table references, release identifiers or warehouse errors in this header.
PLAYER_TIMINGS: ContextVar[list[str] | None] = ContextVar(
    "player_timings", default=None
)


class ProductionApplication:
    production_reader = True

    def __init__(self, *, client, project, namespace, authority, cache_ttl=5):
        if not re.fullmatch(
            r"[a-z][a-z0-9-]{4,61}[a-z0-9]", project
        ) or not re.fullmatch(r"nba_core_[a-z0-9_]{3,64}", namespace):
            raise ValueError("untrusted production target")
        self.client, self.project, self.namespace = client, project, namespace
        self.authority, self.apps, self.lock = (
            authority,
            OrderedDict(),
            threading.Lock(),
        )
        self.controls = ControlCache(cache_ttl)
        self.workers = PublicationWorkers()

    query = Resolver.query

    def release(self, token):
        if token is None:
            return self.controls.get(
                "active",
                self._active_release,
                alias=lambda envelope: (
                    "release",
                    envelope["manifest"]["publication_id"],
                ),
            )
        return self.controls.get(("release", token), lambda: self._release(token))

    def _active_release(self):
        start = time.monotonic()
        control = f"{self.project}.{self.namespace}_control"
        rows = self.query(
            f"""SELECT p.active_id, r.eligible, r.revoked, r.manifest, r.manifest_digest, r.expires_at
                FROM `{control}.pointer` AS p
                LEFT JOIN `{control}.releases` AS r ON r.publication_id = p.active_id
                WHERE p.slot = 'main' LIMIT 2"""
        )
        if len(rows) != 1:
            raise ValueError("production pointer unavailable")
        envelope = self._validate_release(rows, rows[0]["active_id"])
        if (timings := PLAYER_TIMINGS.get()) is not None:
            timings.append(f"registry;dur={(time.monotonic() - start) * 1000:.0f}")
        return envelope

    def _release(self, token):
        from google.cloud import bigquery

        if not re.fullmatch(r"pub_[0-9a-f]{16}", token or ""):
            raise ValueError("invalid publication")
        rows = self.query(
            f"SELECT * FROM `{self.project}.{self.namespace}_control.releases` WHERE publication_id=@id",
            [bigquery.ScalarQueryParameter("id", "STRING", token)],
        )
        return self._validate_release(rows, token)

    def _validate_release(self, rows, token):
        if not re.fullmatch(r"pub_[0-9a-f]{16}", token or ""):
            raise ValueError("invalid publication")
        if (
            len(rows) != 1
            or rows[0]["eligible"] is not True
            or rows[0]["revoked"] is not False
        ):
            raise ValueError("production release unavailable")
        envelope = json.loads(rows[0]["manifest"])
        if digest(envelope) != rows[0]["manifest_digest"]:
            raise ValueError("production registry digest differs")
        manifest = envelope["manifest"]
        if manifest["publication_id"] != token:
            raise ValueError("production registry identity differs")
        # The registry and the certified freshness clock must agree, including
        # for explicitly pinned reads. The authority rechecks time on cache hits.
        if rows[0].get("expires_at") != timestamp(manifest["freshness"]["expires_at"]):
            raise ValueError("production registry expiry differs")
        for asset in manifest["assets"]:
            if (
                asset["relation"]
                != f"{self.project}.{self.namespace}_release_{token[4:]}.{asset['name']}"
            ):
                raise ValueError("production relation outside configured target")
        return envelope

    def tables(self, manifest):
        return self.controls.get(
            ("tables", digest(manifest)), lambda: self._tables(manifest)
        )

    def _tables(self, manifest):
        timings = PLAYER_TIMINGS.get()
        start = time.monotonic()

        def read(asset):
            asset_start = time.monotonic()
            table = self.client.get_table(asset["relation"], timeout=30)
            if (
                table.table_type != "SNAPSHOT"
                or table.num_rows != asset["rows"]
                or (
                    table.expires is not None
                    and table.expires < timestamp(manifest["freshness"]["expires_at"])
                )
            ):
                raise ValueError("production snapshot unavailable")
            return asset["name"], table, (time.monotonic() - asset_start) * 1000

        assets = manifest["assets"]
        if not assets:
            raise ValueError("production snapshot unavailable")
        # The release schema bounds the asset set. Keep concurrency bounded and
        # require every metadata read to pass before returning any table mapping.
        # Only table descriptors are fetched here. Content downloads below
        # retain their smaller worker limit.
        with ThreadPoolExecutor(max_workers=min(16, len(assets))) as pool:
            results = list(pool.map(read, assets))
        if timings is not None:
            timings.append(f"snapshots;dur={(time.monotonic() - start) * 1000:.0f}")
            timings.extend(
                f"snapshot_{i};dur={elapsed:.0f}"
                for i, (_, _, elapsed) in enumerate(results)
            )
        return {name: table for name, table, _ in results}

    def application(self, token):
        # Fail closed before warehouse reads, but never prevent legacy startup.
        start = time.monotonic()
        self.authority.policy("serving")
        if (timings := PLAYER_TIMINGS.get()) is not None:
            timings.append(f"source;dur={(time.monotonic() - start) * 1000:.0f}")
        envelope = self.release(token)
        manifest, binding = envelope["manifest"], envelope["binding"]
        key = (
            manifest["publication_id"],
            digest(envelope),
            manifest["input_fingerprint"],
            digest(manifest["scope"]),
        )
        with self.lock:
            if key not in self.apps:
                # Validate the exact manifest and binding before any asset read;
                # cached apps repeat this validation in their request gate.
                self.authority.check(manifest, binding)
                tables = self.tables(manifest)
                metadata = {name: table.etag for name, table in tables.items()}

                def read_asset(asset):
                    name = asset["name"]
                    rows = ordered(
                        name,
                        self.client.list_rows(
                            tables[name], max_results=asset["rows"] + 1
                        ),
                    )
                    if len(rows) != asset["rows"] or digest(rows) != asset["digest"]:
                        raise ValueError("production content differs")
                    return name, rows

                # Read immutable assets concurrently, but do not cache or serve
                # anything until every bounded read and digest check succeeds.
                assets = manifest["assets"]
                with ThreadPoolExecutor(max_workers=min(6, len(assets))) as pool:
                    models = dict(pool.map(read_asset, assets))
                accepted = dict(
                    status="accepted",
                    authority_scope="offline_model_validation_only",
                    runtime_eligible=False,
                    scope=manifest["scope"],
                    games=models["accepted_game_results"],
                    appearances=models["accepted_player_appearances"],
                    participants=models["participant_manifest"],
                    players=models["dim_player"],
                    teams=models["dim_team"],
                )
                bundle = dict(
                    manifest=manifest, binding=binding, accepted=accepted, models=models
                )

                def authorize(*_):
                    try:
                        if self.release(manifest["publication_id"]) != envelope:
                            raise ValueError("pinned production release changed")
                        if {
                            n: t.etag for n, t in self.tables(manifest).items()
                        } != metadata:
                            raise ValueError("production snapshot replaced")
                        return True
                    except Exception as exc:
                        raise ValueError("production release unavailable") from exc

                self.apps[key] = create_core_application(
                    bundle,
                    expected_digest=digest(bundle),
                    clock=self.authority.clock,
                    authorize=authorize,
                    production_authority=self.authority,
                    run_blocking=self.workers.run,
                )
                while len(self.apps) > 2:
                    self.apps.popitem(last=False)
            self.apps.move_to_end(key)
            return self.apps[key]

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        await self.workers.serve(self.serve_http, scope, receive, send)

    async def serve_http(self, scope, receive, send):
        try:
            app = await self.workers.run(self.application, publication_token(scope))
        except Exception:
            return await JSONResponse(
                {"detail": "publication unavailable; refresh the flow"}, status_code=503
            )(scope, receive, send)
        await app(scope, receive, send)
