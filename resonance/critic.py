"""Persona critic (YAS-10): Opus plays the person and reads the drafts as they would.

Three calls (plans/design_persona_critic.md):
  1. world model: built once per profile from the cited profile, then reused;
  2. gut pass: the first two seconds on every draft, and which one to read in full;
  3. critique: the full two-pass read of the picked draft.

The checked IDs are the ones the saved profile cites. The same rule as the rest of the report
applies: IDs outside that set are dropped, and a claim left with none is removed. Gut and
close-read reactions are the exception: their text is kept and marked "no citation". A change is
kept only if the text it says it replaces is really in the draft.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from string import Template

from . import config, pricing
from .checker import ReportCheck, _keep_ids, _strip_inline, normalize
from .chunking import estimate_tokens
from .extract import LLM, load_prompt
from .models import (Change, CloseItem, CloseRead, Critique, Draft, GutPass, GutRead, Profile, Source, WorldModel,
                     WorldPoint)
from .synth import StepResult

WORLD_SECTIONS = ["daily_reality", "psychology", "inbox_behavior"]


# --- prompts --------------------------------------------------------------------------------

def _name_block(person_name: str | None) -> str:
    return f"<person_name>\n{person_name.strip()}\n</person_name>\n\n" if person_name and person_name.strip() else ""


def message_text(d: Draft) -> str:
    return f"Subject: {d.subject.strip()}\n\n{d.body.strip()}"


def flag_kinds_text() -> str:
    return "\n".join(f"- {k}" + (f" ({config.CRITIC_FLAG_HINTS[k]})" if k in config.CRITIC_FLAG_HINTS else "")
                     for k in config.CRITIC_FLAG_KINDS)


def build_world_model_prompt(profile: Profile, person_name: str | None) -> str:
    return Template(load_prompt("world_model_user.txt")).substitute(
        name_block=_name_block(person_name), profile=profile.model_dump_json(indent=1))


def build_gut_prompt(world: WorldModel, profile: Profile, drafts: list[Draft], person_name: str | None) -> str:
    messages = "\n\n".join(f'<message strategy="{d.strategy}">\n{message_text(d)}\n</message>' for d in drafts)
    return Template(load_prompt("gut_user.txt")).substitute(
        name_block=_name_block(person_name), world_model=world.model_dump_json(indent=1),
        profile=profile.model_dump_json(indent=1), messages=messages)


def critique_system() -> str:
    return Template(load_prompt("critique_system.txt")).substitute(max_changes=config.CRITIC_MAX_CHANGES)


def build_critique_prompt(world: WorldModel, profile: Profile, draft: Draft, about_me: str,
                          person_name: str | None) -> str:
    return Template(load_prompt("critique_user.txt")).substitute(
        name_block=_name_block(person_name), world_model=world.model_dump_json(indent=1),
        profile=profile.model_dump_json(indent=1), about_me=about_me.strip(), flag_kinds=flag_kinds_text(),
        message=message_text(draft))


def changes_text(changes: list[Change]) -> str:
    return "\n\n".join(f"{i}. Current: \"{' '.join(c.current.split())}\"\n   Why it doesn't work: {c.why}\n"
                       f"   Suggested rewrite: \"{' '.join(c.rewrite.split())}\""
                       for i, c in enumerate(changes, 1))


def build_rewrite_prompt(draft: Draft, changes: list[Change], about_me: str, person_name: str | None) -> str:
    return Template(load_prompt("rewrite_user.txt")).substitute(
        name_block=_name_block(person_name), about_me=about_me.strip(), channel=config.DRAFT_CHANNEL,
        max_words=config.DRAFT_MAX_WORDS, strategy=draft.strategy, message=message_text(draft),
        changes=changes_text(changes))


# --- calls ----------------------------------------------------------------------------------

def _call(llm: LLM, name: str, system: str, user: str, output_type) -> StepResult:
    reply = llm.call(model=config.CRITIC_MODEL, system=system, user=user, max_tokens=config.CRITIC_MAX_TOKENS,
                     effort=config.CRITIC_EFFORT, output_type=output_type)
    return StepResult.from_reply(name, reply, config.CRITIC_MODEL)


def write_world_model(llm: LLM, profile: Profile, person_name: str | None) -> StepResult:
    return _call(llm, "world_model", load_prompt("world_model_system.txt"),
                 build_world_model_prompt(profile, person_name), WorldModel)


def write_gut_pass(llm: LLM, world: WorldModel, profile: Profile, drafts: list[Draft],
                   person_name: str | None) -> StepResult:
    return _call(llm, "gut_pass", load_prompt("gut_system.txt"),
                 build_gut_prompt(world, profile, drafts, person_name), GutPass)


def write_critique(llm: LLM, world: WorldModel, profile: Profile, draft: Draft, about_me: str,
                   person_name: str | None) -> StepResult:
    return _call(llm, "critique", critique_system(),
                 build_critique_prompt(world, profile, draft, about_me, person_name), Critique)


def write_rewrite(llm: LLM, draft: Draft, changes: list[Change], about_me: str, person_name: str | None) -> StepResult:
    """The writer, not the critic: the same Opus model as the drafts step, with its own prompt."""
    reply = llm.call(model=config.SYNTH_MODEL, system=load_prompt("rewrite_system.txt"),
                     user=build_rewrite_prompt(draft, changes, about_me, person_name),
                     max_tokens=config.SYNTH_MAX_TOKENS, effort=config.SYNTH_EFFORT, output_type=Draft)
    return StepResult.from_reply("rewrite", reply, config.SYNTH_MODEL)


# --- checks ---------------------------------------------------------------------------------

def check_world_model(world: WorldModel, verified: set[str], sources: dict[str, Source],
                      check: ReportCheck) -> WorldModel:
    sections = {}
    for name in WORLD_SECTIONS:
        points = []
        for i, p in enumerate(getattr(world, name), 1):
            text = _strip_inline(p.text, check)
            ids = _keep_ids(p.source_ids, f"world model {name} #{i}", verified, sources, check)
            if ids:
                points.append(WorldPoint(text=text, source_ids=ids, inferred=False))
            elif p.inferred:
                points.append(WorldPoint(text=text, source_ids=[], inferred=True))
            else:
                check.removed.append(f"world model {name}: {text}")
        sections[name] = points
    return WorldModel(**sections)


def pick_draft(gut: GutPass, drafts: list[Draft], check: ReportCheck) -> int:
    """Index of the draft to read in full."""
    names = [d.strategy.strip().lower() for d in drafts]
    if gut.pick.strip().lower() in names:
        return names.index(gut.pick.strip().lower())
    by_name = {r.strategy.strip().lower(): r for r in gut.reads}
    fallback = next((i for i, n in enumerate(names) if by_name.get(n) and by_name[n].survives == "yes"), 0)
    check.warnings.append(f"The gut pass picked '{gut.pick}', which isn't a draft; reading "
                          f"'{drafts[fallback].strategy}' instead.")
    return fallback


def check_gut(gut: GutPass, verified: set[str], sources: dict[str, Source], check: ReportCheck) -> GutPass:
    reads = []
    for r in gut.reads:
        ids = _keep_ids(r.source_ids, f"gut pass '{r.strategy}'", verified, sources, check)
        reads.append(r.model_copy(update={
            "subject_reaction": _strip_inline(r.subject_reaction, check),
            "opening_reaction": _strip_inline(r.opening_reaction, check),
            "source_ids": ids, "uncited": not ids}))
    return gut.model_copy(update={"reads": reads, "pick_reason": _strip_inline(gut.pick_reason, check)})


def _check_item(item: CloseItem, where: str, verified: set[str], sources: dict[str, Source],
                check: ReportCheck) -> CloseItem:
    ids = _keep_ids(item.source_ids, where, verified, sources, check)
    return CloseItem(text=_strip_inline(item.text, check), source_ids=ids, uncited=not ids)


def _in_draft(text: str, draft: Draft) -> bool:
    """True if `text` is in the draft. The critic sees the message as "Subject: ..." then the body,
    so a quoted subject may keep that label."""
    t = normalize(text).strip("\"' ")
    if t.lower().startswith("subject:"):
        t = t[len("subject:"):].strip()
    return bool(t) and (t in normalize(draft.body) or t in normalize(draft.subject))


def check_critique(c: Critique, draft: Draft, verified: set[str], sources: dict[str, Source],
                   check: ReportCheck) -> Critique:
    close = None
    if c.close_read is not None:
        close = CloseRead(**{name: _check_item(getattr(c.close_read, name), f"critique {name}", verified,
                                               sources, check)
                             for name in CloseRead.model_fields})
    flags = []
    for i, f in enumerate(c.flags, 1):
        ids = _keep_ids(f.source_ids, f"flag #{i}", verified, sources, check)
        if ids:
            flags.append(f.model_copy(update={"issue": _strip_inline(f.issue, check), "source_ids": ids}))
        else:
            check.removed.append(f"flag ({f.kind}): {f.issue}")
    changes = []
    for i, ch in enumerate(c.changes[:config.CRITIC_MAX_CHANGES], 1):
        ids = _keep_ids(ch.source_ids, f"change #{i}", verified, sources, check)
        if not ids:
            check.removed.append(f"change: {ch.current}")
        elif not _in_draft(ch.current, draft):
            check.removed.append(f"change (its text isn't in the draft): {ch.current}")
        else:
            changes.append(ch.model_copy(update={"why": _strip_inline(ch.why, check),
                                                 "rewrite": _strip_inline(ch.rewrite, check), "source_ids": ids}))
    return c.model_copy(update={
        "subject_reaction": _strip_inline(c.subject_reaction, check),
        "opening_reaction": _strip_inline(c.opening_reaction, check),
        "verdict_reason": _strip_inline(c.verdict_reason, check),
        "close_read": close, "flags": flags, "changes": changes})


# --- the whole critic -----------------------------------------------------------------------

VERDICT_RANK = {"Yes": 0, "Maybe": 1, "No": 2}


@dataclass
class Version:
    """One version of the picked draft: the original (number 0) or a rewrite, with its full read."""

    draft: Draft
    critique: Critique | None = None  # None if the loop stopped before reading it
    applied: list[Change] = field(default_factory=list)  # the changes the writer applied to get here
    confirm: list[str] = field(default_factory=list)  # applied "confirm first" rewrites to check before sending
    change_share: float | None = None  # share of words changed from the previous version

    def score(self) -> tuple:
        c = self.critique
        return (VERDICT_RANK[c.verdict], sum(f.severity == "High" for f in c.flags), len(c.flags))


def word_change(a: Draft, b: Draft) -> float:
    """Share of words that differ between two versions (subject and body)."""
    wa, wb = message_text(a).split(), message_text(b).split()
    return 1 - SequenceMatcher(None, wa, wb, autojunk=False).ratio()


@dataclass
class CriticResult:
    world: WorldModel | None = None
    world_reused: bool = False
    gut: GutPass | None = None
    picked: int | None = None
    critique: Critique | None = None  # the first full read (of the draft as written)
    versions: list[Version] = field(default_factory=list)
    stop_reason: str | None = None
    steps: dict[str, StepResult] = field(default_factory=dict)
    error: str | None = None

    @property
    def cost(self) -> float:
        return sum(s.cost for s in self.steps.values())

    @property
    def best(self) -> int | None:
        """The version with the best verdict, then fewest High flags, then fewest flags; earlier wins ties."""
        read = [i for i, v in enumerate(self.versions) if v.critique is not None]
        return min(read, key=lambda i: (self.versions[i].score(), i)) if read else None

    def record(self) -> dict:
        out: dict = {"model": config.CRITIC_MODEL, "world_model": "reused" if self.world_reused else "built",
                     "error": self.error, "cost_usd": round(self.cost, 4),
                     "input_tokens": sum(s.input_tokens for s in self.steps.values()),
                     "output_tokens": sum(s.output_tokens for s in self.steps.values())}
        out["calls"] = {name: s.record() for name, s in self.steps.items()}
        if self.gut is not None and self.picked is not None:
            out["picked"] = self.picked + 1
        if self.critique is not None:
            out["verdict"] = self.critique.verdict
            out["high_flags"] = sum(1 for f in self.critique.flags if f.severity == "High")
        if self.versions:
            out["rewrites"] = len(self.versions) - 1
            out["stop_reason"] = self.stop_reason
            out["best_version"] = self.best
            out["versions"] = [{"verdict": v.critique.verdict if v.critique else None,
                                "high_flags": sum(f.severity == "High" for f in v.critique.flags) if v.critique else None,
                                "words": len(v.draft.body.split()), "change_share":
                                    round(v.change_share, 3) if v.change_share is not None else None,
                                "confirm_first": len(v.confirm)} for v in self.versions]
        return out


def run_critic(llm: LLM, *, profile: Profile, drafts: list[Draft], about_me: str, person_name: str | None,
               verified: set[str], sources: dict[str, Source], check: ReportCheck,
               world: WorldModel | None, step) -> CriticResult:
    """Run the critic. `world` is a saved world model to reuse, or None to build one. `step` wraps
    each call (prints, timing). Stops at the first failed call and says which in `error`."""
    out = CriticResult()
    if world is None:
        s = step("Building their world model", lambda: write_world_model(llm, profile, person_name))
        out.steps["world_model"] = s
        if s.error:
            out.error = f"world model: {s.error}"
            return out
        world = s.result
    else:
        out.world_reused = True
    out.world = check_world_model(world, verified, sources, check)

    s = step("Gut pass on the drafts", lambda: write_gut_pass(llm, out.world, profile, drafts, person_name))
    out.steps["gut_pass"] = s
    if s.error:
        out.error = f"gut pass: {s.error}"
        return out
    out.gut = check_gut(s.result, verified, sources, check)
    out.picked = pick_draft(out.gut, drafts, check)

    picked = drafts[out.picked]
    s = step(f"Full read of Draft {out.picked + 1} ({picked.strategy})",
             lambda: write_critique(llm, out.world, profile, picked, about_me, person_name))
    out.steps["critique"] = s
    if s.error:
        out.error = f"critique: {s.error}"
        return out
    out.critique = check_critique(s.result, picked, verified, sources, check)
    out.versions = [Version(draft=picked, critique=out.critique)]
    _rewrite_loop(llm, out, about_me, person_name, profile, verified, sources, check, step)
    return out


def _check_rewrite(new: Draft, old: Draft, n: int, check: ReportCheck) -> Draft:
    body = _strip_inline(new.body, check)
    if new.strategy.strip().lower() != old.strategy.strip().lower():
        check.warnings.append(f"Rewrite {n} came back as strategy '{new.strategy}'; kept '{old.strategy}'.")
    words = len(body.split())
    if words > config.DRAFT_MAX_WORDS:
        check.warnings.append(f"Rewrite {n} is {words} words, over the {config.DRAFT_MAX_WORDS}-word limit.")
    return Draft(strategy=old.strategy, subject=_strip_inline(new.subject, check), body=body)


def _rewrite_loop(llm: LLM, out: CriticResult, about_me: str, person_name: str | None, profile: Profile,
                  verified: set[str], sources: dict[str, Source], check: ReportCheck, step) -> None:
    """Rewrite the picked draft with the critic's top changes and read it again, until the person would
    reply with no High flags, a rewrite barely changes anything, or the rewrite limit is reached.
    The first rewrite always happens when there are changes, even after a Yes (owner's choice, 2026-11-15)."""
    for n in range(1, config.CRITIC_MAX_REWRITES + 1):
        last = out.versions[-1]
        c = last.critique
        if n > 1 and c.verdict == "Yes" and not any(f.severity == "High" for f in c.flags):
            out.stop_reason = "yes with no High flags"
            return
        top = c.changes[:config.REWRITE_TOP_CHANGES]
        if not top:
            out.stop_reason = "no changes to apply"
            return
        s = step(f"Rewrite {n} (top {len(top)} changes)", lambda: write_rewrite(llm, last.draft, top, about_me,
                                                                              person_name))
        out.steps[f"rewrite_{n}"] = s
        if s.error:
            out.error, out.stop_reason = f"rewrite {n}: {s.error}", "error"
            return
        new = _check_rewrite(s.result, last.draft, n, check)
        confirm = [ch.rewrite for ch in top if ch.needs_confirmation]
        version = Version(draft=new, applied=top, confirm=confirm, change_share=word_change(last.draft, new))
        out.versions.append(version)
        if version.change_share < config.REWRITE_MIN_CHANGE:
            out.stop_reason = f"rewrite {n} changed under {config.REWRITE_MIN_CHANGE:.0%} of words"
            return
        s = step(f"Full read of rewrite {n}", lambda: write_critique(llm, out.world, profile, new, about_me,
                                                                     person_name))
        out.steps[f"critique_{n + 1}"] = s
        if s.error:
            out.error, out.stop_reason = f"critique of rewrite {n}: {s.error}", "error"
            return
        version.critique = check_critique(s.result, new, verified, sources, check)
    last = out.versions[-1].critique
    out.stop_reason = ("yes with no High flags" if last.verdict == "Yes" and not any(f.severity == "High" for f in last.flags)
                       else f"reached the {config.CRITIC_MAX_REWRITES}-rewrite limit")


# --- estimate -------------------------------------------------------------------------------

@dataclass
class CriticEstimate:
    calls: int
    typical_input: int
    max_input: int
    model: str = config.CRITIC_MODEL

    @property
    def typical_cost(self) -> float:
        return pricing.model_cost(self.model, self.typical_input, self.calls * config.CRITIC_TYPICAL_OUTPUT_TOKENS)

    @property
    def max_cost(self) -> float:
        return pricing.model_cost(self.model, self.max_input, self.calls * config.CRITIC_MAX_TOKENS)


def estimate_critic(profile_tokens: tuple[int, int], about_me: str, build_world: bool) -> "LoopEstimate":
    """`profile_tokens` is (typical, at most): known for a saved profile, guessed before `run`
    writes one. Drafts and the world model are small; they're counted at a fixed size."""
    drafts, world = 1_200, 2_000
    base = estimate_tokens(load_prompt("gut_system.txt") + load_prompt("gut_user.txt")) + drafts + world
    crit = (estimate_tokens(critique_system() + load_prompt("critique_user.txt") + about_me + flag_kinds_text())
            + 500 + world)
    wm = estimate_tokens(load_prompt("world_model_system.txt") + load_prompt("world_model_user.txt"))
    rewrite = estimate_tokens(load_prompt("rewrite_system.txt") + load_prompt("rewrite_user.txt") + about_me) + 1_500
    calls = 2 + (1 if build_world else 0)
    first = CriticEstimate(calls=calls, typical_input=base + crit + (wm if build_world else 0) + calls * profile_tokens[0],
                           max_input=base + crit + (wm if build_world else 0) + calls * profile_tokens[1])
    # Each round is one rewrite and one more full read. "About" assumes one round, "at most" every round.
    one_round = CriticEstimate(calls=2, typical_input=rewrite + crit + profile_tokens[0],
                               max_input=rewrite + crit + profile_tokens[1])
    return LoopEstimate(first, one_round, config.CRITIC_MAX_REWRITES)


@dataclass
class LoopEstimate:
    first: CriticEstimate
    round: CriticEstimate
    max_rounds: int
    model: str = config.CRITIC_MODEL

    @property
    def typical_cost(self) -> float:
        return self.first.typical_cost + self.round.typical_cost

    @property
    def max_cost(self) -> float:
        return self.first.max_cost + self.max_rounds * self.round.max_cost
