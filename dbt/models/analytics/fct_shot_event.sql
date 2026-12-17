{{ config(enabled=var('enable_archive_analytics', false) and var('enable_shot_archive', false), schema='nba_analytics', materialized='view') }}
select e.season,e.season_type,e.release_id,e.event_release,e.game_id,e.event_id,e.player_id,
       e.team_abbr,e.period,e.clock_ms,e.points,e.zone,e.made
from `nba_archive.shot_event` e
join {{ ref('fct_player_game') }} a using(season,season_type,release_id,game_id,player_id,team_abbr)
join {{ ref('shot_coverage') }} c using(season,season_type,release_id,game_id,event_release)
