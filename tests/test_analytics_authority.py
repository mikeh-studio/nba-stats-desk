"""Check the historical API against the serving and snapshot readers."""

import json
import os
from collections import OrderedDict
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from app import main
from app.agent.semantic_source import snapshot_digest
from app.config import ASK_SERVING_FAMILIES, get_settings
from fastapi.testclient import TestClient
from tests.test_analytics import sample
from tests.test_ask_serving_graduation import NOW, make_prepared, warehouse
from tests.test_semantic_migration import settings
from tests.test_serving_routing import Facts


@pytest.fixture
def query(monkeypatch):
    monkeypatch.setattr(main, "_ANALYTICS_ARCHIVES", OrderedDict())
    client = TestClient(main.app)

    def request(metric="pts"):
        scope = dict(season="2024-25", player_id=1)
        response = client.post(
            "/api/analytics/query", json=dict(metric=metric, scope=scope)
        )
        assert response.status_code == 200
        return response.json()["results"][0]

    return request


@pytest.mark.parametrize("change", ["expiry", "withdrawal"])
def test_analytics_serving_authority(query, tmp_path, monkeypatch, change):
    evidence, pub = make_prepared()
    now = [NOW + timedelta(seconds=299)]
    serving = warehouse(tmp_path, Facts(evidence), pub, "serve", clock=lambda: now[0])
    config = replace(
        settings(),
        ask_serving_mode="serve",
        ask_serving_reference_path=str(serving.path),
        ask_serving_families=ASK_SERVING_FAMILIES,
        agent_cache_ttl_seconds=300,
    )
    repo = SimpleNamespace(_governed_warehouse=serving, settings=config)
    monkeypatch.setattr(main, "_warehouse_repository", lambda _: repo)
    monkeypatch.setitem(main.app.dependency_overrides, get_settings, lambda: config)
    assert query()["status"] == "ok"
    if change == "withdrawal":
        serving.path.unlink()
    else:
        now[0] += timedelta(seconds=2)
    warm = query()
    assert warm["status"] == "unavailable"
    assert "value" not in warm


def test_analytics_snapshot_refresh_preserving_mtime(query, tmp_path, monkeypatch):
    path = tmp_path / "archive.json"
    config = replace(
        settings(), research_snapshot_path=str(path), agent_cache_ttl_seconds=300
    )
    monkeypatch.setitem(main.app.dependency_overrides, get_settings, lambda: config)

    def write(assists):
        rows = sample().rows
        rows[0]["ast"] = assists
        rows[2]["ast"] = 1
        coverage = dict(
            season="2024-25", phase="Regular Season", rows=3, data_through="2024-11-03"
        )
        data = dict(rows=rows, sources=["test"], coverage=[coverage])
        data["sha256"] = snapshot_digest(data)
        path.write_text(json.dumps(data))
        return data["sha256"]

    first = write(8)
    old = path.stat()
    assert query("ast_to")["release_id"] == first
    second = write(2)
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert path.stat().st_size == old.st_size
    assert first != second
    warm = query("ast_to")
    assert warm["release_id"] == second
    assert warm["display"] == "1.400"


def test_snapshot_changed_during_load_is_not_cached(tmp_path, monkeypatch):
    from app.agent.semantics import SemanticError

    path = tmp_path / "snapshot.json"
    path.write_text("old")
    config = replace(
        settings(), research_snapshot_path=str(path), agent_cache_ttl_seconds=300
    )
    monkeypatch.setattr(main, "_ANALYTICS_ARCHIVES", OrderedDict())

    def change_file(*_):
        replacement = tmp_path / "new.json"
        replacement.write_text("new")
        replacement.replace(path)
        return sample()

    monkeypatch.setattr(main, "load_research_evidence", change_file)
    with pytest.raises(SemanticError, match="Snapshot changed"):
        main._analytics_archive_evidence(config, None, "2024-25")
    assert not main._ANALYTICS_ARCHIVES
