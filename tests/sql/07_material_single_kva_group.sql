-- A description with two different kVA groups in the source must have a kVA in the description itself,
-- which then decides (known case: "315 3PH AMT CU RL2 2S ... DTR", 27 lines tagged "25 kVA").
SELECT material_id, description, kva_group_count FROM core.dim_material
WHERE kva_group_count > 1
  AND substring(description FROM '(?i)^(\d+)\s*(?:kva\s*,?\s*)?[123]\s*ph') IS NULL
  AND substring(description FROM '(?i)^(\d+)\s*kva') IS NULL;
