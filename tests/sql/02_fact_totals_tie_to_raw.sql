-- Net and gross in the fact table equal raw exactly (raw itself is reconciled to the CSV by the loader).
SELECT r.net AS raw_net, f.net AS fact_net, r.gross AS raw_gross, f.gross AS fact_gross
FROM (SELECT sum(net_value) net, sum(gross_value) gross FROM raw.sales_data_2025) r,
     (SELECT sum(net_value) net, sum(gross_value) gross FROM core.fact_billing_item) f
WHERE r.net <> f.net OR r.gross <> f.gross;
