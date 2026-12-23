"""Settings for the agent, read once from the environment and the nearest .env file."""
import os
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

load_dotenv(find_dotenv(usecwd=True) or find_dotenv())

# The SDK reads ANTHROPIC_API_KEY; also accept CLAUDE_API_KEY / claude_api_key from .env.
if not os.environ.get("ANTHROPIC_API_KEY"):
    _key = os.environ.get("CLAUDE_API_KEY") or os.environ.get("claude_api_key")
    if _key:
        os.environ["ANTHROPIC_API_KEY"] = _key

REPO = Path(__file__).resolve().parents[1]
KNOWLEDGE_DIR = REPO / "agent" / "knowledge"

DATABASE_URL = os.environ.get("DATABASE_URL", "")

# Claude: one model for every step; effort sets how hard it thinks per step.
MODEL = os.environ.get("AGENT_MODEL", "claude-sonnet-5-5")
EFFORT_UNDERSTAND = "low"     # classify the question, pull out period and names
EFFORT_SQL = "high"           # write the SQL
EFFORT_ANSWER = "low"         # write the reply from computed numbers
# Thinking per step. "between_tools" turns off up-front thinking (Sonnet 5.5's lowest setting): the answer
# step only describes numbers Python already computed, so thinking there costs time and tokens for nothing.
THINKING_UNDERSTAND = "adaptive"
THINKING_SQL = "adaptive"
THINKING_ANSWER = "between_tools"

# Speed-ups (set to 0 in .env to switch one off):
FAST_UNDERSTAND = os.environ.get("AGENT_FAST_UNDERSTAND", "1") != "0"   # rules read simple first questions
ANSWER_CACHE = os.environ.get("AGENT_ANSWER_CACHE", "1") != "0"         # repeat questions reuse the saved answer
TABLE_ROWS = 10               # rows of the result table Python adds under the answer

# Local embedding model (runs on this machine; 384 dimensions).
EMBED_MODEL = os.environ.get("EMBED_MODEL", "BAAI/bge-small-en-v1.5")

# Speech to text (runs on this machine). Sizes: tiny, base, small, medium; bigger = more accurate, slower.
WHISPER_LIVE_MODEL = os.environ.get("WHISPER_LIVE_MODEL", "base")     # short clips: wake word and "stop"
WAKE_HINT = os.environ.get("WAKE_HINT", "Wake up bot.")
LOG_WAKE = os.environ.get("AGENT_LOG_WAKE", "0") == "1"   # print what each wake clip was heard as (for tuning)   # tells Whisper which words to expect in wake clips
WHISPER_LANGUAGE = os.environ.get("WHISPER_LANGUAGE", "en")
# Words shown while speaking. Only a preview, so the smallest model: about 0.8 s a caption instead of 1.5 s,
# mostly finished before the end-of-speech pause is over, so the final text need not wait for it.
WHISPER_CAPTION_MODEL = os.environ.get("WHISPER_CAPTION_MODEL") or ("tiny.en" if WHISPER_LANGUAGE == "en" else "tiny")
# Final text, when the user stops. The English-only model is faster at the same accuracy (3.0 s vs 5.1 s a
# question on this 4-core CPU, no badly misheard test questions); other languages need the multilingual one.
WHISPER_MODEL = os.environ.get("WHISPER_MODEL") or ("small.en" if WHISPER_LANGUAGE == "en" else "small")   # "en"; "hi"/"te" later; "" = detect
MAX_AUDIO_SECONDS = 60
MAX_AUDIO_BYTES = 10 * 1024 * 1024

# Guardrails for generated SQL.
ALLOWED_SCHEMAS = {"mart", "core"}
ROW_LIMIT = 1000
STATEMENT_TIMEOUT_MS = 30_000
MAX_SQL_ATTEMPTS = 3          # first try + 2 repairs

# Retrieval: how many knowledge items of each kind go into the SQL prompt.
TOP_EXAMPLES = 4
TOP_METRICS = 4
RRF_K = 60                    # reciprocal rank fusion constant


def require_database_url() -> str:
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL missing: add it to .env")
    return DATABASE_URL
