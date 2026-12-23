-- Every transformer has a kVA rating, so MVA shipped is complete.
SELECT material_id, description, kva_group FROM core.dim_material
WHERE product_class = 'transformer' AND kva IS NULL;
