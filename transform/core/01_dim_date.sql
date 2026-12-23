-- core.dim_date: one row per calendar day, fiscal year April to March.
-- Range: 1 Apr 2024 (history start) to 31 Mar 2028.
-- Working days: Monday to Saturday (assumption, to confirm with the business); no holiday list yet.

DROP TABLE IF EXISTS core.dim_date CASCADE;

CREATE TABLE core.dim_date AS
WITH d AS (
    SELECT gs::date AS date
    FROM generate_series(DATE '2024-04-01', DATE '2028-03-31', INTERVAL '1 day') AS gs
), f AS (
    SELECT date,
           CASE WHEN extract(month FROM date) >= 4 THEN extract(year FROM date)::int
                ELSE extract(year FROM date)::int - 1 END AS fy_start_year
    FROM d
)
SELECT
    date,
    'FY' || fy_start_year || '-' || lpad(((fy_start_year + 1) % 100)::text, 2, '0') AS fiscal_year,
    fy_start_year,
    make_date(fy_start_year, 4, 1)                                  AS fiscal_year_start,
    make_date(fy_start_year + 1, 3, 31)                             AS fiscal_year_end,
    ((extract(month FROM date)::int + 8) % 12) + 1                  AS fiscal_period,   -- 1 = April
    'Q' || ((((extract(month FROM date)::int + 8) % 12)) / 3 + 1)   AS fiscal_quarter,  -- Q1 = Apr-Jun
    (date - make_date(fy_start_year, 4, 1)) + 1                     AS fiscal_day,      -- 1 = 1 April
    extract(year FROM date)::int                                    AS calendar_year,
    extract(month FROM date)::int                                   AS calendar_month,
    to_char(date, 'Mon')                                            AS month_name,
    to_char(date, 'Mon YYYY')                                       AS month_label,
    date_trunc('month', date)::date                                 AS month_start,
    extract(isodow FROM date)::int                                  AS iso_weekday,     -- 1 = Monday
    to_char(date, 'Dy')                                             AS weekday_name,
    date_trunc('week', date)::date                                  AS week_start,      -- Monday
    extract(isodow FROM date) < 7                                   AS is_working_day,
    (date - INTERVAL '1 year')::date                                AS same_day_last_year
FROM f;

ALTER TABLE core.dim_date ADD PRIMARY KEY (date);
CREATE INDEX ON core.dim_date (fiscal_year, fiscal_period);
