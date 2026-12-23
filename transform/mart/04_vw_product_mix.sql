-- mart.vw_product_mix: what was sold, by fiscal year, product class and transformer spec.
-- avg_price_per_unit uses only the lines that count as units shipped (invoiced transformers, unit EA).

CREATE OR REPLACE VIEW mart.vw_product_mix AS
SELECT
    d.fiscal_year,
    m.product_class,
    m.transformer_type,
    m.kva,
    m.phases,
    m.core_type,
    m.winding,
    m.star_rating,
    m.protection,
    sum(f.net_value)                                                                  AS net_revenue,
    sum(f.net_value) FILTER (WHERE f.billing_group IN ('invoice', 'supplementary', 'return'))
                                                                                      AS invoiced_revenue,
    sum(f.units_shipped)                                                              AS units_shipped,
    sum(f.mva_shipped)                                                                AS mva_shipped,
    round(sum(f.net_value) FILTER (WHERE f.units_shipped <> 0)
          / nullif(sum(f.units_shipped), 0), 2)                                       AS avg_price_per_unit,
    count(*)                                                                          AS lines,
    count(DISTINCT f.customer_id)                                                     AS customers
FROM core.fact_billing_item f
JOIN core.dim_date d     ON d.date = f.billing_date
JOIN core.dim_material m ON m.material_id = f.material_id
GROUP BY d.fiscal_year, m.product_class, m.transformer_type, m.kva, m.phases, m.core_type,
         m.winding, m.star_rating, m.protection;
