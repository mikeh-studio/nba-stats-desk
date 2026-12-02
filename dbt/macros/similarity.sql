{#-
  Weekly similarity refresh window.

  The similarity model is rebuilt after every warehouse run, but its box-score
  style features only count games played before the latest refresh cutoff. The
  cutoff is the most recent Monday (games through Sunday) on a fixed 1- or
  2-week cadence anchored at Monday 2024-01-01, so every run between two
  cutoffs uses the same box-score window and the published "updated" date only
  moves once per cadence. Season-level shot-location and team-context inputs
  can still refresh between cutoffs. Override with --vars '{"similarity_refresh_weeks": 2}'.
-#}

{% macro similarity_refresh_weeks() -%}
  {% set weeks = var('similarity_refresh_weeks', 1) | int %}
  {% if weeks not in [1, 2] %}
    {{ exceptions.raise_compiler_error('similarity_refresh_weeks must be 1 or 2, got ' ~ weeks) }}
  {% endif %}
  {{ return(weeks) }}
{%- endmacro %}


{% macro similarity_refresh_cutoff() -%}
  {% set weeks = similarity_refresh_weeks() %}
  {% set today = warehouse_today() %}
  {% if target.type == 'bigquery' %}
    date_sub(
        date_trunc({{ today }}, week(monday)),
        -- MOD keeps the dividend's sign, so normalize it: Mondays before the
        -- 2024-01-01 anchor (2023-24 replays) must still step back, never forward.
        interval mod(
            mod(
                div(date_diff(date_trunc({{ today }}, week(monday)), date '2024-01-01', day), 7),
                {{ weeks }}
            ) + {{ weeks }},
            {{ weeks }}
        ) * 7 day
    )
  {% else %}
    cast(
        cast(date_trunc('week', {{ today }}) as date)
        - ((((cast(date_trunc('week', {{ today }}) as date) - date '2024-01-01') / 7) % {{ weeks }} + {{ weeks }}) % {{ weeks }}) * 7
        as date
    )
  {% endif %}
{%- endmacro %}


{% macro similarity_days_before(date_expression, days) -%}
  {% if target.type == 'bigquery' %}
    date_sub({{ date_expression }}, interval {{ days }} day)
  {% else %}
    cast({{ date_expression }} - interval '{{ days }} day' as date)
  {% endif %}
{%- endmacro %}
