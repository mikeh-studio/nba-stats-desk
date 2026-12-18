{{ config(enabled=var('enable_archive_analytics', false), schema='nba_analytics', materialized='view') }}
-- Count every selection before applying eligibility. A conflicting revoked row
-- must not silently promote the remaining row. Rights expire at query time.
with selected as (
  select *, count(*) over (partition by season, season_type) as selections
  from `nba_archive.release_selection`
  where selected is true
)
select season, season_type, release_id, coverage_start, data_through, corrected_at
from selected
where selections = 1 and approved is true and sealed is true and revoked is false
  and season in ('2023-24','2024-25','2025-26')
  and season_type in ('Regular Season', 'Playoffs')
  and nullif(trim(release_id),'') is not null
  and coverage_start <= data_through
  and corrected_at <= current_timestamp()
  and current_timestamp() < expires_at
