"""Compile the fixed archive models into a reviewed, create-only staging plan."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from app.agent.analytics_sql import generate
from jinja2 import Environment, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
MODELS = ("release_status", "fct_team_game", "fct_player_game")
CHECKS = (
    "analytics_grain",
    "analytics_components",
    "analytics_reconcile",
    "analytics_inventory",
    "analytics_seasons",
)
SOURCES = {
    "release_selection",
    "release_games",
    "team_game",
    "player_game_2023_24",
    "player_game_2024_25",
    "player_game_2025_26",
}


def validate_project(project):
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
        raise ValueError("invalid BigQuery project")


def source(name):
    if name in MODELS:
        return ROOT / f"dbt/models/analytics/{name}.sql"
    if name in CHECKS:
        return ROOT / f"dbt/tests/{name}.sql"
    raise ValueError("unapproved node")


def render(name, project):
    validate_project(project)

    def ref(model):
        if model not in MODELS:
            raise ValueError("unapproved dependency")
        return f"`{project}.nba_analytics.{model}`"

    def qualify(match):
        if match[1] not in SOURCES:
            raise ValueError("unapproved archive source")
        return f"`{project}.nba_archive.{match[1]}`"

    sql = (
        Environment(undefined=StrictUndefined)
        .from_string(source(name).read_text())
        .render(
            config=lambda **kw: "",
            var=lambda key, default: key == "enable_archive_analytics",
            ref=ref,
        )
        .strip()
    )
    sql = re.sub(r"`nba_archive\.([a-z0-9_]+)`", qualify, sql)
    if ";" in sql or any(
        not ident.startswith(project + ".") for ident in re.findall("`([^`]+)`", sql)
    ):
        raise ValueError("unexpected SQL target")
    return sql


def plan(manifest, project):
    validate_project(project)
    steps = []
    for name in (*MODELS, *CHECKS):
        kind = "model" if name in MODELS else "test"
        node = manifest["nodes"][f"{kind}.nba_warehouse.{name}"]
        if (
            node["database"] != project
            or node["alias"] != name
            or node["original_file_path"] != str(source(name).relative_to(ROOT))
            or node["raw_code"].strip() != source(name).read_text().strip()
            or (
                kind == "model"
                and (
                    node["schema"] != "nba_analytics"
                    or node["config"]["materialized"] != "view"
                    or node["relation_name"] != f"`{project}`.`nba_analytics`.`{name}`"
                )
            )
        ):
            raise ValueError(f"stale or misplaced node {name}")
        sql = render(name, project)
        if kind == "model":
            sql = f"CREATE VIEW `{project}.nba_analytics.{name}` AS\n{sql}"
        else:
            sql = f"SELECT COUNT(*) AS violations FROM (\n{sql}\n)"
        steps.append(dict(name=name, kind=kind, sql=sql))
    generated = generate()
    if any((ROOT / p).read_text() != body for p, body in generated.items()):
        raise ValueError("regenerate metric artifacts before installation")
    routine = generated["contracts/player_metric.sql"].replace(
        "CREATE OR REPLACE", "CREATE", 1
    )
    routine = re.sub(
        r"nba_analytics\.(player_metric|release_status|fct_player_game)\b",
        lambda m: f"`{project}.{m[0]}`",
        routine,
    )
    steps.append(dict(name="player_metric", kind="routine", sql=routine))
    return steps


def fingerprint(steps):
    return hashlib.sha256(json.dumps(steps, sort_keys=True).encode()).hexdigest()


def install(client, manifest, *, approved, cap):
    from google.cloud import bigquery

    # The billing project alone cannot constrain fully qualified DDL targets.
    # Reconstruct the exact allowlisted statements for this client at execution.
    steps = plan(manifest, client.project)
    if (
        not client.project.endswith("-sandbox")
        or approved != fingerprint(steps)
        or cap <= 0
    ):
        raise ValueError("require reviewed staging project, plan digest and job cap")
    receipts = []
    for step in steps:
        config = bigquery.QueryJobConfig(
            maximum_bytes_billed=cap, use_query_cache=False
        )
        job = client.query(step["sql"], job_config=config, location="US")
        rows = list(job.result(timeout=180))
        if step["kind"] == "test" and (len(rows) != 1 or rows[0]["violations"] != 0):
            raise ValueError("archive check failed: " + step["name"])
        receipts.append(
            dict(name=step["name"], job=job.job_id, billed_bytes=job.total_bytes_billed)
        )
    return receipts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--install-sandbox", metavar="APPROVED_PLAN_SHA256")
    parser.add_argument("--job-byte-cap", type=int, default=0)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    steps = plan(manifest, args.project)
    result = {"sha256": fingerprint(steps), "steps": steps}
    if args.install_sandbox is not None:
        if args.install_sandbox != result["sha256"]:
            parser.error("an approved plan digest is required")
        from google.cloud import bigquery

        result["receipts"] = install(
            bigquery.Client(project=args.project),
            manifest,
            approved=args.install_sandbox,
            cap=args.job_byte_cap,
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
