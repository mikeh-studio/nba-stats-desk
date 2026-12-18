{{ config(enabled=var('enable_archive_analytics', false)) }}
with scores as (
 select season, season_type, release_id, game_date, game_id, team_abbr, count(*) appearances, count(distinct player_id) players,
        count(pts) known, sum(pts) points, count(opponent_abbr) known_opponents,
        min(opponent_abbr) player_opponent, max(opponent_abbr) last_opponent
 from {{ ref('fct_player_game') }} group by 1,2,3,4,5,6
), teams as (
 select *,count(*) over (partition by season,season_type,release_id,game_date,game_id) n,
 count(*) over (partition by season,season_type,release_id,game_date,game_id,team_abbr) mappings
 from {{ ref('fct_team_game') }}
)
select s.*,t.team_id from scores s full outer join teams t using (season,season_type,release_id,game_date,game_id,team_abbr)
left join teams o on o.season=t.season and o.season_type=t.season_type and o.release_id=t.release_id
 and o.game_date=t.game_date and o.game_id=t.game_id and o.team_id=t.opponent_team_id
 and o.opponent_team_id=t.team_id and o.team_id<>t.team_id
where t.team_id is null or points is null or t.team_pts is null or t.n<>2 or t.mappings<>1
 or o.team_id is null or o.team_abbr is null or player_opponent<>o.team_abbr
 or known_opponents<>appearances or player_opponent<>last_opponent
 or points<>t.team_pts or appearances<>known or players<>appearances
