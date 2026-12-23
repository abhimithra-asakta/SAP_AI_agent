-- Lines flagged as return/rebill pairs cancel out in value and quantity.
SELECT sum(net_value) AS net, sum(quantity) AS qty FROM core.fact_billing_item
WHERE is_rebill_pair HAVING sum(net_value) <> 0 OR sum(quantity) <> 0;
