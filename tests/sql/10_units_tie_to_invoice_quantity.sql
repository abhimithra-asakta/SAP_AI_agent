-- Units shipped equal the invoiced EA quantity of transformer materials, counted straight from raw.
SELECT u.units, q.qty
FROM (SELECT sum(units_shipped) units FROM core.fact_billing_item) u,
     (SELECT sum(r.ordered_qty) qty
      FROM raw.sales_data_2025 r JOIN core.dim_material m ON m.description = btrim(r.material_description)
      WHERE r.billing_type_desc IN ('Invoice Domestic', 'Invoice Dir Domestic', 'Invoice Export')
        AND r.uom = 'EA' AND m.product_class = 'transformer') q
WHERE u.units <> q.qty;
