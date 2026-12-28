"""Chunked extraction: Sonnet reads each chunk and returns findings, then the checker vets them.

The model is behind a small `LLM` interface so tests can swap in a fake (tests/conftest.py).
"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from string import Template
from typing import Any, Callable, Protocol

from pydantic import BaseModel, ValidationError

from . import config, pricing
from .checker import check_findings
from .chunking import Chunk, estimate_tokens
from .models import ExtractionResult, Finding, Source


def load_prompt(name: str) -> str:
    return resources.files("resonance").joinpath("prompts", name).read_text(encoding="utf-8")


# --- the model ------------------------------------------------------------------------------

# Anthropic's recommended refusal handling: on a decline the API re-runs the same request on a
# fallback model it picks for that decline category (for Sonnet 5.5, "cyber" and "frontier_llm"
# declines go to Claude Sonnet 5). Declines it doesn't cover come back as a refusal. Approved by
# the owner on 2026-11-15 for both Sonnet extraction and Opus synthesis.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
STREAM_ATTEMPTS = 2  # one retry for errors that arrive mid-stream
STREAM_RETRY_SECONDS = 5


@dataclass
class ModelReply:
    result: Any  # an instance of the requested output type, or None
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str | None = None
    error: str | None = None  # set when there's no usable result
    served_by: str | None = None  # the model that produced the reply
    fell_back: bool = False  # True if a fallback model took over after a decline
    usage_by_model: dict[str, list[int]] = field(default_factory=dict)  # model -> [input, output]

    def cost(self, requested_model: str) -> float:
        usage = self.usage_by_model or {requested_model: [self.input_tokens, self.output_tokens]}
        return sum(pricing.model_cost(m, i, o) for m, (i, o) in usage.items())


def _usage_by_model(msg, requested_model: str) -> dict[str, list[int]]:
    """Tokens per model. With a fallback, each attempt is listed in usage.iterations and is
    billed at its own model's rates; without one, everything belongs to the served model."""
    out: dict[str, list[int]] = {}
    for it in getattr(msg.usage, "iterations", None) or []:
        model = getattr(it, "model", None)
        if model:
            totals = out.setdefault(model, [0, 0])
            totals[0] += it.input_tokens or 0
            totals[1] += it.output_tokens or 0
    return out or {getattr(msg, "model", None) or requested_model: [msg.usage.input_tokens, msg.usage.output_tokens]}


class LLM(Protocol):
    def call(self, *, model: str, system: str, user: str, max_tokens: int, effort: str,
             output_type: type[BaseModel]) -> ModelReply: ...


class AnthropicLLM:
    """Calls Claude with structured output validated against a Pydantic model."""

    def __init__(self, client=None):
        import anthropic  # imported here so tests never need it
        self._anthropic = anthropic
        self.client = client or anthropic.Anthropic()

    def _stream(self, model, system, user, max_tokens, effort, output_type):
        """Stream one reply. The SDK retries failed requests, but not an error that arrives mid-stream
        (it surfaces as an APIStatusError with status 200, often an overload), so those, and 5xx
        statuses, get one more try here. Live run 20261115T215719Z lost a rewrite to one."""
        a = self._anthropic
        for attempt in range(STREAM_ATTEMPTS):
            try:
                # Streaming because max_tokens is large; get_final_message() waits for the whole reply.
                with self.client.beta.messages.stream(
                    model=model, max_tokens=max_tokens, system=system,
                    messages=[{"role": "user", "content": user}],
                    output_format=output_type, output_config={"effort": effort},
                    betas=[FALLBACK_BETA], fallbacks="default",
                ) as stream:
                    return stream.get_final_message()
            except a.APIStatusError as e:
                transient = e.status_code == 200 or e.status_code >= 500
                if not transient or attempt == STREAM_ATTEMPTS - 1:
                    raise
                time.sleep(STREAM_RETRY_SECONDS)

    def call(self, *, model: str, system: str, user: str, max_tokens: int, effort: str,
             output_type: type[BaseModel]) -> ModelReply:
        a = self._anthropic
        try:
            msg = self._stream(model, system, user, max_tokens, effort, output_type)
        except (a.BadRequestError, a.AuthenticationError, a.PermissionDeniedError, a.NotFoundError) as e:
            return ModelReply(None, error=f"request rejected ({type(e).__name__}): {e.message}")
        except a.RateLimitError:
            return ModelReply(None, error="rate limited after retries")
        except a.APIStatusError as e:
            return ModelReply(None, error=f"API error {e.status_code}")
        except a.APIConnectionError:
            return ModelReply(None, error="network error")
        except (ValidationError, ValueError) as e:
            return ModelReply(None, error=f"reply wasn't valid {output_type.__name__} JSON ({type(e).__name__})")

        usage = _usage_by_model(msg, model)
        reply = ModelReply(None, sum(i for i, _ in usage.values()), sum(o for _, o in usage.values()),
                           msg.stop_reason, served_by=getattr(msg, "model", None) or model,
                           usage_by_model=usage)
        reply.fell_back = any(getattr(b, "type", None) == "fallback" for b in msg.content) or any(
            getattr(it, "type", None) == "fallback_message" for it in (getattr(msg.usage, "iterations", None) or []))
        if msg.stop_reason == "refusal":
            category = getattr(getattr(msg, "stop_details", None), "category", None)
            tried = " and its fallback" if reply.fell_back else ""
            reply.error = f"the model{tried} declined (category: {category})"
        elif msg.stop_reason == "max_tokens":
            reply.error = f"reply hit the {max_tokens}-token limit before finishing"
        else:
            reply.result = getattr(msg, "parsed_output", None)
            if reply.result is None:
                reply.error = f"reply had no parsed {output_type.__name__}"
        return reply


class CappedLLM:
    """Keeps a run under a dollar limit. Before each call it sets aside the most that call could cost: its
    full output limit, twice, in case a fallback model re-runs it. A call that might not fit isn't made."""

    def __init__(self, llm: LLM, limit: float):
        self.llm, self.limit = llm, limit
        self.spent = self._held = 0.0
        self._changed = threading.Condition()

    def call(self, *, model: str, system: str, user: str, max_tokens: int, effort: str,
             output_type: type[BaseModel]) -> ModelReply:
        tokens_in = (len(system) + len(user)) // 3 + 3_000  # on the high side, plus the output schema
        worst = 2 * pricing.model_cost(model, tokens_in, max_tokens)
        with self._changed:
            while self.spent + self._held + worst > self.limit:
                if not self._held:  # nothing running that could free up room
                    return ModelReply(None, error=f"stopped at ${self.spent:.2f}: the next call could pass the "
                                                  f"${self.limit:.2f} limit")
                self._changed.wait()
            self._held += worst
        cost = worst  # if the call dies without reporting its usage, assume the most
        try:
            reply = self.llm.call(model=model, system=system, user=user, max_tokens=max_tokens, effort=effort,
                                  output_type=output_type)
            if reply.input_tokens or not reply.error:
                cost = reply.cost(model)
            return reply
        finally:
            with self._changed:
                self.spent += cost
                self._held = max(0.0, self._held - worst)
                if self._held < 1e-9:
                    self._held = 0.0
                self._changed.notify_all()


# --- estimates ------------------------------------------------------------------------------

@dataclass
class Estimate:
    chunks: int
    input_tokens: int
    typical_output_tokens: int
    max_output_tokens: int
    model: str

    @property
    def typical_cost(self) -> float:
        return pricing.model_cost(self.model, self.input_tokens, self.typical_output_tokens)

    @property
    def max_cost(self) -> float:
        return pricing.model_cost(self.model, self.input_tokens, self.max_output_tokens)


def estimate(chunks: list[Chunk], goal: str | None, model: str = config.EXTRACT_MODEL) -> Estimate:
    system = estimate_tokens(load_prompt("extract_system.txt"))
    overhead = system + estimate_tokens(load_prompt("extract_user.txt") + (goal or "")) + 300  # schema, framing
    return Estimate(
        chunks=len(chunks),
        input_tokens=sum(c.tokens + overhead for c in chunks),
        typical_output_tokens=len(chunks) * config.EXTRACT_TYPICAL_OUTPUT_TOKENS,
        max_output_tokens=len(chunks) * config.EXTRACT_MAX_TOKENS,
        model=model,
    )


# --- running --------------------------------------------------------------------------------

def build_user_prompt(chunk: Chunk, chunk_count: int, goal: str | None) -> str:
    goal_block = f"<reader_goal>\n{goal.strip()}\n</reader_goal>\n" if goal and goal.strip() else ""
    return Template(load_prompt("extract_user.txt")).substitute(
        goal_block=goal_block, chunk_number=chunk.number, chunk_count=chunk_count,
        source_count=len(chunk.sources), sources=chunk.text,
    )


@dataclass
class ChunkResult:
    chunk: Chunk
    findings: list[Finding] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None
    cost: float = 0.0
    served_by: str | None = None
    fell_back: bool = False

    @property
    def passed(self) -> list[Finding]:
        return [f for f in self.findings if f.status == "passed"]

    @property
    def failed(self) -> list[Finding]:
        return [f for f in self.findings if f.status == "failed"]


def extract_chunk(llm: LLM, chunk: Chunk, chunk_count: int, goal: str | None,
                  sources: dict[str, Source], model: str = config.EXTRACT_MODEL) -> ChunkResult:
    reply = llm.call(model=model, system=load_prompt("extract_system.txt"),
                     user=build_user_prompt(chunk, chunk_count, goal),
                     max_tokens=config.EXTRACT_MAX_TOKENS, effort=config.EXTRACT_EFFORT,
                     output_type=ExtractionResult)
    result = ChunkResult(chunk, input_tokens=reply.input_tokens, output_tokens=reply.output_tokens,
                         error=reply.error, cost=reply.cost(model), served_by=reply.served_by,
                         fell_back=reply.fell_back)
    if reply.result is not None:
        result.findings = check_findings(reply.result.findings, chunk.number, sources, set(chunk.source_ids))
    return result


def run_extraction(llm: LLM, chunks: list[Chunk], goal: str | None, sources: list[Source],
                   on_done: Callable[[ChunkResult], None] | None = None,
                   workers: int = config.EXTRACT_WORKERS) -> list[ChunkResult]:
    """Extract every chunk, a few at a time. `on_done` runs in the calling thread as each
    chunk finishes, so it can print and save. Results come back in chunk order."""
    by_id = {s.id: s for s in sources}
    results: dict[int, ChunkResult] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(extract_chunk, llm, c, len(chunks), goal, by_id): c for c in chunks}
        for fut in as_completed(futures):
            chunk = futures[fut]
            try:
                r = fut.result()
            except Exception as e:  # a bug or an unexpected SDK error: keep going with the other chunks
                r = ChunkResult(chunk, error=f"unexpected error: {type(e).__name__}: {e}")
            results[chunk.number] = r
            if on_done:
                on_done(r)
    return [results[c.number] for c in chunks]


# --- saving ---------------------------------------------------------------------------------

def chunk_file(findings_dir: Path, number: int) -> Path:
    return findings_dir / f"chunk_{number:02d}.json"


def save_chunk(findings_dir: Path, r: ChunkResult, model: str = config.EXTRACT_MODEL) -> Path:
    findings_dir.mkdir(parents=True, exist_ok=True)
    path = chunk_file(findings_dir, r.chunk.number)
    payload = {
        "chunk": r.chunk.number,
        "source_ids": r.chunk.source_ids,
        "model": model,
        "served_by": r.served_by,
        "fell_back": r.fell_back,
        "input_tokens": r.input_tokens,
        "output_tokens": r.output_tokens,
        "cost_usd": round(r.cost, 4),
        "error": r.error,
        "passed": len(r.passed),
        "failed": len(r.failed),
        "findings": [f.model_dump() for f in r.findings],
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False))
    return path


def clear_findings(findings_dir: Path) -> None:
    """Remove chunk files from an earlier run, so stale chunks can't mix with new ones.
    Findings are derived data; the sources they came from are untouched."""
    if findings_dir.exists():
        for old in findings_dir.glob("chunk_*.json"):
            old.unlink()
