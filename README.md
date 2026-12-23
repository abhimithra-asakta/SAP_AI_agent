# SAP AI agent

A plain-language Q&A agent over SAP S/4HANA data, answering from PostgreSQL. Phase 1 covers sales and is built on the FY 2025-26 billing CSV until SAP access exists. See `DOC/` for the architecture and field mapping, and `docs/build-plan.md` for the phase 1 plan and progress.

## Layout

- `DOC/`: solution architecture and SAP table/field mapping
- `docs/build-plan.md`: the phase 1 build plan
- `scripts/load_sales_csv.py`: loads `data/sales.csv` into Postgres (`raw.sales_data_2025`) and checks the totals
- `scripts/run_transform.py`: builds `core` and `mart` from raw, runs the SQL tests, and rolls back if any fail
- `transform/core/`, `transform/mart/`: the SQL for the dimension, fact and mart tables
- `tests/sql/`: one query per test, returning the failing rows (no rows = pass)
- `data/sales.csv`: FY 2025-26 sales billing lines (not in git)
- `.env`: database connection (not in git)

## Setup

1. Create `.env` with one line: `DATABASE_URL=postgresql://user:password@host:5432/sap_ai`. The scripts use the nearest `.env` at or above the repo folder.
2. Put the sales CSV at `data/sales.csv`.
3. Install the packages: `pip install pandas psycopg python-dotenv`
4. Load the data: `python scripts/load_sales_csv.py`
5. Build the model and test it: `python scripts/run_transform.py`

A good load ends with 6,458 rows, net ₹1,731.37 Cr, and `reconciliation: OK`; the transform ends with `all tests passed`. Both record their runs in `meta.etl_run_log`.

## The chat agent

A LangGraph workflow that turns a sales question into checked, read-only SQL over the `mart` and `core` tables, then answers in plain language with the numbers formatted in Python.

```
understand -> resolve names and dates -> retrieve (hybrid search) -> generate SQL -> guard -> run -> answer -> audit
                                                                        ^_____ repair on error (max 3) ____|
```

- `agent/graph.py`: the workflow; `agent/llm.py`: the only Claude call (structured output, prompt caching, refusal fallback)
- `agent/retrieval.py`: hybrid search (Postgres full-text + local embeddings, merged with reciprocal rank fusion)
- `agent/entities.py`: customer names via aliases (APSPDCL, DGVCL...), exact match, then trigram fuzzy match
- `agent/periods.py`: "last FY", "Q2", "last month" resolved in Python on the April-March year
- `agent/sql_guard.py` + `agent/db.py`: one SELECT on mart/core only, LIMIT 1000, run as `agent_reader` in a read-only transaction with a 30 s timeout
- `agent/knowledge/`: schema notes, metric definitions, glossary and aliases, 20 example question/SQL pairs
- `agent/api.py`: FastAPI server; `agent/static/index.html`: the web chat page it serves at `/`
- `scripts/chat.py`: chat in the terminal
- `agent/speech.py` + `POST /transcribe`: voice questions, turned into text on this machine with faster-whisper (no audio leaves the company); the page shows the text for checking before it is asked, and reads a short spoken answer aloud
- `evals/golden.yaml` + `scripts/run_eval.py`: 40 graded questions, target 90%

Setup, after the data steps above:

1. `pip install torch --index-url https://download.pytorch.org/whl/cpu` then `pip install -r requirements.txt`
2. `python scripts/build_knowledge.py` (creates `meta.knowledge`, `meta.entity_alias`, `meta.agent_audit` and the `agent_reader` role; checks every example query; rerun after editing `agent/knowledge/`)
3. Claude credentials: `ant auth login` on your own machine, or `ANTHROPIC_API_KEY` on a server
4. `python -m uvicorn agent.api:app --port 8000`, then open http://localhost:8000 (or `python scripts/chat.py` in the terminal)

Tests: `python -m pytest tests/python -q` (no Claude calls: the graph test replaces Claude with canned replies). `python scripts/run_eval.py` calls Claude and costs money.

Voice assistant: **🎙 Talk** (or Ctrl+Space) opens a hands-free mode. It listens, notices when you stop talking, asks, speaks a short answer (the full answer and table land in the chat) and listens for a follow-up; a few seconds of silence closes it. Say "go to sleep", "stop" or "thank you" to close, "repeat", or "new chat"; tap the circle to interrupt. **Wake word "Wake up bot"**: while the page is open it listens continuously (on by default, the header button **👂 Wake up bot** turns it off and the choice is remembered; browsers need one click on the page first). Saying "Wake up bot" opens the assistant, which answers "Yes, I'm listening." and takes the question; "Wake up bot, top 5 customers this year" asks straight away. "Go to sleep" closes it and it goes back to waiting for the wake word. After each answer it offers up to two of the suggested questions ("You could also ask: …"). "Yes" or "the first one" asks the first, and "the second one" asks the second. Speed: the final text uses Whisper `small.en` with greedy decoding on every core (3.0 s instead of 5.1 s for a question, at the same accuracy). A turn ends after 1 s of quiet. "FI 2025-26" is corrected to FY. Wake clips are at most 4 s long, and Whisper is told to expect "Wake up bot". `AGENT_LOG_WAKE=1` logs what each wake clip was heard as. Only clips of speech are sent, to our own Whisper (`/transcribe?wake=true`, fast model), never silence, and it works while the page is open (background tabs slow it down). Dictation and the assistant use only our Whisper, never the browser's speech service. Saying "stop" during a reply goes ahead of every other clip waiting for Whisper. For an answer that is not saved, the assistant says "Let me check." while it works.

Speed and cost: simple first questions are read by rules (`agent/fast_path.py`) instead of Claude; any unknown word, comparison or follow-up still goes to Claude. The knowledge search starts in the background meanwhile. Python writes the result table, so Claude only writes the sentences. A repeat question about the same data load is served from `meta.answer_cache` in well under a second, at no cost. On the 40-question eval: 9.4 s to 7.1 s per question, $0.0116 to $0.0092, still 40/40. Switches in `.env`: `AGENT_FAST_UNDERSTAND=0`, `AGENT_ANSWER_CACHE=0`. `meta.agent_audit` records for each question how it was understood, whether it was a saved answer, and its Claude calls, output tokens and cost.

Voice: the mic button needs https (the ngrok link) or http://localhost. Settings in `.env`: `WHISPER_MODEL` (final text; tiny/base/small/medium, default small.en for English), `WHISPER_CAPTION_MODEL` (words shown while speaking, default tiny.en for English), `WHISPER_LIVE_MODEL` (wake word and "stop", default base), `WHISPER_LANGUAGE` (default en). The first start downloads the Whisper model.

Optional: with the pgvector extension installed, `build_knowledge.py` reports "vector search in Postgres" and ranking moves into the database; without it, vectors are ranked in Python.
