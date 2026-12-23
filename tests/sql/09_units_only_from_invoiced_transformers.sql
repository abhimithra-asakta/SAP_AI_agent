-- Units shipped come only from invoiced transformers billed in EA: never from debit or credit memos,
-- free-of-cost lines, scrap, or spare parts.
SELECT f.invoice_number, f.item_no, f.billing_group, m.product_class, f.uom, f.units_shipped
FROM core.fact_billing_item f JOIN core.dim_material m USING (material_id)
WHERE f.units_shipped <> 0
  AND (f.billing_group <> 'invoice' OR m.product_class <> 'transformer' OR f.uom <> 'EA');
