-- core.fact_billing_item: one row per billing document item (invoice_number + item_no).
-- Amounts and quantities are kept as signed in the source: credit memos and returns are already
-- negative, so no sign rule is applied here (applying one would flip them back to positive).
-- units_shipped / mva_shipped are computed once here: transformers billed on invoices, unit EA only.
-- Debit and credit memos carry quantities that are price adjustments, not shipments; free-of-cost
-- lines are nominal-value replacements; scrap is billed by weight. None of these count as units.
-- is_rebill_pair marks "Credit for Returns" lines and the "Supplementary Invoice" lines that rebill
-- them (same customer and material, totals net to zero), so they cancel instead of showing as returns.

DROP TABLE IF EXISTS core.fact_billing_item CASCADE;

CREATE TABLE core.fact_billing_item AS
WITH base AS (
    SELECT
        r.invoice_number,
        r.item_no,
        r.sales_date                                                         AS billing_date,
        r.sales_order_number                                                 AS sales_order,
        c.customer_id,
        m.material_id,
        m.product_class,
        m.kva,
        r.billing_type_desc                                                  AS billing_type,
        CASE r.billing_type_desc
            WHEN 'Invoice Domestic'      THEN 'invoice'
            WHEN 'Invoice Dir Domestic'  THEN 'invoice'
            WHEN 'Invoice Export'        THEN 'invoice'
            WHEN 'Supplementary Invoice' THEN 'supplementary'
            WHEN 'Debit Memo'            THEN 'debit_memo'
            WHEN 'Credit Memo'           THEN 'credit_memo'
            WHEN 'Credit for Returns'    THEN 'return'
            WHEN 'Scrap Sales Invoice'   THEN 'scrap'
            WHEN 'Service Invoice'       THEN 'service'
            WHEN 'Free of Cost Billing'  THEN 'free_of_cost'
        END                                                                  AS billing_group,  -- tested: never NULL
        CASE WHEN r.segment_name ILIKE '%export%' THEN 'export' ELSE 'domestic' END AS market,
        r.ordered_qty                                                        AS quantity,
        r.uom,
        r.net_value,
        r.gross_value,
        r.gross_value - r.net_value                                          AS tax_value,
        r.currency
    FROM raw.sales_data_2025 r
    JOIN core.dim_customer c
      ON c.customer_key = upper(regexp_replace(btrim(r.customer_name), '\s+', ' ', 'g'))
                          || '|' || CASE WHEN r.country_name = 'India' THEN r.region_desc ELSE r.country_name END
    JOIN core.dim_material m
      ON m.description = btrim(r.material_description)
), pairs AS (
    SELECT *,
        billing_group IN ('return', 'supplementary')
        AND sum(net_value) FILTER (WHERE billing_group IN ('return', 'supplementary'))
                OVER (PARTITION BY customer_id, material_id) = 0
        AND sum(quantity)  FILTER (WHERE billing_group IN ('return', 'supplementary'))
                OVER (PARTITION BY customer_id, material_id) = 0                AS is_rebill_pair
    FROM base
)
SELECT
    invoice_number,
    item_no,
    billing_date,
    sales_order,
    customer_id,
    material_id,
    billing_type,
    billing_group,
    market,
    quantity,
    uom,
    net_value,
    gross_value,
    tax_value,
    currency,
    is_rebill_pair,
    CASE WHEN billing_group = 'invoice' AND product_class = 'transformer' AND uom = 'EA'
         THEN quantity ELSE 0 END                                            AS units_shipped,
    CASE WHEN billing_group = 'invoice' AND product_class = 'transformer' AND uom = 'EA'
         THEN quantity * kva / 1000.0 ELSE 0 END                             AS mva_shipped
FROM pairs;

ALTER TABLE core.fact_billing_item ADD PRIMARY KEY (invoice_number, item_no);
ALTER TABLE core.fact_billing_item
    ADD FOREIGN KEY (billing_date) REFERENCES core.dim_date (date),
    ADD FOREIGN KEY (customer_id)  REFERENCES core.dim_customer (customer_id),
    ADD FOREIGN KEY (material_id)  REFERENCES core.dim_material (material_id);
CREATE INDEX ON core.fact_billing_item (billing_date);
CREATE INDEX ON core.fact_billing_item (customer_id);
CREATE INDEX ON core.fact_billing_item (material_id);
