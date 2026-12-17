{{ config(enabled=var('enable_archive_analytics', false) and var('enable_shot_archive', false), schema='nba_analytics', materialized='view') }}
with chosen as (
 select season,season_type,release_id,event_release from `nba_archive.shot_selection`
 where selected is true
 qualify count(*) over (partition by season,season_type,release_id)=1
   and approved is true and revoked is false and current_timestamp() < expires_at
), actual as (
 select a.season,a.season_type,a.release_id,c.event_release,a.game_id,a.game_date,
        a.player_id,a.team_abbr,a.fga,a.fgm,a.fg3a,a.fg3m
 from {{ ref('fct_player_game') }} a join chosen c using(season,season_type,release_id)
), sealed as (
 select season,season_type,release_id,event_release,game_id,game_date,
        player_id,team_abbr,fga,fgm,fg3a,fg3m
 from `nba_archive.shot_membership` join chosen using(season,season_type,release_id,event_release)
), changed as (
 select season,season_type,release_id,event_release from (
  select *,1 delta from actual union all select *,-1 delta from sealed
 ) group by season,season_type,release_id,event_release,game_id,game_date,
           player_id,team_abbr,fga,fgm,fg3a,fg3m
 having sum(delta)<>0
), verified as (
 select * from chosen except distinct select * from changed
), inventory as (
 select c.season,c.season_type,c.release_id,c.event_release,c.game_id,c.game_date
 from `nba_archive.shot_games` c join verified using(season,season_type,release_id,event_release)
 join {{ ref('release_status') }} using(season,season_type,release_id)
 qualify count(*) over (partition by season,season_type,release_id,game_id)=1
   and reconciled is true and c.game_date between coverage_start and data_through
), events as (
 select e.*,
   count(*) over (partition by season,season_type,release_id,event_release,game_id,event_id) copies
 from `nba_archive.shot_event` e join inventory using(season,season_type,release_id,event_release,game_id)
), counted as (
 select season,season_type,release_id,event_release,game_id,player_id,team_abbr,
   count(*) n,countif(made) hits,countif(points=3) threes,countif(points=3 and made) hit3,
   countif(coalesce(copies=1 and length(event_id) between 1 and 128 and made is not null
     and period between 1 and 20 and clock_ms between 0 and if(period<=4,720000,300000)
     and ((points=2 and zone='two') or (points=3 and zone in ('left_corner','right_corner','above_break'))),false)=false) bad
 from events group by 1,2,3,4,5,6,7
), expected as (
 select i.season,i.season_type,i.release_id,i.event_release,i.game_id,
   a.team_abbr,a.player_id,a.fga,a.fgm,a.fg3a,a.fg3m,a.game_date=i.game_date same_day
 from inventory i join {{ ref('fct_player_game') }} a using(season,season_type,release_id,game_id)
)
select season,season_type,release_id,event_release,game_id
from expected full outer join counted using(season,season_type,release_id,event_release,game_id,player_id,team_abbr)
group by 1,2,3,4,5
having countif(coalesce(same_day and coalesce(bad,0)=0 and fga=coalesce(n,0)
 and fgm=coalesce(hits,0) and fg3a=coalesce(threes,0) and fg3m=coalesce(hit3,0),false))=count(*)
