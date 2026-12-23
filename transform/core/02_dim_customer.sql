-- core.dim_customer: one row per customer, keyed on normalised name + state (India) or + country (export).
-- The CSV has no customer codes, and one name can be two customers: "SOUTHERN POWER DISTRIBUTION COMPANY"
-- is billed in Andhra Pradesh (APSPDCL) and in Telangana (TSSPDCL). customer_group keeps the name alone,
-- so a company total across states is still one GROUP BY.
-- customer_id is a surrogate assigned in name order; it is stable while the customer list is unchanged.

DROP TABLE IF EXISTS core.dim_customer CASCADE;

CREATE TABLE core.dim_customer AS
WITH src AS (
    SELECT
        regexp_replace(btrim(customer_name), '\s+', ' ', 'g')                 AS name_clean,
        upper(regexp_replace(btrim(customer_name), '\s+', ' ', 'g'))          AS customer_group,
        country_name,
        CASE WHEN country_name = 'India' THEN region_desc END                 AS state,
        CASE WHEN country_name <> 'India' THEN region_desc END                AS foreign_region,
        CASE WHEN segment_name ILIKE '%export%' THEN 'export' ELSE 'domestic' END AS market
    FROM raw.sales_data_2025
), keyed AS (
    SELECT *,
           customer_group || '|' || coalesce(state, country_name)             AS customer_key
    FROM src
)
SELECT
    row_number() OVER (ORDER BY customer_key)::int                           AS customer_id,
    customer_key,
    mode() WITHIN GROUP (ORDER BY name_clean)                                 AS customer_name,
    customer_group,
    max(state)                                                                AS state,
    coalesce(max(state), max(country_name))                                   AS region,   -- state in India, country abroad
    max(country_name)                                                         AS country,
    max(foreign_region)                                                       AS foreign_region,
    max(market)                                                               AS market,
    count(DISTINCT market)                                                    AS market_count  -- tested to be 1
FROM keyed
GROUP BY customer_key, customer_group;

ALTER TABLE core.dim_customer ADD PRIMARY KEY (customer_id);
ALTER TABLE core.dim_customer ADD UNIQUE (customer_key);
CREATE INDEX ON core.dim_customer (customer_group);
