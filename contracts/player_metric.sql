CREATE OR REPLACE TABLE FUNCTION nba_analytics.player_metric(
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
SELECT 'gp' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE TRUE) t
UNION ALL
SELECT 'pts' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(pts) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE pts IS NOT NULL) t
UNION ALL
SELECT 'pts' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(pts) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE pts IS NOT NULL) t
UNION ALL
SELECT 'reb' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(reb) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE reb IS NOT NULL) t
UNION ALL
SELECT 'reb' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(reb) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE reb IS NOT NULL) t
UNION ALL
SELECT 'oreb' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(oreb) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE oreb IS NOT NULL) t
UNION ALL
SELECT 'oreb' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(oreb) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE oreb IS NOT NULL) t
UNION ALL
SELECT 'dreb' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(dreb) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE dreb IS NOT NULL) t
UNION ALL
SELECT 'dreb' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(dreb) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE dreb IS NOT NULL) t
UNION ALL
SELECT 'pf' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(pf) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE pf IS NOT NULL) t
UNION ALL
SELECT 'pf' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(pf) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE pf IS NOT NULL) t
UNION ALL
SELECT 'ast' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(ast) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE ast IS NOT NULL) t
UNION ALL
SELECT 'ast' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(ast) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE ast IS NOT NULL) t
UNION ALL
SELECT 'stl' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(stl) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE stl IS NOT NULL) t
UNION ALL
SELECT 'stl' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(stl) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE stl IS NOT NULL) t
UNION ALL
SELECT 'blk' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(blk) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE blk IS NOT NULL) t
UNION ALL
SELECT 'blk' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(blk) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE blk IS NOT NULL) t
UNION ALL
SELECT 'tov' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(tov) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE tov IS NOT NULL) t
UNION ALL
SELECT 'tov' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(tov) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE tov IS NOT NULL) t
UNION ALL
SELECT 'fg3m' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fg3m) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE fg3m IS NOT NULL) t
UNION ALL
SELECT 'fg3m' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fg3m) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE fg3m IS NOT NULL) t
UNION ALL
SELECT 'min' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(min) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE min IS NOT NULL) t
UNION ALL
SELECT 'min' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(min) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE min IS NOT NULL) t
UNION ALL
SELECT 'fgm' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fgm) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE fgm IS NOT NULL) t
UNION ALL
SELECT 'fgm' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fgm) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE fgm IS NOT NULL) t
UNION ALL
SELECT 'fga' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fga) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE fga IS NOT NULL) t
UNION ALL
SELECT 'fga' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fga) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE fga IS NOT NULL) t
UNION ALL
SELECT 'fg3a' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fg3a) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE fg3a IS NOT NULL) t
UNION ALL
SELECT 'fg3a' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fg3a) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE fg3a IS NOT NULL) t
UNION ALL
SELECT 'fta' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fta) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE fta IS NOT NULL) t
UNION ALL
SELECT 'fta' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fta) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE fta IS NOT NULL) t
UNION ALL
SELECT 'fg_pct' AS metric_key, 'ratio' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fgm) END AS numerator, CASE WHEN COUNT(*)>0 THEN SUM(fga) END AS denominator FROM scoped WHERE fga IS NOT NULL AND fgm IS NOT NULL) t
UNION ALL
SELECT 'fg3_pct' AS metric_key, 'ratio' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fg3m) END AS numerator, CASE WHEN COUNT(*)>0 THEN SUM(fg3a) END AS denominator FROM scoped WHERE fg3a IS NOT NULL AND fg3m IS NOT NULL) t
UNION ALL
SELECT 'ft_pct' AS metric_key, 'ratio' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(ftm) END AS numerator, CASE WHEN COUNT(*)>0 THEN SUM(fta) END AS denominator FROM scoped WHERE fta IS NOT NULL AND ftm IS NOT NULL) t
UNION ALL
SELECT 'ts_pct' AS metric_key, 'ratio' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(pts) END AS numerator, CASE WHEN COUNT(*)>0 THEN (2 * (SUM(fga) + (0.44 * SUM(fta)))) END AS denominator FROM scoped WHERE fga IS NOT NULL AND fta IS NOT NULL AND pts IS NOT NULL) t
UNION ALL
SELECT 'efg_pct' AS metric_key, 'ratio' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN (SUM(fgm) + (0.5 * SUM(fg3m))) END AS numerator, CASE WHEN COUNT(*)>0 THEN SUM(fga) END AS denominator FROM scoped WHERE fg3m IS NOT NULL AND fga IS NOT NULL AND fgm IS NOT NULL) t
UNION ALL
SELECT 'pts_per36' AS metric_key, 'ratio' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN (36 * SUM(pts)) END AS numerator, CASE WHEN COUNT(*)>0 THEN SUM(min) END AS denominator FROM scoped WHERE min IS NOT NULL AND pts IS NOT NULL) t
UNION ALL
SELECT 'ast_per36' AS metric_key, 'ratio' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN (36 * SUM(ast)) END AS numerator, CASE WHEN COUNT(*)>0 THEN SUM(min) END AS denominator FROM scoped WHERE ast IS NOT NULL AND min IS NOT NULL) t
UNION ALL
SELECT 'plus_minus' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(plus_minus) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE plus_minus IS NOT NULL) t
UNION ALL
SELECT 'plus_minus' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(plus_minus) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE plus_minus IS NOT NULL) t
UNION ALL
SELECT 'fantasy_points_simple' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN (((((SUM(pts) + SUM(reb)) + SUM(ast)) + SUM(stl)) + SUM(blk)) - SUM(tov)) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE ast IS NOT NULL AND blk IS NOT NULL AND pts IS NOT NULL AND reb IS NOT NULL AND stl IS NOT NULL AND tov IS NOT NULL) t
UNION ALL
SELECT 'fantasy_points_simple' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN (((((SUM(pts) + SUM(reb)) + SUM(ast)) + SUM(stl)) + SUM(blk)) - SUM(tov)) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE ast IS NOT NULL AND blk IS NOT NULL AND pts IS NOT NULL AND reb IS NOT NULL AND stl IS NOT NULL AND tov IS NOT NULL) t
UNION ALL
SELECT 'fantasy_proxy_weighted' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN ((((((SUM(pts) + (1.2 * SUM(reb))) + (1.5 * SUM(ast))) + (3 * SUM(stl))) + (3 * SUM(blk))) + SUM(fg3m)) - SUM(tov)) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE ast IS NOT NULL AND blk IS NOT NULL AND fg3m IS NOT NULL AND pts IS NOT NULL AND reb IS NOT NULL AND stl IS NOT NULL AND tov IS NOT NULL) t
UNION ALL
SELECT 'fantasy_proxy_weighted' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN ((((((SUM(pts) + (1.2 * SUM(reb))) + (1.5 * SUM(ast))) + (3 * SUM(stl))) + (3 * SUM(blk))) + SUM(fg3m)) - SUM(tov)) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE ast IS NOT NULL AND blk IS NOT NULL AND fg3m IS NOT NULL AND pts IS NOT NULL AND reb IS NOT NULL AND stl IS NOT NULL AND tov IS NOT NULL) t
UNION ALL
SELECT 'points_created' AS metric_key, 'total' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN (SUM(pts) + (2 * SUM(ast))) END AS numerator, CASE WHEN COUNT(*)>0 THEN NULL END AS denominator FROM scoped WHERE ast IS NOT NULL AND pts IS NOT NULL) t
UNION ALL
SELECT 'points_created' AS metric_key, 'average' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN (SUM(pts) + (2 * SUM(ast))) END AS numerator, CASE WHEN COUNT(*)>0 THEN COUNT(*) END AS denominator FROM scoped WHERE ast IS NOT NULL AND pts IS NOT NULL) t
UNION ALL
SELECT 'ast_to' AS metric_key, 'ratio' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(ast) END AS numerator, CASE WHEN COUNT(*)>0 THEN SUM(tov) END AS denominator FROM scoped WHERE ast IS NOT NULL AND tov IS NOT NULL) t
UNION ALL
SELECT 'three_point_attempt_rate' AS metric_key, 'ratio' AS aggregation, 1 AS metric_version, t.* FROM (SELECT COUNT(*) AS valid_games, CASE WHEN COUNT(*)>0 THEN SUM(fg3a) END AS numerator, CASE WHEN COUNT(*)>0 THEN SUM(fga) END AS denominator FROM scoped WHERE fg3a IS NOT NULL AND fga IS NOT NULL) t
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
