-- Every billing type maps to a billing group; a new type in the data must be added to the mapping.
SELECT DISTINCT billing_type FROM core.fact_billing_item WHERE billing_group IS NULL;
