"""Does each claim say exactly what its posts say, and no more? (YAS-24)

Two parts, run on the profile, the world model, the talking points and the critique:
  1. a final check: the model reads each claim next to the full text of the posts it cites, and keeps, softens or
     drops it. It's asked once more about a claim it skipped, or whose rewrite is no longer advice (YAS-26). A claim
     that still fails is dropped;
  2. rules in code, applied afterwards, so a softened claim has to pass them too:
     - a word like "often" needs several posts;
     - a claim whose newest post isn't recent has to say when.
Dropping a claim means taking away its source IDs; the citation rules in checker.py then remove and list it.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from . import config, pricing
from .checker import ReportCheck, post_dates
from .chunking import estimate_tokens, format_source
from .extract import LLM, load_prompt
from .models import Critique, MatchResult, Person, Profile, Source, SupportResult, WorldModel
from .synth import StepResult


def today() -> date:
    """In one place, so tests can fix it."""
    return date.today()


def now_block(person: Person | None) -> str:
    """Today's date and the only data that can back a current role, for the prompts."""
    role = (f"LinkedIn headline on {person.headline_at[:10]}: {person.headline}" if person and person.headline
            else "None saved. Nothing here shows their current role.")
    return f"<today>{today().isoformat()}</today>\n<current_role_data>\n{role}\n</current_role_data>\n\n"


# --- which texts make claims about the person ------------------------------------------------

@dataclass
class Claim:
    """One claim inside a result, by reference, so changes land in the result itself."""

    obj: object
    text_key: str
    ids_key: str = "source_ids"
    kind: str = "claim"  # claim, rule, advice (mixes in the writer's facts) or prediction
    recurring: bool = False  # sits under "Stories and themes they come back to"
    lately: bool = False  # sits under "What they've posted about lately", so only new posts count
    own_ids: list[str] | None = None  # for two texts that share one list of IDs

    @property
    def text(self) -> str:
        return getattr(self.obj, self.text_key)

    @property
    def ids(self) -> list[str]:
        return getattr(self.obj, self.ids_key) if self.own_ids is None else self.own_ids

    def set(self, text: str, ids: list[str]) -> None:
        setattr(self.obj, self.text_key, text)
        if self.own_ids is None:
            setattr(self.obj, self.ids_key, ids)
        else:
            self.own_ids = ids


def claims_in(result) -> list[Claim]:
    if isinstance(result, Profile):
        found = [Claim(p, "text", recurring=name == "recurring_stories")
                 for name in Profile.model_fields for p in getattr(result, name)]
    elif isinstance(result, WorldModel):
        found = [Claim(p, "text", kind="rule") for p in result.their_rules]
        found += [Claim(p, "text") for name in ("daily_reality", "psychology", "inbox_behavior") for p in getattr(result, name)]
    elif isinstance(result, MatchResult):
        found = [Claim(result.one_thing, "text", kind="advice")] if result.one_thing else []
        found += [Claim(result.lead_angle, "angle", kind="advice")] + [Claim(o, "their_side") for o in result.overlaps]
        found += [Claim(result.reference, "text")] if result.reference else []
        found += [Claim(p, "text", lately=True) for p in result.recent]
    elif isinstance(result, Critique):
        found = [Claim(result, k, "first_look_source_ids", "prediction", own_ids=list(result.first_look_source_ids))
                 for k in ("subject_reaction", "opening_reaction")]
        found.append(Claim(result, "verdict_reason", "verdict_source_ids", "prediction"))
        if result.close_read:
            found += [Claim(getattr(result.close_read, k), "text", kind="prediction") for k in type(result.close_read).model_fields]
        if result.brief_check:
            found.append(Claim(result.brief_check, "text", kind="prediction"))
        found += [Claim(f, "issue", kind="prediction") for f in result.flags]
        found += [Claim(c, "why", kind="prediction") for c in result.changes]
    else:
        raise TypeError(type(result).__name__)
    return [c for c in found if c.ids]  # guesses from their role and notes on wording cite nothing


# --- the rules in code ------------------------------------------------------------------------

# Only where the sentence itself says the person does it often: "They often...", "In 2023, their comments were usually...".
# In "They said they had always wanted one", the word is part of what they said, not a claim about a habit.
_OFTEN = re.compile(
    r"(?:^|[.!?;:]\s+)(?:(?:In|Through|Throughout|Between|From|Since|During) [^,.]{1,40}, )?(?:they|their [\w' -]{1,40}?)\s+"
    r"(?:(?:have|had|are|were|also)\s+)*"
    r"(?:(?:often|always|regularly|frequently|constantly|consistently|repeatedly|usually|typically|routinely|habitually|"
    r"generally)\b|tend(?:s|ed)? to\b|(?:keep|keeps|kept) \w+ing\b|(?:come|comes|came|return|returns|returned) back to\b|"
    r"returns? to\b)|\bagain and again\b", re.I)
_QUOTED = re.compile(r"[\"\u201c][^\"\u201d]*[\"\u201d]")
_YEAR = re.compile(r"\b(?:19|20)\d\d\b")


def too_often(text: str, ids: list[str], recurring: bool = False) -> bool:
    """True if the claim says something happens often but cites too few posts to show it."""
    return len(set(ids)) < config.SEVERAL_POSTS and (recurring or bool(_OFTEN.search(_QUOTED.sub("", text))))


def with_year(text: str, ids: list[str], sources: dict[str, Source]) -> str:
    """The claim, with the year added if its newest post is old and it doesn't already say when."""
    d = post_dates(ids, sources)
    if not d or d[-1] >= today() - timedelta(days=config.RECENT_DAYS) or {str(x.year) for x in d} & set(_YEAR.findall(text)):
        return text
    years = f"in {d[-1].year}" if d[0].year == d[-1].year else f"from {d[0].year} to {d[-1].year}"
    stem, end = (text[:-1], text[-1]) if text[-1:] in ".!?" else (text, "")
    return f"{stem} (posted {years}){end}"


def apply_rules(claims: list[Claim], verified: set[str], sources: dict[str, Source], check: ReportCheck) -> None:
    for c in claims:
        if not c.ids:
            continue
        if c.lately:
            new = [i for i in c.ids if (d := post_dates([i], sources)) and d[0] >= today() - timedelta(days=config.LATELY_DAYS)]
            if not new:
                check.dropped.append(f"\"{c.text}\" (listed as recent, but its posts are over {config.LATELY_DAYS} days old)")
            c.set(c.text, new)
            if not new:
                continue
        good = [i for i in c.ids if i in verified]  # the rest are dropped by checker.py, so they can't count
        if c.kind != "rule" and too_often(c.text, good, c.recurring):  # in a rule, "always" is an instruction
            if c.kind != "claim":  # the lead and the critique are partly about the writer: kept and flagged
                check.warnings.append(f"The {'lead' if c.kind == 'advice' else 'critique'} says something happens often but cites only {len(set(good))} post(s).")
            else:
                check.dropped.append(f"\"{c.text}\" (says it happens often, but cites only {len(set(good))} post(s))")
                c.set(c.text, [])
                continue
        if c.kind == "advice":
            d = post_dates(good, sources)
            if d and with_year(c.text, good, sources) != c.text:
                c.set(f"{c.text} (The posts behind this are from {d[-1].year} or earlier.)", c.ids)
        elif c.kind != "prediction":
            c.set(with_year(c.text, good, sources), c.ids)


# --- the final check --------------------------------------------------------------------------

def build_prompt(claims: list[Claim], sources: dict[str, Source], now: str, notes: list[str] | None = None) -> str:
    lines = [json.dumps({"id": f"c{i}", "kind": c.kind, "claim": c.text, "source_ids": c.ids}
                        | ({"note": notes[i - 1]} if notes else {}), ensure_ascii=False)
             for i, c in enumerate(claims, 1)]
    cited = sorted({i for c in claims for i in c.ids if i in sources}, key=lambda s: (s[0], int(s[1:])))
    posts = "\n\n".join(format_source(sources[i]) for i in cited)
    return f"{now}<claims>\n" + "\n".join(lines) + f"\n</claims>\n\n<posts>\n{posts}\n</posts>\n\nReturn {len(claims)} checks, c1 to c{len(claims)}.\n"


def _system() -> str:
    return load_prompt("support_system.txt").replace("$several", str(config.SEVERAL_POSTS)).replace(
        "$months", str(round(config.RECENT_DAYS / 30.4)))


REMOVED = {"prediction": "The posts don't support this point, so it was removed.",
           "advice": "No lead passed the final check. Run `resonance match` for a new one."}


_YOU = re.compile(r"\byou(?:r|rs|'ve|'re|\u2019ve|\u2019re)?\b", re.I)
_NUMBER = re.compile(r"\d[\d,.]*\d|\d")
_ABOUT_THEM = re.compile(r"\s*(?:(?:In|On|Since|From|Through|Throughout) [^,]{1,40}, )?(?:they|their|he|his|she|her)\b", re.I)


def lost_its_form(claim: Claim, text: str) -> str:
    """Why a rewrite can't be used as advice, or "". The check may correct what is said about the person, but it
    mustn't turn advice into a description or take out the writer's own facts."""
    if claim.kind == "rule" and _ABOUT_THEM.match(text) and not _ABOUT_THEM.match(claim.text):
        return "Your rewrite described the person. Keep it an instruction to the writer, or drop it."
    if claim.kind == "advice":
        ours = " ".join(s for s in re.split(r"(?<=[.!?])\s+", claim.text) if _YOU.search(s))
        gone = [n for n in _NUMBER.findall(ours) if n not in text]
        if gone or (_YOU.search(claim.text) and not _YOU.search(text)):
            return ("Your rewrite took out the writer's own facts, which the posts can't show. Copy them exactly and "
                    "change only what is said about the person.")
    return ""


def _redo(claims: list[Claim], reply: SupportResult) -> dict[int, str]:
    """The claims to ask about once more (by position), and what to say about each."""
    by_id, notes = {c.id: c for c in reply.checks}, {}
    for i, claim in enumerate(claims):
        found = by_id.get(f"c{i + 1}")
        note = ("You left this claim out." if found is None
                else lost_its_form(claim, found.text) if found.verdict == "soften" else "")
        if note:
            notes[i] = note
    return notes


def _merge(first: SupportResult, second: SupportResult, positions: list[int]) -> SupportResult:
    """The second answers replace the first ones, with their numbers put back."""
    again = {f"c{positions[int(c.id[1:]) - 1] + 1}": c for c in second.checks
             if re.fullmatch(r"c\d+", c.id) and 1 <= int(c.id[1:]) <= len(positions)}
    return SupportResult(checks=[c for c in first.checks if c.id not in again]
                         + [c.model_copy(update={"id": k}) for k, c in again.items()])


def _apply(claims: list[Claim], reply: SupportResult, check: ReportCheck) -> None:
    by_id = {c.id: c for c in reply.checks}
    for i, claim in enumerate(claims, 1):
        found = by_id.get(f"c{i}")
        before = claim.text
        if found is None:
            check.dropped.append(f"\"{before}\" (the final check skipped it twice)")
            claim.set(REMOVED.get(claim.kind, before), [])
            continue
        kept = [s for s in claim.ids if s in found.source_ids]  # it can remove a source, never add one
        text = found.text.strip() if found.verdict == "soften" else before
        if found.verdict == "drop" or not kept or not text:
            check.dropped.append(f"\"{before}\" ({found.reason or 'its posts do not support it'})")
            claim.set(REMOVED.get(claim.kind, before), [])
            continue
        if found.verdict == "soften" and lost_its_form(claim, text):
            check.dropped.append(f"\"{before}\" (the final check couldn't correct it and keep it as advice)")
            claim.set(REMOVED.get(claim.kind, before), [])
            continue
        if text != before:
            check.softened.append({"before": before, "after": text, "why": found.reason})
        claim.set(text, kept)
        if claim.kind == "rule":
            claim.obj.stated = found.stated


def _batches(claims: list[Claim]) -> list[list[Claim]]:
    """Even batches of at most SUPPORT_BATCH claims, in order, so claims from one section stay together."""
    n = -(-len(claims) // config.SUPPORT_BATCH)
    return [claims[len(claims) * i // n:len(claims) * (i + 1) // n] for i in range(n)]


LABELS = {"world_model": "how they read messages", "talking_points": "brief"}  # what the terminal calls each step


def final_check(llm: LLM, result, verified: set[str], sources: dict[str, Source], now: str, check: ReportCheck, step, what: str):
    """The result with every claim checked against its posts, and the step's record (None if nothing to check).
    Batches run side by side. If one fails, its claims stay, the report says they weren't checked, and the rules in
    code still run on them."""
    result = result.model_copy(deep=True)
    claims, s = claims_in(result), None
    if claims:
        batches, system, label = _batches(claims), _system(), LABELS.get(what, what)

        def ask(batch: list[Claim]) -> StepResult:
            def once(part: list[Claim], notes: list[str] | None = None) -> StepResult:
                reply = llm.call(model=config.SUPPORT_MODEL, system=system, user=build_prompt(part, sources, now, notes),
                                 max_tokens=config.SUPPORT_MAX_TOKENS, effort=config.SUPPORT_EFFORT, output_type=SupportResult)
                return StepResult.from_reply(f"check_{what}", reply, config.SUPPORT_MODEL)

            first = once(batch)
            notes = {} if first.error else _redo(batch, first.result)
            if not notes:
                return first
            second = once([batch[i] for i in notes], list(notes.values()))
            return replace(first, result=first.result if second.error else _merge(first.result, second.result, list(notes)),
                           input_tokens=first.input_tokens + second.input_tokens,
                           output_tokens=first.output_tokens + second.output_tokens, cost=first.cost + second.cost)

        def call() -> StepResult:
            with ThreadPoolExecutor(max_workers=config.SUPPORT_WORKERS) as pool:
                parts = list(pool.map(ask, batches))
            return StepResult(name=f"check_{what}", result=parts, error="; ".join(p.error for p in parts if p.error) or None,
                              input_tokens=sum(p.input_tokens for p in parts), output_tokens=sum(p.output_tokens for p in parts),
                              cost=sum(p.cost for p in parts), served_by=parts[0].served_by,
                              fell_back=any(p.fell_back for p in parts))

        s = step(f"Checking each claim against its posts: {label}", call, config.SUPPORT_MODEL)
        for batch, part in zip(batches, s.result or [None] * len(batches)):  # in order, so reports come out the same way
            if part is None or part.error:
                check.warnings.append(f"The final check of {len(batch)} claims in the {label} failed "
                                      f"({part.error if part else s.error}), so they weren't compared with their posts. "
                                      "Check them by hand.")
            else:
                _apply(batch, part.result, check)
        apply_rules(claims, verified, sources, check)
        if isinstance(result, Critique):
            kept = {i for c in claims if c.own_ids is not None for i in c.own_ids}
            result.first_look_source_ids = [i for i in result.first_look_source_ids if i in kept]
    return result, s


# --- estimate ---------------------------------------------------------------------------------

@dataclass
class SupportEstimate:
    calls: int
    typical_input: int
    model: str = config.SUPPORT_MODEL
    outputs: list[int] = field(default_factory=list)

    @property
    def typical_cost(self) -> float:
        return pricing.model_cost(self.model, self.typical_input, sum(self.outputs))


def estimate_checks(source_tokens: int, parts: list[str]) -> SupportEstimate:
    """`source_tokens` is the size of every post that could be cited. Each part cites some share of them."""
    share = {"profile": (0.7, 6_000), "world_model": (0.4, 3_000), "talking_points": (0.15, 1_500), "critique": (0.5, 4_600)}  # critique: from two live runs, 2026-12-29
    size = estimate_tokens(_system()) + 2_500  # plus the claims themselves
    return SupportEstimate(calls=len(parts), typical_input=round(sum(size + share[p][0] * source_tokens for p in parts)),
                           outputs=[share[p][1] for p in parts])
