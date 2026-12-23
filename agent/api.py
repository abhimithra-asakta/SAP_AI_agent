"""HTTP API for the agent.

    uvicorn agent.api:app --port 8000

POST /chat streams Server-Sent Events: a "status" event as each step starts its work ("Finding the
right data...") and one final "answer" event with the reply, suggestions, table and SQL.
"""
import json

import time
from contextlib import asynccontextmanager
from pathlib import Path

import anthropic
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from . import config, db, prompts, retrieval, speech
from .graph import graph
from .llm import LLMError



@asynccontextmanager
async def lifespan(_app):
    """Warm up before the first question: load the local search model, run one search and build the graph,
    so the first user does not wait ~15 s for the model to load."""
    t0 = time.time()
    retrieval.context_for("total revenue last financial year")
    prompts.sql_system()
    graph()
    try:
        speech.warm_up()
        voice = "voice on"
    except Exception as e:                  # voice is optional: typed questions keep working
        voice = f"voice off ({type(e).__name__}: {e})"
    print(f"{voice}; warm-up done in {time.time() - t0:.1f}s: search model loaded, ready for questions", flush=True)
    yield


app = FastAPI(title="SAP AI sales agent", lifespan=lifespan)
INDEX = Path(__file__).parent / "static" / "index.html"


@app.get("/", include_in_schema=False)
def ui():
    return FileResponse(INDEX)

STATUS = {
    "understand": "Reading your question...",
    "resolve": "Matching dates and names...",
    "retrieve": "Finding the right data...",
    "generate_sql": "Writing the query...",
    "validate": "Checking the query...",
    "execute": "Running the query...",
    "answer": "Writing the answer...",
}


class ChatIn(BaseModel):
    question: str
    session_id: str = "default"


class FeedbackIn(BaseModel):
    session_id: str
    score: int                     # 1 thumbs up, -1 thumbs down


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@app.post("/chat")
def chat(body: ChatIn):
    cfg = {"configurable": {"thread_id": body.session_id}}

    def events():
        try:
            for update in graph().stream({"question": body.question, "session_id": body.session_id,
                                          "today": None}, config=cfg, stream_mode="updates"):
                for node in update:
                    if node in STATUS:
                        yield _sse("status", {"step": node, "text": STATUS[node]})
        except (LLMError, anthropic.APIError) as e:
            yield _sse("error", {"answer": "Sorry, I couldn't answer that just now. Please try again.",
                                 "detail": str(e)})
            return
        s = graph().get_state(cfg).values
        yield _sse("answer", {k: s.get(k) for k in
                              ("answer", "spoken", "suggestions", "intent", "sql", "columns", "rows", "period",
                               "metric_used", "assumptions", "understood_by", "cached")})

    return StreamingResponse(events(), media_type="text/event-stream")


@app.post("/transcribe")
async def transcribe(audio: UploadFile = File(...), live: bool = False, wake: bool = False,
                     stop: bool = False):
    """Speech to text. Returns the text only. Dictation shows it in the box for checking before sending;
    the voice assistant shows it on screen as it asks (read-only queries, so a misheard question is safe).
    wake=true: a short clip checked for the "Wake up bot" wake word.
    stop=true: a short clip heard while the assistant speaks, checked for "stop"; it goes first in the queue."""
    data = await audio.read()
    try:
        out = await run_in_threadpool(speech.transcribe, data, live, wake, stop)
        if wake and config.LOG_WAKE:                 # off by default: the clips are whatever is said in the room
            print(f"wake clip {out.get('audio_seconds')}s heard: {out.get('text')!r}", flush=True)
        return out
    except speech.AudioError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/chat/{session_id}")
def history(session_id: str):
    s = graph().get_state({"configurable": {"thread_id": session_id}}).values
    return {"history": s.get("history", []) if s else []}


@app.post("/feedback")
def feedback(body: FeedbackIn):
    db.query("UPDATE meta.agent_audit SET feedback = %s WHERE audit_id = "
             "(SELECT max(audit_id) FROM meta.agent_audit WHERE session_id = %s) RETURNING audit_id",
             (1 if body.score > 0 else -1, body.session_id))
    return {"ok": True}


@app.get("/freshness")
def freshness():
    return {"datasets": db.query(
        "SELECT dataset, max(finished_at) AS last_success, max(to_value) AS data_up_to FROM meta.etl_run_log "
        "WHERE status = 'success' GROUP BY dataset")}


@app.get("/health")
def health():
    db.query("SELECT 1 AS ok")
    return {"status": "ok"}
