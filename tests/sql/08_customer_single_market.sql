-- A customer (name + state or country) is either domestic or export, never both.
SELECT customer_id, customer_key, market_count FROM core.dim_customer WHERE market_count > 1;
