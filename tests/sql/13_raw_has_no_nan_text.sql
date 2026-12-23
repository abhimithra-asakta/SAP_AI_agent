-- Blank source values are NULL, never the text 'nan'.
SELECT count(*) AS nan_rows FROM raw.sales_data_2025
WHERE 'nan' IN (lower(mat_gp5_desc), lower(uom), lower(region_desc), lower(customer_name), lower(material_description))
HAVING count(*) > 0;
