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
from string import Template

from . import config, pricing
from .checker import ReportCheck, _keep_ids, _strip_inline, normalize
from .chunking import estimate_tokens
from .extract import LLM, load_prompt
from .models import CloseItem, CloseRead, Critique, Draft, GutPass, GutRead, Profile, Source, WorldModel, WorldPoint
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

@dataclass
class CriticResult:
    world: WorldModel | None = None
    world_reused: bool = False
    gut: GutPass | None = None
    picked: int | None = None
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
        if self.gut is not None and self.picked is not None:
            out["picked"] = self.picked + 1
        if self.critique is not None:
            out["verdict"] = self.critique.verdict
            out["high_flags"] = sum(1 for f in self.critique.flags if f.severity == "High")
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
    return out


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


def estimate_critic(profile_tokens: tuple[int, int], about_me: str, build_world: bool) -> CriticEstimate:
    """`profile_tokens` is (typical, at most): known for a saved profile, guessed before `run`
    writes one. Drafts and the world model are small; they're counted at a fixed size."""
    drafts, world = 1_200, 2_000
    base = estimate_tokens(load_prompt("gut_system.txt") + load_prompt("gut_user.txt")) + drafts + world
    crit = (estimate_tokens(critique_system() + load_prompt("critique_user.txt") + about_me + flag_kinds_text())
            + 500 + world)
    wm = estimate_tokens(load_prompt("world_model_system.txt") + load_prompt("world_model_user.txt"))
    calls = 2 + (1 if build_world else 0)
    typical = base + crit + (wm if build_world else 0) + calls * profile_tokens[0]
    worst = base + crit + (wm if build_world else 0) + calls * profile_tokens[1]
    return CriticEstimate(calls=calls, typical_input=typical, max_input=worst)
