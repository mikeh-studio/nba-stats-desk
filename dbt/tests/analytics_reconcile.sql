{{ config(enabled=var('enable_archive_analytics', false)) }}
with scores as (
 select season, season_type, release_id, game_date, game_id, team_abbr, count(*) appearances, count(distinct player_id) players,
        count(pts) known, sum(pts) points
 from {{ ref('fct_player_game') }} group by 1,2,3,4,5,6
), teams as (
 select *,count(*) over (partition by season,season_type,release_id,game_date,game_id) n,
 count(*) over (partition by season,season_type,release_id,game_date,game_id,team_abbr) mappings
 from {{ ref('fct_team_game') }}
)
select * from scores full outer join teams using (season,season_type,release_id,game_date,game_id,team_abbr)
where team_id is null or points is null or team_pts is null or n<>2 or mappings<>1
 or points<>team_pts or appearances<>known or players<>appearances
