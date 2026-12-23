-- Where both exist, the kVA in mat_gp5_desc matches the rating at the start of the description.
SELECT material_id, description, kva_group, kva FROM core.dim_material
WHERE product_class = 'transformer'
  AND substring(description FROM '(?i)^(\d+)\s*(?:kva\s*,?\s*)?[123]\s*ph') IS NOT NULL
  AND substring(description FROM '(?i)^(\d+)\s*(?:kva\s*,?\s*)?[123]\s*ph')::int <> kva;
