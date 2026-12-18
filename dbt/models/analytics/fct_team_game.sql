{{ config(enabled=var('enable_archive_analytics', false), schema='nba_analytics', materialized='view') }}
select t.season,t.season_type,t.release_id,cast(t.game_id as string) game_id,
       cast(t.game_date as date) game_date,cast(t.team_id as int64) team_id,t.team_abbr,
       cast(t.opponent_team_id as int64) opponent_team_id,cast(t.team_pts as float64) team_pts,s.data_through
from `nba_archive.team_game` t join {{ ref('release_status') }} s using(season,season_type,release_id)
where cast(t.game_date as date) between s.coverage_start and s.data_through
