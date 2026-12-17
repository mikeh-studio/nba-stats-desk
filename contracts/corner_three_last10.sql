-- Parameters are player_id, season and phase. Only sealed game partitions are eligible.
with recent as (
 select season,season_type,release_id,game_id,player_id,fga,fgm,fg3a,fg3m
 from nba_analytics.fct_player_game
 where player_id=@player_id and season=@season and season_type=@phase
 order by game_date desc,game_id desc limit 10
), per_game as (
 select season,season_type,release_id,game_id,player_id,c.event_release,fga,fgm,fg3a,fg3m,
 count(e.event_id) n,count(distinct e.event_id) unique_n,
 count(case when e.made then 1 end) makes,
 count(case when e.points=3 then 1 end) threes,
 count(case when e.points=3 and e.made then 1 end) three_makes,
 count(case when e.event_id is not null and e.points=3 and e.zone in ('left_corner','right_corner') then 1 end) attempts,
 count(case when e.event_id is not null and e.points=3 and e.zone in ('left_corner','right_corner') and e.made then 1 end) hits
 from recent r left join nba_analytics.shot_coverage c using(season,season_type,release_id,game_id)
 left join nba_analytics.fct_shot_event e using(season,season_type,release_id,game_id,player_id,event_release)
 group by season,season_type,release_id,game_id,player_id,c.event_release,fga,fgm,fg3a,fg3m
), verified as (
 select * from per_game where event_release is not null and n=unique_n and fga=n and fgm=makes and fg3a=threes and fg3m=three_makes
)
select case when count(*)=10 and count(distinct event_release)=1 and sum(attempts)>0 then 'ok' else 'unavailable' end status,
 case when count(*)=10 and count(distinct event_release)=1 then 1.0*sum(hits)/nullif(sum(attempts),0) end as value
from verified
