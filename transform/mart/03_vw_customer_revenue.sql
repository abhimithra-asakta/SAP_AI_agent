-- mart.vw_customer_revenue: revenue per customer per fiscal year, with rank and share.
-- A customer is a name + state (or + country for export); customer_group sums a company across states.

CREATE OR REPLACE VIEW mart.vw_customer_revenue AS
WITH agg AS (
    SELECT
        d.fiscal_year,
        c.customer_id,
        c.customer_name,
        c.customer_group,
        c.state,
        c.region,
        c.country,
        c.market,
        sum(f.net_value)                                                              AS net_revenue,
        sum(f.net_value) FILTER (WHERE f.billing_group IN ('invoice', 'supplementary', 'return'))
                                                                                      AS invoiced_revenue,
        coalesce(sum(f.net_value) FILTER (WHERE f.billing_group = 'debit_memo'), 0)   AS debit_memo_value,
        coalesce(sum(f.net_value) FILTER (WHERE f.billing_group = 'credit_memo'), 0)  AS credit_memo_value,
        sum(f.units_shipped)                                                          AS units_shipped,
        sum(f.mva_shipped)                                                            AS mva_shipped,
        count(*)                                                                      AS lines,
        min(f.billing_date)                                                           AS first_billing_date,
        max(f.billing_date)                                                           AS last_billing_date
    FROM core.fact_billing_item f
    JOIN core.dim_date d     ON d.date = f.billing_date
    JOIN core.dim_customer c ON c.customer_id = f.customer_id
    GROUP BY d.fiscal_year, c.customer_id, c.customer_name, c.customer_group, c.state, c.region,
             c.country, c.market
)
SELECT
    agg.*,
    rank() OVER (PARTITION BY fiscal_year ORDER BY net_revenue DESC)                  AS revenue_rank,
    round(100 * net_revenue / nullif(sum(net_revenue) OVER (PARTITION BY fiscal_year), 0), 2)
                                                                                      AS share_pct
FROM agg;
