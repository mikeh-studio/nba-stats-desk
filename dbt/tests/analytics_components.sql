{{ config(enabled=var('enable_archive_analytics', false)) }}
select season,game_id,player_id
from {{ ref('fct_player_game') }}
where fgm > fga or fg3m > fg3a or ftm > fta
{% for field in ['pts','reb','ast','stl','blk','tov','fg3m','min','fgm','fga','ftm','fta','fg3a','oreb','dreb','pf','plus_minus'] %}
  or is_nan({{ field }}) or is_inf({{ field }})
  {% if field != 'plus_minus' %}or {{ field }} < 0{% endif %}
{% endfor %}
