-- mart.vw_revenue_daily: revenue for any period by any dimension (the agent's first stop).
-- One row per day x customer x material x billing group x market.
-- net_value is signed: summing it over every billing group gives net revenue.

CREATE OR REPLACE VIEW mart.vw_revenue_daily AS
SELECT
    f.billing_date,
    d.fiscal_year,
    d.fiscal_quarter,
    d.fiscal_period,
    d.month_label,
    d.month_start,
    c.customer_id,
    c.customer_name,
    c.customer_group,
    c.state,
    c.region,
    c.country,
    f.market,
    m.material_id,
    m.description          AS material,
    m.product_class,
    m.transformer_type,
    m.kva,
    f.billing_group,
    f.is_rebill_pair,
    count(*)               AS lines,
    sum(f.quantity)        AS quantity,
    sum(f.net_value)       AS net_value,
    sum(f.gross_value)     AS gross_value,
    sum(f.tax_value)       AS tax_value,
    sum(f.units_shipped)   AS units_shipped,
    sum(f.mva_shipped)     AS mva_shipped
FROM core.fact_billing_item f
JOIN core.dim_date d     ON d.date = f.billing_date
JOIN core.dim_customer c ON c.customer_id = f.customer_id
JOIN core.dim_material m ON m.material_id = f.material_id
GROUP BY f.billing_date, d.fiscal_year, d.fiscal_quarter, d.fiscal_period, d.month_label, d.month_start,
         c.customer_id, c.customer_name, c.customer_group, c.state, c.region, c.country, f.market,
         m.material_id, m.description, m.product_class, m.transformer_type, m.kva,
         f.billing_group, f.is_rebill_pair;
