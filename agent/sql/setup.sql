-- Agent setup: knowledge tables for retrieval, audit log, and the read-only role the agent's SQL runs as.
-- Safe to run again. Run by scripts/build_knowledge.py before it loads the knowledge files.

CREATE EXTENSION IF NOT EXISTS pg_trgm;   -- fuzzy matching of customer and material names
-- pgvector is optional: when installed (CREATE EXTENSION vector), retrieval ranks embeddings in SQL;
-- until then it ranks them in Python. Embeddings are stored as real[] either way.

-- One table for everything the retriever can return: metrics, glossary terms, table/column docs, examples.
CREATE TABLE IF NOT EXISTS meta.knowledge (
    doc_id      text PRIMARY KEY,                 -- e.g. metric:net_revenue, example:top_customers_fy
    kind        text NOT NULL,                    -- metric | glossary | schema | example
    title       text NOT NULL,
    body        text NOT NULL,                    -- the text shown to the model
    search_text text NOT NULL,                    -- the text that is searched (question for examples)
    payload     jsonb NOT NULL DEFAULT '{}',      -- structured fields (expression, sql, aliases...)
    tsv         tsvector GENERATED ALWAYS AS (to_tsvector('english', search_text)) STORED,
    embedding   real[],
    updated_at  timestamptz DEFAULT now()
);
CREATE INDEX IF NOT EXISTS knowledge_tsv_idx  ON meta.knowledge USING gin (tsv);
CREATE INDEX IF NOT EXISTS knowledge_kind_idx ON meta.knowledge (kind);

-- Short names users type for customers (APSPDCL, DGVCL...). Resolved before fuzzy matching.
CREATE TABLE IF NOT EXISTS meta.entity_alias (
    alias          text PRIMARY KEY,              -- stored upper case
    entity_type    text NOT NULL,                 -- customer
    customer_group text NOT NULL,
    state          text,                          -- NULL = every state the group is billed in
    note           text
);

CREATE TABLE IF NOT EXISTS meta.agent_audit (
    audit_id     bigserial PRIMARY KEY,
    session_id   text,
    asked_at     timestamptz DEFAULT now(),
    question     text,
    intent       text,
    period       jsonb,
    entities     jsonb,
    retrieved    text[],
    sql_text     text,
    row_count    integer,
    attempts     integer,
    answer       text,
    error        text,
    latency_ms   integer,
    feedback     smallint                         -- 1 thumbs up, -1 thumbs down
);

-- No trigram indexes on the dimensions: run_transform.py rebuilds them, and with 124 customers and
-- 260 materials a scan is instant. Add them in transform/core when SAP brings thousands.

-- Read-only role for the agent's generated SQL: SELECT on core and mart only, nothing else.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_reader') THEN
        CREATE ROLE agent_reader NOLOGIN;
    END IF;
END $$;
GRANT USAGE ON SCHEMA core, mart TO agent_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA core, mart TO agent_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA core GRANT SELECT ON TABLES TO agent_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA mart GRANT SELECT ON TABLES TO agent_reader;
REVOKE ALL ON SCHEMA raw, meta, public FROM agent_reader;
GRANT agent_reader TO CURRENT_USER;   -- lets the service SET ROLE agent_reader for each query

-- Saved answers (agent/answer_cache.py): one row per question + period + names + data load.
CREATE TABLE IF NOT EXISTS meta.answer_cache (
    cache_key   text PRIMARY KEY,
    question    text,
    payload     jsonb NOT NULL,
    created_at  timestamptz DEFAULT now(),
    hits        integer DEFAULT 0,
    last_hit    timestamptz
);

-- How each question was handled, for watching speed and cost over time.
ALTER TABLE meta.agent_audit
    ADD COLUMN IF NOT EXISTS understood_by text,          -- rules | claude
    ADD COLUMN IF NOT EXISTS cached        boolean,       -- answered from meta.answer_cache
    ADD COLUMN IF NOT EXISTS claude_calls  integer,
    ADD COLUMN IF NOT EXISTS output_tokens integer,
    ADD COLUMN IF NOT EXISTS cost_usd      numeric(10, 6);
