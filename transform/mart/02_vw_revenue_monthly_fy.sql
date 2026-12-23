-- mart.vw_revenue_monthly_fy: month-wise revenue by fiscal year, one row per fiscal month.
-- net_revenue: everything billed, signed (credit memos and returns negative).
-- invoiced_revenue: invoices, with returns and the supplementary invoices that rebill them netted
--   (in FY 2025-26 every supplementary invoice rebills a return, so this equals plain invoices).

CREATE OR REPLACE VIEW mart.vw_revenue_monthly_fy AS
SELECT
    d.fiscal_year,
    d.fiscal_quarter,
    d.fiscal_period,
    d.month_label,
    d.month_start,
    sum(f.net_value)                                                                  AS net_revenue,
    sum(f.net_value) FILTER (WHERE f.billing_group IN ('invoice', 'supplementary', 'return'))
                                                                                      AS invoiced_revenue,
    coalesce(sum(f.net_value) FILTER (WHERE f.billing_group = 'debit_memo'), 0)       AS debit_memo_value,
    coalesce(sum(f.net_value) FILTER (WHERE f.billing_group = 'credit_memo'), 0)      AS credit_memo_value,
    coalesce(sum(f.net_value) FILTER (WHERE f.billing_group = 'scrap'), 0)            AS scrap_revenue,
    coalesce(sum(f.net_value) FILTER (WHERE f.billing_group = 'service'), 0)          AS service_revenue,
    coalesce(sum(f.net_value) FILTER (WHERE f.billing_group = 'free_of_cost'), 0)     AS free_of_cost_value,
    coalesce(sum(f.net_value) FILTER (WHERE f.billing_group = 'return' AND NOT f.is_rebill_pair), 0)
                                                                                      AS unmatched_returns_value,
    sum(f.gross_value)                                                                AS gross_value,
    sum(f.units_shipped)                                                              AS units_shipped,
    sum(f.mva_shipped)                                                                AS mva_shipped,
    count(*)                                                                          AS lines,
    count(DISTINCT f.invoice_number)                                                  AS billing_documents,
    count(DISTINCT f.customer_id)                                                     AS customers
FROM core.fact_billing_item f
JOIN core.dim_date d ON d.date = f.billing_date
GROUP BY d.fiscal_year, d.fiscal_quarter, d.fiscal_period, d.month_label, d.month_start;
