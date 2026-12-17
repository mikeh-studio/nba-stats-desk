{{ config(enabled=var('enable_archive_analytics', false), schema='nba_analytics', materialized='view') }}
-- Only sealed historical snapshots are eligible. An ambiguous selector removes the scope.
select season, season_type, release_id, coverage_start, data_through, corrected_at
from `nba_archive.release_selection`
where selected is true
qualify count(*) over (partition by season, season_type) = 1
    and approved is true and sealed is true and revoked is false
    and season in ('2023-24','2024-25','2025-26')
    and coverage_start <= data_through
