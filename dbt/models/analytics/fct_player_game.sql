{{ config(enabled=var('enable_archive_analytics', false), schema='nba_analytics', materialized='view') }}
with appearances as (
{% for season in ['2023-24','2024-25','2025-26'] %}
select cast(game_id as string) game_id, season, season_type, release_id,
       cast(player_id as int64) player_id, player_name, cast(game_date as date) game_date,
       team_abbr, opponent_abbr, home_away, cast(min as float64) as min,
       minutes_precision, cast(ingested_at_utc as timestamp) ingested_at_utc
       {% for field in ['pts','ast','reb','oreb','dreb','blk','stl','pf','tov','fgm','fga','fg3m','fg3a','ftm','fta','plus_minus'] %}
       , cast({{ field }} as float64) as {{ field }}
       {% endfor %}
from `nba_archive.player_game_{{ season | replace('-', '_') }}`
where season = '{{ season }}'
{% if not loop.last %}union all{% endif %}
{% endfor %}
)
select a.*, s.data_through, s.corrected_at
from appearances a join {{ ref('release_status') }} s using(season,season_type,release_id)
where a.game_date between s.coverage_start and s.data_through
