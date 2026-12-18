"""Render offline BigQuery deployment SQL. Client input is never SQL."""

import ast
import json
import re
from pathlib import Path

from app.agent.formulas import _parse_formula
from app.agent.semantics import COMPONENTS, load_contract
from app.agent.serving_contract import metric_matrix


def expression(formula):
    def render(node):
        if isinstance(node, ast.Name) and node.id in COMPONENTS:
            return f"SUM({node.id})"
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return str(node.value)
        if isinstance(node, ast.UnaryOp):
            return ("-" if isinstance(node.op, ast.USub) else "+") + render(
                node.operand
            )
        if isinstance(node, ast.BinOp):
            op = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}[
                type(node.op)
            ]
            right = render(node.right)
            if op == "/":
                right = f"NULLIF({right},0)"
            return f"({render(node.left)} {op} {right})"
        raise ValueError("Unknown formula component")

    return render(_parse_formula(formula).body)


def projection(m, aggregation):
    if aggregation not in m.aggregations:
        raise ValueError("Unsupported aggregation")
    valid = (
        " AND ".join(f"{field} IS NOT NULL" for field in sorted(m.components)) or "TRUE"
    )
    numerator = "COUNT(*)" if m.key == "gp" else expression(m.numerator)
    denominator = (
        expression(m.denominator)
        if m.denominator
        else "COUNT(*)"
        if aggregation == "average"
        else "NULL"
    )
    return f"SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN {numerator} END AS numerator, CASE WHEN COUNT(*)>0 THEN {denominator} END AS denominator FROM scoped WHERE {valid}"


def table_function(contract=None):
    branches = []
    for m in (contract or load_contract()).metrics.values():
        if not re.fullmatch("[a-z][a-z0-9_]*", m.key):
            raise ValueError("Invalid key")
        for agg in m.aggregations:
            branches.append(
                f"SELECT '{m.key}' AS metric_key, '{agg}' AS aggregation, {m.version} AS metric_version, t.* FROM ({projection(m, agg)}) t"
            )
    sql = "\nUNION ALL\n".join(branches)
    return f"""CREATE OR REPLACE TABLE FUNCTION nba_analytics.player_metric(
  p_metric STRING,p_aggregation STRING,p_player INT64,p_season STRING,p_phase STRING,p_first DATE,p_last DATE)
AS (
WITH phase_start AS (
  SELECT season,season_type,release_id,MIN(game_date) first_game
  FROM nba_analytics.fct_player_game WHERE season=p_season AND season_type=p_phase
  GROUP BY season,season_type,release_id
), authority AS (
  SELECT s.* FROM nba_analytics.release_status s JOIN phase_start USING(season,season_type,release_id)
  WHERE season=p_season AND season_type=p_phase
  AND ((p_first IS NULL AND p_last IS NULL)
    OR (p_first<=p_last AND p_last<=data_through AND p_first>=coverage_start AND p_first>=first_game))
), scoped AS (
  SELECT f.* FROM nba_analytics.fct_player_game f JOIN authority a USING(season,season_type,release_id)
  WHERE player_id=p_player AND game_date BETWEEN COALESCE(p_first,a.coverage_start) AND COALESCE(p_last,a.data_through)
), computed AS (
{sql}
), selected AS (
  SELECT * FROM computed WHERE metric_key=p_metric AND aggregation=p_aggregation
), result AS (
  SELECT a.release_id,a.data_through,c.metric_version,c.numerator,c.denominator,c.valid_games,
    (SELECT COUNT(*) FROM scoped) observed_games,
    CASE WHEN p_aggregation='total' THEN c.numerator ELSE SAFE_DIVIDE(c.numerator,c.denominator) END AS value
  FROM (SELECT 1 AS anchor) LEFT JOIN authority a ON TRUE LEFT JOIN selected c ON TRUE
)
SELECT CASE WHEN value IS NULL THEN 'unavailable' WHEN valid_games<observed_games THEN 'partial' ELSE 'ok' END AS status,
  result.* FROM result
);
"""


def generate(contract=None):
    return {
        "contracts/ask_serving_metrics.json": json.dumps(
            metric_matrix(contract), indent=2
        )
        + "\n",
        "contracts/player_metric.sql": table_function(contract),
    }


if __name__ == "__main__":
    for path, body in generate().items():
        Path(path).write_text(body)
