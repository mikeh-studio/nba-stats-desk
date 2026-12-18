{{ config(enabled=var('enable_archive_analytics', false)) }}
-- A complete match across three partial exports is still incomplete.
with teams as (
  select season,release_id,team_id,team_abbr,game_id,game_date
  from {{ ref('fct_team_game') }}
  where season_type='Regular Season'
), totals as (
  select season, count(distinct release_id) releases,
    count(distinct game_id) games, count(*) entries,
    count(distinct team_id) ids, count(distinct team_abbr) labels
  from teams group by season
), schedules as (
  select season,team_id from teams group by season,team_id
  having count(*)<>82 or count(distinct game_id)<>82
    or count(distinct team_abbr)<>1 or team_id is null or team_id<=0
    or min(nullif(trim(team_abbr),'')) is null
), expected as (
  select '2023-24' season, date '2023-10-01' first_day, date '2024-05-01' stop_day
  union all select '2024-25',date '2024-10-01',date '2025-05-01'
  union all select '2025-26',date '2025-10-01',date '2026-05-01'
)
select season from expected left join totals using(season)
where games is null or games<>1230 or entries<>2460 or ids<>30 or labels<>30 or releases<>1
union distinct
select season from schedules
union distinct
select season from teams left join expected using(season)
where first_day is null or game_date is null or game_date<first_day or game_date>=stop_day
   or nullif(trim(team_abbr),'') is null or nullif(trim(release_id),'') is null
