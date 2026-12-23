"""The one place that calls Claude. Every call returns a validated Pydantic object (structured output).

- Model claude-opus-5-5, adaptive thinking (always on for this model), effort set per step.
- The system prompt is fixed text marked for prompt caching, so repeat questions pay mostly for
  the part that changes.
- Server-side refusal fallback is on ("default"): if a safety classifier declines, the API retries
  on Anthropic's recommended fallback model inside the same call.
Credentials: ANTHROPIC_API_KEY on a server, or `ant auth login` on a developer machine.
"""
import contextvars
import time
from functools import lru_cache
from typing import TypeVar

import anthropic
from pydantic import BaseModel

from . import config

T = TypeVar("T", bound=BaseModel)
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    pass


# USD per million tokens (platform.claude.com/docs/en/about-claude/pricing, checked 22 Dec 2026):
# input, 5-minute cache write, cache read, output.
PRICES = {
    "claude-sonnet-5-5": (2.0, 2.5, 0.10, 10.0),
    "claude-sonnet-5-6": (2.0, 2.5, 0.10, 10.0),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50),
    "claude-opus-5-5": (4.0, 5.0, 0.20, 20.0),
    "claude-opus-5-6": (4.0, 5.0, 0.20, 20.0),
}

# Token use of the Claude calls made for the current question. A context variable holding a list: LangGraph
# copies the context into the threads that run nodes, and they all append to the same list.
_usage: contextvars.ContextVar = contextvars.ContextVar("claude_usage", default=None)


def reset_usage() -> None:
    _usage.set([])


def usage() -> dict:
    """Tokens, cost and time of the calls since reset_usage(), summed and per call."""
    return summarize(_usage.get() or [])


def summarize(calls: list) -> dict:
    total = {k: sum(c[k] for c in calls) for k in ("input", "cache_write", "cache_read", "output", "cost_usd", "seconds")}
    total["cost_usd"] = round(total["cost_usd"], 6)
    return {"calls": len(calls), **total, "per_call": calls}


def _record(step: str, response, seconds: float, track: list | None = None) -> None:
    u = response.usage
    c = {"step": step, "model": response.model, "input": u.input_tokens or 0,
         "cache_write": u.cache_creation_input_tokens or 0, "cache_read": u.cache_read_input_tokens or 0,
         "output": u.output_tokens or 0, "seconds": round(seconds, 2)}
    p = PRICES.get(response.model) or PRICES.get(config.MODEL, (0, 0, 0, 0))
    c["cost_usd"] = round((c["input"] * p[0] + c["cache_write"] * p[1] + c["cache_read"] * p[2] + c["output"] * p[3]) / 1e6, 6)
    if track is not None:                 # the graph's own list for this question (works across threads)
        track.append(c)
    calls = _usage.get()
    if calls is not None and calls is not track:
        calls.append(c)


@lru_cache(maxsize=1)
def client() -> anthropic.Anthropic:
    return anthropic.Anthropic(max_retries=3)


def structured(system: str, user: str, schema: type[T], *, effort: str, max_tokens: int,
               thinking: str = "adaptive", track: list | None = None) -> T:
    t0 = time.time()
    response = client().beta.messages.parse(
        model=config.MODEL,
        max_tokens=max_tokens,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user}],
        thinking={"type": thinking},
        output_config={"effort": effort},
        output_format=schema,
        betas=[FALLBACK_BETA],
        fallbacks="default",
    )
    _record(schema.__name__, response, time.time() - t0, track)
    if response.stop_reason == "refusal":
        category = getattr(response.stop_details, "category", None) if response.stop_details else None
        raise LLMError(f"the model declined this request (category: {category})")
    if response.stop_reason == "max_tokens":
        raise LLMError("the model ran out of output space; try a narrower question")
    parsed = response.parsed_output
    if parsed is None:
        raise LLMError("the model returned no structured output")
    return parsed
