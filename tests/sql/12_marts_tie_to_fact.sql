-- Each mart adds up to the fact table's net revenue and units.
SELECT v.name, v.net, f.net AS fact_net, v.units, f.units AS fact_units
FROM (SELECT 'vw_revenue_daily' name, sum(net_value) net, sum(units_shipped) units FROM mart.vw_revenue_daily
      UNION ALL SELECT 'vw_revenue_monthly_fy', sum(net_revenue), sum(units_shipped) FROM mart.vw_revenue_monthly_fy
      UNION ALL SELECT 'vw_customer_revenue', sum(net_revenue), sum(units_shipped) FROM mart.vw_customer_revenue
      UNION ALL SELECT 'vw_product_mix', sum(net_revenue), sum(units_shipped) FROM mart.vw_product_mix) v,
     (SELECT sum(net_value) net, sum(units_shipped) units FROM core.fact_billing_item) f
WHERE v.net <> f.net OR v.units <> f.units;
