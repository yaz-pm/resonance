"""Persona critic (YAS-10): Opus predicts how the person would read a message, in the third person.

Two calls:
  1. world model: built once per profile from the cited profile, then reused. It holds the person's rules;
  2. critique: a full read of one message the owner wrote (`resonance critique`, YAS-14).

Drafting, the gut pass over several drafts and the rewrite loop were cut in YAS-21; they're in git history.

The checked IDs are the ones the saved profile cites. The same rule as the rest of the report
applies: IDs outside that set are dropped, and a claim left with none is removed. Close-read
reactions are the exception: their text is kept and marked "no citation". A change is kept only if
the text it says it replaces is really in the message.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from string import Template

from . import config, pricing
from .checker import ReportCheck, _keep_ids, _strip_inline, normalize
from .chunking import estimate_tokens
from .deadlines import named_anywhere, passed as deadline_passed
from .extract import LLM, load_prompt
from .models import (Change, CloseItem, CloseRead, Critique, Draft, Flag, MatchResult, Profile, Source,
                     WorldModel, WorldPoint)
from .support import final_check
from .synth import StepResult

WORLD_SECTIONS = ["their_rules", "daily_reality", "psychology", "inbox_behavior"]
RULE_FLAG = "broke their rule"


# --- the person's rules (YAS-15) --------------------------------------------------------------

def word_limit(world: WorldModel | None) -> int:
    """The body's word limit: the default ceiling, or lower if one of the person's rules says so."""
    if world is None or not world.max_words:
        return config.MESSAGE_MAX_WORDS
    return min(config.MESSAGE_MAX_WORDS, max(world.max_words, config.RULE_MIN_WORDS))


def rules_block(world: WorldModel | None) -> str:
    """The person's rules, for the talking points prompt, or "" when there are none."""
    if world is None or not world.their_rules:
        return ""
    rules = "\n".join(f"- {r.text}" for r in world.their_rules)
    return (f"<their_rules>\nThe person's own rules for being written to. Follow every one strictly.\n{rules}\n"
            f"Word limit for the body: {word_limit(world)} words.\n</their_rules>\n\n")


def _rule_ids(world: WorldModel | None) -> list[str]:
    ids: list[str] = []
    for r in (world.their_rules if world else []):
        ids += [i for i in r.source_ids if i not in ids]
    return ids


# --- prompts --------------------------------------------------------------------------------

def _name_block(person_name: str | None) -> str:
    return f"<person_name>\n{person_name.strip()}\n</person_name>\n\n" if person_name and person_name.strip() else ""


def message_text(d: Draft) -> str:
    return f"Subject: {d.subject.strip()}\n\n{d.body.strip()}"


def flag_kinds_text() -> str:
    return "\n".join(f"- {k}" + (f" ({config.CRITIC_FLAG_HINTS[k]})" if k in config.CRITIC_FLAG_HINTS else "")
                     for k in config.CRITIC_FLAG_KINDS)


def build_world_model_prompt(profile: Profile, person_name: str | None, now: str = "") -> str:
    return Template(load_prompt("world_model_user.txt")).substitute(
        name_block=now + _name_block(person_name), profile=profile.model_dump_json(indent=1))


def critique_system() -> str:
    return Template(load_prompt("critique_system.txt")).substitute(max_changes=config.CRITIC_MAX_CHANGES)


def brief_text(brief: MatchResult | None) -> str:
    """The advice the writer was given. The overlaps and the gap stay out: the critic judges the message alone."""
    if brief is None:
        return "None."
    parts = (("Say this if only one thing", brief.one_thing and brief.one_thing.text, brief.one_thing),
             ("Lead with", brief.lead_angle.angle, brief.lead_angle),
             ("Reference this", brief.reference and brief.reference.text, brief.reference))
    return "\n".join(f"- {label}: {text} (sources: {', '.join(p.source_ids)})" for label, text, p in parts if text)


def build_critique_prompt(world: WorldModel, profile: Profile, draft: Draft, about_me: str,
                          person_name: str | None, now: str = "", brief: MatchResult | None = None) -> str:
    return Template(load_prompt("critique_user.txt")).substitute(
        name_block=now + _name_block(person_name), world_model=world.model_dump_json(indent=1),
        profile=profile.model_dump_json(indent=1), about_me=about_me.strip(), flag_kinds=flag_kinds_text(),
        brief=brief_text(brief), message=message_text(draft))


# --- calls ----------------------------------------------------------------------------------

def _call(llm: LLM, name: str, system: str, user: str, output_type) -> StepResult:
    reply = llm.call(model=config.CRITIC_MODEL, system=system, user=user, max_tokens=config.CRITIC_MAX_TOKENS,
                     effort=config.CRITIC_EFFORT, output_type=output_type)
    return StepResult.from_reply(name, reply, config.CRITIC_MODEL)


def write_world_model(llm: LLM, profile: Profile, person_name: str | None, now: str = "") -> StepResult:
    return _call(llm, "world_model", load_prompt("world_model_system.txt"),
                 build_world_model_prompt(profile, person_name, now), WorldModel)


def write_critique(llm: LLM, world: WorldModel, profile: Profile, draft: Draft, about_me: str,
                   person_name: str | None, now: str = "", brief: MatchResult | None = None) -> StepResult:
    return _call(llm, "critique", critique_system(),
                 build_critique_prompt(world, profile, draft, about_me, person_name, now, brief), Critique)


# --- checks ---------------------------------------------------------------------------------

def check_world_model(world: WorldModel, verified: set[str], sources: dict[str, Source],
                      check: ReportCheck) -> WorldModel:
    sections = {}
    for name in WORLD_SECTIONS:
        points = []
        for i, p in enumerate(getattr(world, name), 1):
            text = _strip_inline(p.text, check)
            ids = _keep_ids(p.source_ids, f"world model {name} #{i}", verified, sources, check, text, p.basis,
                            may_share=name != "their_rules")  # a rule can't rest on someone else's view (YAS-22)
            if ids:
                points.append(p.model_copy(update={"text": text, "source_ids": ids, "inferred": False}))
            elif p.inferred and name != "their_rules":  # a rule must rest on their own words
                points.append(WorldPoint(text=text, source_ids=[], inferred=True))
            else:
                check.removed.append(f"world model {name}: {text}")
        sections[name] = points
    max_words = world.max_words if sections["their_rules"] and world.max_words and world.max_words > 0 else None
    return WorldModel(**sections, max_words=max_words)


def _check_item(item: CloseItem, where: str, verified: set[str], sources: dict[str, Source],
                check: ReportCheck) -> CloseItem:
    ids = _keep_ids(item.source_ids, where, verified, sources, check, item.text)
    return CloseItem(text=_strip_inline(item.text, check), source_ids=ids, uncited=not ids)


def _in_draft(text: str, draft: Draft) -> bool:
    """True if `text` is in the draft. The critic sees the message as "Subject: ..." then the body,
    so a quoted subject may keep that label."""
    t = normalize(text).strip("\"' ")
    if t.lower().startswith("subject:"):
        t = t[len("subject:"):].strip()
    return bool(t) and (t in normalize(draft.body) or t in normalize(draft.subject))


def check_critique(c: Critique, draft: Draft, verified: set[str], sources: dict[str, Source],
                   check: ReportCheck, world: WorldModel | None = None) -> Critique:
    """Apply the citation rules, force broken-rule flags to High, and add a High length flag when the
    body is over the word limit (counted here, not judged by the model)."""
    c = _check_critique(c, draft, verified, sources, check)
    flags = [_enforce_severity(f) for f in c.flags]
    words, limit = len(draft.body.split()), word_limit(world)
    if words > limit:
        flags.append(Flag(kind="length", location="whole message", severity="High",
                          issue=f"{words} words, over their {limit}-word limit (counted).", source_ids=_rule_ids(world)))
    return c.model_copy(update={"flags": flags})


SEVERITY_RANK = {"High": 0, "Medium": 1, "Low": 2}


def _enforce_severity(f: Flag) -> Flag:
    """Severities the owner fixed: a broken rule is always High (YAS-15), a confessed weakness at least
    Medium (YAS-16)."""
    if f.kind in config.FORCED_SEVERITY:
        return f.model_copy(update={"severity": config.FORCED_SEVERITY[f.kind]})
    floor = config.MIN_SEVERITY.get(f.kind)
    if floor and SEVERITY_RANK[f.severity] > SEVERITY_RANK[floor]:
        return f.model_copy(update={"severity": floor})
    return f


def _check_critique(c: Critique, draft: Draft, verified: set[str], sources: dict[str, Source],
                    check: ReportCheck) -> Critique:
    close = None
    if c.close_read is not None:
        close = CloseRead(**{name: _check_item(getattr(c.close_read, name), f"critique {name}", verified,
                                               sources, check)
                             for name in CloseRead.model_fields})
    flags = []
    for i, f in enumerate(c.flags, 1):
        ids = _keep_ids(f.source_ids, f"flag #{i}", verified, sources, check, f.issue)
        if ids or f.kind in config.WORDING_FLAG_KINDS:  # wording flags need no citation (YAS-16)
            flags.append(f.model_copy(update={"issue": _strip_inline(f.issue, check), "source_ids": ids,
                                              "about_wording": not ids}))
        else:
            check.removed.append(f"flag ({f.kind}): {f.issue}")
    changes = []
    for i, ch in enumerate(c.changes[:config.CRITIC_MAX_CHANGES], 1):
        ids = _keep_ids(ch.source_ids, f"change #{i}", verified, sources, check, ch.why)
        if not ids and not ch.about_wording:
            check.removed.append(f"change: {ch.current}")
        elif not _in_draft(ch.current, draft):
            check.removed.append(f"change (its text isn't in the draft): {ch.current}")
        else:
            changes.append(ch.model_copy(update={"why": _strip_inline(ch.why, check),
                                                 "rewrite": _strip_inline(ch.rewrite, check), "source_ids": ids,
                                                 "deadline_passed": deadline_passed(ch.rewrite, ids, sources)
                                                                    or named_anywhere(ch.rewrite, sources)}))
    b = c.brief_check and c.brief_check.model_copy(update={
        "text": _strip_inline(c.brief_check.text, check),
        "source_ids": _keep_ids(c.brief_check.source_ids, "critique brief check", verified, sources, check, c.brief_check.text)})
    return c.model_copy(update={
        "brief_check": b,
        "subject_reaction": _strip_inline(c.subject_reaction, check),
        "opening_reaction": _strip_inline(c.opening_reaction, check),
        "verdict_reason": _strip_inline(c.verdict_reason, check),
        "first_look_source_ids": _keep_ids(c.first_look_source_ids, "critique first look", verified, sources, check,
                                           f"{c.subject_reaction} {c.opening_reaction}"),
        "verdict_source_ids": _keep_ids(c.verdict_source_ids, "critique verdict", verified, sources, check,
                                        c.verdict_reason),
        "close_read": close, "flags": flags, "changes": changes})


# --- the whole critic -----------------------------------------------------------------------

@dataclass
class CriticResult:
    world: WorldModel | None = None
    world_reused: bool = False
    critique: Critique | None = None
    steps: dict[str, StepResult] = field(default_factory=dict)
    error: str | None = None

    @property
    def cost(self) -> float:
        return sum(s.cost for s in self.steps.values())

    def record(self) -> dict:
        out: dict = {"model": config.CRITIC_MODEL, "world_model": "reused" if self.world_reused else "built",
                     "error": self.error, "cost_usd": round(self.cost, 4),
                     "input_tokens": sum(s.input_tokens for s in self.steps.values()),
                     "output_tokens": sum(s.output_tokens for s in self.steps.values())}
        out["calls"] = {name: s.record() for name, s in self.steps.items()}
        if self.critique is not None:
            out["verdict"] = self.critique.verdict
            out["high_flags"] = sum(1 for f in self.critique.flags if f.severity == "High")
        return out


def build_world(llm: LLM, profile: Profile, person_name: str | None, saved: WorldModel | None, verified: set[str],
                sources: dict[str, Source], check: ReportCheck, step, now: str = "") -> CriticResult:
    """The world model, before the talking points, so they fit the person's rules (YAS-15).
    `saved` is the profile's saved world model, reused when given. The result carries any error."""
    out = CriticResult()
    world = saved
    if world is None:
        s = step("Working out how they read messages", lambda: write_world_model(llm, profile, person_name, now))
        out.steps["world_model"] = s
        if s.error:
            out.error = f"world model: {s.error}"
            return out
        world, checked = final_check(llm, s.result, verified, sources, now, check, step, "world_model")
        if checked:
            out.steps["check_world_model"] = checked
    else:
        out.world_reused = True
    out.world = check_world_model(world, verified, sources, check)
    return out


_SUBJECT_RE = re.compile(r"^[*_]*subject[*_]*\s*:\s*[*_]*\s*(.*?)\s*$", re.I)


def parse_own_draft(text: str) -> Draft:
    """The owner's own message (YAS-14): an optional "Subject: ..." line first, then the body."""
    lines = text.strip().splitlines()
    subject = ""
    if lines:
        m = _SUBJECT_RE.match(lines[0].strip())
        if m:
            subject, lines = m.group(1).strip("*_ "), lines[1:]
    return Draft(subject=subject, body="\n".join(lines).strip())


def critique_own(llm: LLM, out: CriticResult, *, profile: Profile, draft: Draft, about_me: str,
                 person_name: str | None, verified: set[str], sources: dict[str, Source], check: ReportCheck,
                 step, now: str = "", brief: MatchResult | None = None) -> CriticResult:
    """One full read of the owner's own text against the saved world model (YAS-14). No rewrites."""
    if out.world is None:
        return out
    s = step("Full read of your draft", lambda: write_critique(llm, out.world, profile, draft, about_me,
                                                                person_name, now, brief))
    out.steps["critique"] = s
    if s.error:
        out.error = f"critique: {s.error}"
        return out
    result, checked = final_check(llm, s.result, verified, sources, now, check, step, "critique")
    if checked:
        out.steps["check_critique"] = checked
    if brief is None:
        result = result.model_copy(update={"brief_check": None})
    out.critique = check_critique(result, draft, verified, sources, check, out.world)
    return out


# --- estimate -------------------------------------------------------------------------------

@dataclass
class CriticEstimate:
    calls: int
    typical_input: int
    max_input: int
    model: str = config.CRITIC_MODEL
    typical_output: int = config.CRITIC_TYPICAL_OUTPUT_TOKENS

    @property
    def typical_cost(self) -> float:
        return pricing.model_cost(self.model, self.typical_input, self.calls * self.typical_output)

    @property
    def max_cost(self) -> float:
        return pricing.model_cost(self.model, self.max_input, self.calls * config.CRITIC_MAX_TOKENS)


def estimate_world(profile_tokens: int) -> CriticEstimate:
    """The world model alone. `profile_tokens` is known for a saved profile, guessed before `run` writes one."""
    size = estimate_tokens(load_prompt("world_model_system.txt") + load_prompt("world_model_user.txt")) + profile_tokens
    return CriticEstimate(calls=1, typical_input=size, max_input=size)


def estimate_own_critique(profile_tokens: int, about_me: str, draft: Draft) -> CriticEstimate:
    """One full read with a saved world model (YAS-14)."""
    text = critique_system() + load_prompt("critique_user.txt") + about_me + flag_kinds_text() + message_text(draft)
    return CriticEstimate(calls=1, typical_input=estimate_tokens(text) + 2_000 + profile_tokens,
                          max_input=estimate_tokens(text) + 2_000 + profile_tokens,
                          typical_output=config.OWN_CRITIQUE_TYPICAL_OUTPUT_TOKENS)
