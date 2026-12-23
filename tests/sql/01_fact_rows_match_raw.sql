-- Every raw billing line reaches the fact table (the dimension joins drop nothing).
SELECT (SELECT count(*) FROM raw.sales_data_2025)   AS raw_rows,
       (SELECT count(*) FROM core.fact_billing_item) AS fact_rows
WHERE (SELECT count(*) FROM raw.sales_data_2025) <> (SELECT count(*) FROM core.fact_billing_item);
