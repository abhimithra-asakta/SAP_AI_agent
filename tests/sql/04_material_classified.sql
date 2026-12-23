-- Every material has a product class; 'other' means a new kind of material to classify.
SELECT material_id, description FROM core.dim_material WHERE product_class = 'other';
