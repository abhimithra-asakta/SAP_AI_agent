-- core.dim_material: one row per material description (the CSV has no material codes).
-- product_class separates transformers from spare parts, scrap, services and raw materials, so that
-- spare parts carrying a kVA in mat_gp5_desc (e.g. "8800 3PH CRGO Cu NL NS Tank Cable Box") are never
-- counted as transformers. Spec fields are parsed from descriptions such as
-- "25 3PH AMT AL RL5 5S OIL FLD CNV DTR": kVA, phases, core (AMT/CRGO), winding (AL/CU),
-- star rating (RL1..RL5, NL = not labelled), protection (CNV conventional / CSP self-protected).

DROP TABLE IF EXISTS core.dim_material CASCADE;

CREATE TABLE core.dim_material AS
WITH src AS (
    SELECT
        btrim(material_description)                                          AS description,
        max(mat_gp5_desc)                                                    AS kva_group,
        count(DISTINCT mat_gp5_desc)                                         AS kva_group_count,  -- tested to be <= 1
        bool_or(billing_type_desc = 'Scrap Sales Invoice')                   AS billed_as_scrap,
        bool_or(billing_type_desc = 'Service Invoice')                       AS billed_as_service
    FROM raw.sales_data_2025
    GROUP BY btrim(material_description)
), cls AS (
    SELECT *,
        CASE
            WHEN billed_as_scrap
              OR description ~* '(scrap|leftover|cut bits|waste|fire ?wood|battery)'       THEN 'scrap'
            WHEN billed_as_service
              OR description ~* '(service|supervision|charges|licen)'                      THEN 'service'
            WHEN description ~* '(spare|radiator|plate|tank|cable box|gland|stud|ss material|angle)'
                                                                                           THEN 'spare_part'
            WHEN description ~* '(dtr|ptr|transformer|kva,| dt$)'                          THEN 'transformer'
            WHEN description ~* '(paint|thinner|varnish|wire|shots|grit|oil|flat|kraft|pressboard|strip|lpg)'
                                                                                           THEN 'material'
            WHEN description ~* '(panel|scada|ventil|oltc|nifps|nitrogen)'                 THEN 'accessory'
            ELSE 'other'
        END AS product_class
    FROM src
), kva AS (
    SELECT *,
        -- The description wins over mat_gp5_desc: 27 lines of "315 3PH AMT CU RL2 2S ... DTR" are tagged
        -- "25 kVA" in the source, and their price (about Rs 11 lakh a unit) confirms 315 kVA.
        coalesce(
            substring(description FROM '(?i)^(\d+)\s*(?:kva\s*,?\s*)?[123]\s*ph'),   -- "503PhCRGO..." -> 50
            substring(description FROM '(?i)^(\d+)\s*kva'),
            substring(kva_group   FROM '(?i)^\s*(\d+)\s*kva')
        )::int AS kva_parsed
    FROM cls
)
SELECT
    row_number() OVER (ORDER BY description)::int                                    AS material_id,
    description,
    product_class,
    CASE WHEN product_class = 'transformer' THEN
        CASE
            WHEN description ~* 'ptr'              THEN 'power'
            WHEN description ~* 'pad ?mount'       THEN 'pad_mounted'
            WHEN description ~* 'solar'            THEN 'solar'
            WHEN description ~* 'wind'             THEN 'wind'
            ELSE 'distribution'
        END
    END                                                                               AS transformer_type,
    kva_group,
    kva_parsed                                                                        AS kva,
    substring(description FROM '(?i)(\d)\s*ph')::int                                  AS phases,
    CASE WHEN description ~* 'amt'  THEN 'amorphous'
         WHEN description ~* 'crgo' THEN 'CRGO' END                                   AS core_type,
    CASE lower(substring(description FROM '(?i)(?:amt|crgo)\s*(al|cu)'))
         WHEN 'al' THEN 'aluminium' WHEN 'cu' THEN 'copper' END                       AS winding,
    substring(description FROM '(?i)rl\s*(\d)')::int                                  AS star_rating,   -- NULL = not labelled
    CASE WHEN description ~* 'csp'                 THEN 'CSP'
         WHEN description ~* '(cnv|conv|\mcn\M)'   THEN 'conventional' END            AS protection,
    kva_group_count
FROM kva;

ALTER TABLE core.dim_material ADD PRIMARY KEY (material_id);
ALTER TABLE core.dim_material ADD UNIQUE (description);
CREATE INDEX ON core.dim_material (product_class, kva);
