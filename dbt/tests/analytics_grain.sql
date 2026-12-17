{{ config(enabled=var('enable_archive_analytics', false)) }}
select season,game_id,player_id
from {{ ref('fct_player_game') }}
group by 1,2,3
having count(*) <> 1 or nullif(game_id,'') is null or player_id is null or player_id < 1
