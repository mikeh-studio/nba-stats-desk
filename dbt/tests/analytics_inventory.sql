{{ config(enabled=var('enable_archive_analytics', false)) }}
-- The sealed game inventory is independent of both fact exports. Losing the
-- same game from both exports must not look like successful reconciliation.
with expected as (
  select season,season_type,release_id,game_id,game_date,1 as delta
  from `nba_archive.release_games`
  join {{ ref('release_status') }} using(season,season_type,release_id)
), actual as (
  select distinct season,season_type,release_id,game_id,game_date,-1 as delta
  from {{ ref('fct_team_game') }}
), changes as (
  select * from expected union all select * from actual
), mismatches as (
  select season,season_type,release_id,game_id
  from changes group by 1,2,3,4
  having count(*)<>2 or sum(delta)<>0 or count(game_date)<>2 or min(game_date)<>max(game_date)
     or nullif(trim(game_id),'') is null
), missing as (
  select season,season_type,release_id,cast(null as string) game_id
  from {{ ref('release_status') }} s
  where not exists (select 1 from expected e where e.season=s.season and e.season_type=s.season_type
                    and e.release_id=s.release_id)
)
select * from mismatches union all select * from missing
union all
select season,'Regular Season',null,null
from unnest(['2023-24','2024-25','2025-26']) as season
where season not in (select season from {{ ref('release_status') }} where season_type='Regular Season')
