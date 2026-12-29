"""Synthesis: Opus merges the checked findings into a profile, then writes the talking points.

Only `passed` findings come in, and only the source IDs they checked are offered to the model.
The final citation pass (checker.check_report) runs on whatever comes back.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from string import Template

from . import config, pricing
from .chunking import estimate_tokens
from .deadlines import deadline
from .extract import LLM, ModelReply, load_prompt
from .models import Finding, MatchResult, Profile, Source

PROFILE_SECTIONS = ["background", "values", "hiring_signals", "pet_peeves", "recurring_stories", "writing_style"]


@dataclass
class StepResult:
    name: str
    result: object | None = None
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    served_by: str | None = None
    fell_back: bool = False
    seconds: float = 0.0

    @classmethod
    def from_reply(cls, name: str, reply: ModelReply, model: str) -> "StepResult":
        return cls(name, reply.result, reply.error, reply.input_tokens, reply.output_tokens,
                   reply.cost(model), reply.served_by, reply.fell_back)

    def record(self) -> dict:
        return {"error": self.error, "served_by": self.served_by, "fell_back": self.fell_back,
                "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cost_usd": round(self.cost, 4), "seconds": round(self.seconds, 1)}


# --- inputs ---------------------------------------------------------------------------------

def findings_payload(findings: list[Finding], sources: dict[str, Source]) -> str:
    """Checked findings as compact JSON lines, with each citation's date and kind."""
    lines = []
    for f in findings:
        cites = []
        for c in f.citations:
            s = sources.get(c.source_id)
            cite = {"id": c.source_id, "quote": c.quote}
            if s and s.published_at:
                cite["date"] = s.published_at[:10]
            if c.view != "own":
                cite |= {"view": c.view, "whose": c.whose}
            cites.append(cite)
        lines.append(json.dumps({"category": f.category, "claim": f.claim, "basis": f.basis, "citations": cites},
                                ensure_ascii=False))
    return "\n".join(lines)


def goal_block(goal: str | None) -> str:
    return f"<reader_goal>\n{goal.strip()}\n</reader_goal>\n" if goal and goal.strip() else ""


def build_profile_prompt(findings: list[Finding], sources: dict[str, Source], goal: str | None,
                         now: str = "") -> str:
    return Template(load_prompt("profile_user.txt")).substitute(
        goal_block=now + goal_block(goal), finding_count=len(findings), findings=findings_payload(findings, sources))


def build_match_prompt(profile: Profile, about_me: str, goal: str, person_name: str | None = None,
                       rules_block: str = "", now: str = "", sources: dict[str, Source] | None = None) -> str:
    """`rules_block` holds the person's own rules (YAS-15), which the lead must not break. `sources` gives each cited
    post's date, so the brief can say what's recent (YAS-26)."""
    ids = {i for name in Profile.model_fields for p in getattr(profile, name) for i in p.source_ids}
    dated = sorted(((sources[i].published_at or "")[:10], i) for i in ids if i in (sources or {}))
    dates = "\n".join(f"{i} {day or 'no date'} {sources[i].kind}" + (f", deadline {end}" if (end := deadline(sources[i])) else "")
                      for day, i in reversed(dated))
    name_block = f"<person_name>\n{person_name.strip()}\n</person_name>\n\n" if person_name and person_name.strip() else ""
    return Template(load_prompt("match_user.txt")).substitute(
        name_block=now + name_block, goal=goal.strip(), about_me=about_me.strip(), profile=profile.model_dump_json(indent=1),
        rules_block=rules_block, post_dates=dates)


# --- calls ----------------------------------------------------------------------------------

def write_profile(llm: LLM, findings: list[Finding], sources: dict[str, Source], goal: str | None,
                  model: str = config.SYNTH_MODEL, now: str = "") -> StepResult:
    reply = llm.call(model=model, system=load_prompt("profile_system.txt"),
                     user=build_profile_prompt(findings, sources, goal, now),
                     max_tokens=config.SYNTH_MAX_TOKENS, effort=config.SYNTH_EFFORT, output_type=Profile)
    return StepResult.from_reply("profile", reply, model)


def write_match(llm: LLM, profile: Profile, about_me: str, goal: str, person_name: str | None = None,
                model: str = config.SYNTH_MODEL, rules_block: str = "", now: str = "",
                sources: dict[str, Source] | None = None) -> StepResult:
    reply = llm.call(model=model, system=load_prompt("match_system.txt"),
                     user=build_match_prompt(profile, about_me, goal, person_name, rules_block, now, sources),
                     max_tokens=config.SYNTH_MAX_TOKENS, effort=config.SYNTH_EFFORT, output_type=MatchResult)
    return StepResult.from_reply("match", reply, model)


# --- estimate -------------------------------------------------------------------------------

@dataclass
class SynthEstimate:
    calls: int
    typical_input: int
    max_input: int
    model: str = config.SYNTH_MODEL
    notes: list[str] = field(default_factory=list)

    @property
    def typical_cost(self) -> float:
        return pricing.model_cost(self.model, self.typical_input, self.calls * config.SYNTH_TYPICAL_OUTPUT_TOKENS)

    @property
    def max_cost(self) -> float:
        return pricing.model_cost(self.model, self.max_input, self.calls * config.SYNTH_MAX_TOKENS)


def _match_overhead(about_me: str, goal: str) -> int:
    return estimate_tokens(load_prompt("match_system.txt") + load_prompt("match_user.txt")
                           + about_me + goal) + 500


def estimate_match(profile: Profile, about_me: str, goal: str) -> SynthEstimate:
    """The talking points call alone, for `resonance match` on a saved profile (its size is known)."""
    tokens = _match_overhead(about_me, goal) + estimate_tokens(profile.model_dump_json(indent=1))
    return SynthEstimate(calls=1, typical_input=tokens, max_input=tokens)


def estimate_synthesis(chunk_count: int, about_me: str | None, goal: str | None) -> SynthEstimate:
    """The findings don't exist yet, so their size is taken from the extraction output: about
    the typical output per chunk, and at most the full output limit per chunk."""
    profile_overhead = estimate_tokens(load_prompt("profile_system.txt") + load_prompt("profile_user.txt")
                                       + (goal or "")) + 500
    typical = chunk_count * config.EXTRACT_TYPICAL_OUTPUT_TOKENS + profile_overhead
    worst = chunk_count * config.EXTRACT_MAX_TOKENS + profile_overhead
    calls = 1
    if about_me is not None and goal:
        calls = 2
        match_overhead = _match_overhead(about_me, goal)
        typical += match_overhead + config.SYNTH_TYPICAL_OUTPUT_TOKENS // 2  # the profile comes back in
        worst += match_overhead + config.SYNTH_MAX_TOKENS
    return SynthEstimate(calls=calls, typical_input=typical, max_input=worst)
