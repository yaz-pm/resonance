"""Render report.md: the Brief first (YAS-26), then the evidence: Profile, Their world, Sources, Citation check."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from .checker import ReportCheck, post_dates
from .models import Critique, Finding, MatchResult, Profile, Source, WorldModel

SECTION_TITLES = {
    "background": "Background and motivations",
    "values": "What they value",
    "hiring_signals": "What they look for in people",
    "pet_peeves": "Pet peeves",
    "recurring_stories": "Stories and themes they come back to",
    "writing_style": "How they write",
}
PLATFORM_LABELS = {"linkedin": "LinkedIn", "x": "X"}
KIND_LABELS = {"post": "post", "reshare": "comment on a shared post", "repost": "repost (someone else's words)",
               "pasted": "pasted text"}


@dataclass
class ExtractionStats:
    findings_passed: int
    findings_failed: int
    citations_dropped: int


def _cite(ids: list[str]) -> str:
    return f" [{', '.join(ids)}]" if ids else ""


def when(ids: list[str], sources: dict[str, Source]) -> str:
    """When the cited posts are from: "Oct 2026", "Sep to Oct 2026" or "Dec 2021 to Feb 2023"."""
    d = post_dates(ids, sources)
    if not d:
        return ""
    first, last = d[0], d[-1]
    if (first.year, first.month) == (last.year, last.month):
        return f"{last:%b %Y}"
    return f"{first:%b} to {last:%b %Y}" if first.year == last.year else f"{first:%b %Y} to {last:%b %Y}"


def _linked(ids: list[str], sources: dict[str, Source]) -> str:
    """Each ID linked to its post, and when the posts are from."""
    if not ids:
        return ""
    links = ", ".join(f"[{i}]({sources[i].url})" if i in sources and sources[i].url else i for i in ids)
    dates = when(ids, sources)
    return f" ({links}{'; ' + dates if dates else ''})"


def is_dont(rule: str) -> bool:
    """True for a rule about what not to do. The brief lists those separately."""
    return bool(re.match(r"(?:don['\u2019]t|do not|never|avoid|skip|leave out|stay away)\b", rule.strip(), re.I))


def _late(suggestion) -> str:
    return f" **Check first:** {suggestion.deadline_passed}" if suggestion.deadline_passed else ""


def _id_key(sid: str) -> tuple[str, int]:
    return (sid[0], int(sid[1:]) if sid[1:].isdigit() else 0)


def cited_ids(profile: Profile, match: MatchResult | None, world: WorldModel | None = None) -> list[str]:
    ids = {i for name in Profile.model_fields for p in getattr(profile, name) for i in p.source_ids}
    if match:
        ids |= {i for o in match.overlaps for i in o.source_ids} | set(match.lead_angle.source_ids)
        ids |= {i for p in (match.one_thing, match.reference, *match.recent) if p for i in p.source_ids}
    if world:
        ids |= {i for name in WORLD_TITLES for p in getattr(world, name) for i in p.source_ids}
    return sorted(ids, key=_id_key)


def first_quotes(findings: list[Finding]) -> dict[str, str]:
    """The first checked quote for each source ID, used as its line in Sources."""
    quotes: dict[str, str] = {}
    for f in findings:
        for c in f.citations:
            quotes.setdefault(c.source_id, c.quote)
    return quotes


def opening_words(text: str, words: int = 30) -> str:
    """The start of a source's own text, for Sources when no checked quote is at hand."""
    parts = text.strip().strip('"“”').split()  # the line wraps it in quotes already
    return " ".join(parts[:words]) + (" …" if len(parts) > words else "")


def render(*, title: str, goal: str | None, created: str, models: dict[str, str], profile: Profile,
           match: MatchResult | None, match_skipped: str | None, sources: dict[str, Source],
           quotes: dict[str, str] | None, extraction: ExtractionStats | None, check: ReportCheck,
           profile_from: str | None = None, world: WorldModel | None = None,
           world_error: str | None = None, also_cited: set[str] = frozenset()) -> str:
    """`quotes` maps source IDs to a checked quote; without it (a match from an old run), Sources shows each post's
    opening words. `profile_from` names the run whose profile was reused."""
    out: list[str] = [f"# Resonance report: {title}", ""]
    if goal:
        out.append(f"**Goal:** {goal}  ")
    out.append(f"**Made:** {created} with {', '.join(f'{v} ({k})' for k, v in models.items())}"
               + ("  " if profile_from else ""))
    if profile_from:
        out.append(f"**Profile:** reused from run {profile_from}")
    out += ["", "## Brief", ""]
    if match is None:
        out += [f"_Skipped: {match_skipped}_", ""]
    else:
        def line(p) -> str:
            return f"{p.text}{_linked(p.source_ids, sources)}{_late(p)}"
        if match.one_thing:
            out += [f"**If you say only one thing, say this:** {line(match.one_thing)}", ""]
        lead = match.lead_angle
        out += ["### Lead with", "", f"{lead.angle}{_linked(lead.source_ids, sources)}{_late(lead)}", "", "### The bridge", ""]
        for i, o in enumerate(match.overlaps, 1):
            out += [f"{i}. **They care about:** {o.their_side}{_linked(o.source_ids, sources)}  ",
                    f"   **You bring:** {o.your_side}{_late(o)}"]
        out.append("")
    if world is not None:
        out += _rules_block(world, sources)
    elif world_error:
        out += ["### Their rules", "", f"_Not available: {world_error}_", ""]
    if match is not None:
        if match.reference:
            out += ["### One thing to reference", "", line(match.reference), ""]
        if match.recent:
            out += ["### What they've posted about lately", ""] + [f"- {line(p)}" for p in match.recent] + [""]
        out += ["## Biggest gap (for you, not for the message)", "", match.gap.gap, "",
                f"**How to handle it:** {match.gap.how_to_handle}", ""]

    out += ["## Profile", "", "_The evidence behind the brief. Each number links to its post._", ""]
    for name, heading in SECTION_TITLES.items():
        out += [f"### {heading}", ""]
        points = getattr(profile, name)
        out += [f"- {p.text}{_linked(p.source_ids, sources)}" for p in points] or ["_Nothing with enough evidence._"]
        out.append("")

    parts = [(k, t) for k, t in WORLD_TITLES.items() if k != "their_rules"]
    if world is not None and any(getattr(world, k) for k, _ in parts):
        out += ["## Their world", ""]
        for key, heading in parts:
            out += [f"### {heading}", ""]
            out += [f"- {p.text}" + (" _(unknown: inferred from role)_" if p.inferred else _linked(p.source_ids, sources))
                    for p in getattr(world, key)] or ["_Nothing with enough evidence._"]
            out.append("")

    out += ["## Sources", ""]
    if quotes is None:
        out += ["_Each line shows the opening words of the post. The checked quotes are in the report of run "
                f"{profile_from}._", ""]
    out += [_source_line(sid, sources[sid], quotes) for sid in sorted({*cited_ids(profile, match, world), *also_cited}, key=_id_key)]
    out.append("")

    out += ["## Citation check", ""]
    out.append(f"- **Final report:** {check.citations_kept} citations, every one backed by a quote checked "
               f"against its source. **0 failures.**")
    if check.dropped:
        out.append(f"- Dropped before writing ({len(check.dropped)}): " + "; ".join(check.dropped))
    if check.removed:
        out.append(f"- Removed because no citation held up ({len(check.removed)}): " + "; ".join(check.removed))
    if check.softened:
        out.append(f"- Reworded to say only what the posts say ({len(check.softened)}): "
                   + "; ".join(f"\"{c['before']}\" became \"{c['after']}\" ({c['why']})" for c in check.softened))
    if check.inline_ids_removed:
        out.append(f"- {check.inline_ids_removed} IDs written inside text were removed (citations go in brackets "
                   "at the end of a point).")
    if extraction is not None:
        out.append(f"- **Extraction:** {extraction.findings_passed} findings passed, "
                   f"{extraction.findings_failed} failed, {extraction.citations_dropped} citations dropped.")
    if profile_from:
        out.append(f"- **Profile:** reused from run {profile_from}, where its citations were checked. The talking "
                   "points may cite only the posts that profile cites.")
    for w in check.warnings:
        out.append(f"- Warning: {w}")
    out.append("")
    return "\n".join(out)


def _source_line(sid: str, s: Source, quotes: dict[str, str] | None) -> str:
    bits = [f"**{sid}**"]
    if s.published_at:
        bits.append(s.published_at[:10])
    bits.append(f"{PLATFORM_LABELS.get(s.platform, s.platform)} {KIND_LABELS.get(s.kind, s.kind)}"
                if s.platform != "pasted"
                else f"pasted: {s.title or 'text'}")
    line = " · ".join(bits)
    if s.url:
        line += f" · [link]({s.url})"
    quote = " ".join(quotes.get(sid, "").split()) if quotes is not None else opening_words(s.text)
    return f"- {line}  \n  \"{quote}\""


def _critique_ids(critic) -> list[str]:
    ids: set[str] = set()
    if critic.world is not None:
        ids |= {i for name in WORLD_TITLES for p in getattr(critic.world, name) for i in p.source_ids}
    c = critic.critique
    if c is not None:
        ids |= set(c.first_look_source_ids) | set(c.verdict_source_ids)
        ids |= {i for f in c.flags for i in f.source_ids} | {i for ch in c.changes for i in ch.source_ids}
        if c.close_read is not None:
            ids |= {i for name in type(c.close_read).model_fields for i in getattr(c.close_read, name).source_ids}
    return sorted(ids, key=_id_key)


def render_own_critique(*, title: str, created: str, draft_file: str, draft, critic, sources: dict[str, Source],
                        quotes: dict[str, str] | None, check: ReportCheck, profile_from: str) -> str:
    """critique.md for `resonance critique` (YAS-14): the owner's text, its one full read, and its sources."""
    from .critic import word_limit
    model = critic.record()["model"]
    words, limit = len(draft.body.split()), word_limit(critic.world)
    out = [f"# Critique of your draft: {title}", "",
           f"**Made:** {created} with {model}  ", f"**Draft:** `{draft_file}` ({words} words; their limit is {limit})  ",
           f"**Profile and world model:** from run {profile_from}", "",
           f"_How {title} would likely read your message, predicted by {model} from their saved profile. "
           "It's a simulation, not what they think. No rewrites are made._", "",
           "## Your draft", "", f"**Subject:** {draft.subject or '_(none)_'}", "", draft.body.strip(), ""]
    if critic.world is not None:
        out += _rules_block(critic.world, sources, "## Their rules")
    out += ["## Full read", ""]
    out += _read_block(critic.critique) if critic.critique is not None else [f"_No read: {critic.error}_", ""]
    out += ["## Sources", ""]
    if quotes is None:
        out += ["_Each line shows the opening words of the post._", ""]
    out += [_source_line(sid, sources[sid], quotes) for sid in _critique_ids(critic) if sid in sources]
    out += ["", "## Citation check", "",
            f"- **Critique:** {check.citations_kept} citations, all to posts the saved profile cites. **0 failures.**"]
    if check.dropped:
        out.append(f"- Dropped ({len(check.dropped)}): " + "; ".join(check.dropped))
    if check.removed:
        out.append(f"- Removed ({len(check.removed)}): " + "; ".join(check.removed))
    for w in check.warnings:
        out.append(f"- Warning: {w}")
    out.append("")
    return "\n".join(out)


WORLD_TITLES = {"their_rules": "Their rules", "daily_reality": "Daily reality", "psychology": "How they decide",
                "inbox_behavior": "Their inbox"}
VIBES = {"spam": "spam", "bot": "bot", "human": "human", "gets_me": "gets me"}
ACTIONS = {"reply": "reply", "forward": "forward it", "skim_and_forget": "skim and forget",
           "archive": "archive", "delete": "delete"}


def _cite_or_mark(ids: list[str], uncited: bool) -> str:
    return " _(no citation)_" if uncited else _cite(ids)


def _rules_block(world: WorldModel, sources: dict[str, Source], heading: str = "### Their rules") -> list[str]:
    """What the person has said about how to write to them, and the word limit it sets."""
    from . import config
    from .critic import word_limit
    limit = word_limit(world)
    set_by = "set by their rules" if limit < config.MESSAGE_MAX_WORDS else "the default ceiling"
    out = [heading, ""]
    for label, dont in (("Do", False), ("Don't", True)):
        rules = [p for p in world.their_rules if is_dont(p.text) == dont]
        if rules:
            out += [f"**{label}**", ""] + [f"- {p.text}{_linked(p.source_ids, sources)}{'' if p.stated else ' _(inferred from their posts)_'}"
                                           for p in rules] + [""]
    return (out + ([] if world.their_rules else ["_None found._", ""])
            + [f"- **Word limit:** {limit} words for the body ({set_by}).", ""])


def _read_block(c: Critique) -> list[str]:
    """Verdict, both passes, flags and ranked changes for one full read."""
    out = [f"**Verdict: {c.verdict}** (likely: {ACTIONS[c.likely_action]}). {c.verdict_reason}{_cite(c.verdict_source_ids)}", "",
           f"**First two seconds** ({VIBES[c.vibe]}): {c.subject_reaction} {c.opening_reaction}"
           f"{_cite(c.first_look_source_ids)}"]
    if c.brief_check:
        from .page import FOLLOWED
        b = c.brief_check
        out[1:1] = ["", f"**Compared with the brief:** {FOLLOWED[b.followed]}{', and the critic disagrees with it' if b.disagrees else ''}. {b.text}{_cite(b.source_ids)}"]
    if c.red_flags:
        out.append(f"Red flags: {'; '.join(c.red_flags)}.")
    out.append("")
    if c.close_read is not None and c.survived_gut:
        from .support import REMOVED
        out += ["**The closer read**", ""]
        for key, label in (("motivation_fit", "What they want vs what the writer offers"), ("bridge", "The bridge"),
                           ("credibility", "Credibility"), ("ask_worth_it", "Is the ask worth it")):
            item = getattr(c.close_read, key)
            if item.text == REMOVED["prediction"]:
                continue  # the final check took it out; the citation check lists it
            out.append(f"- **{label}:** {item.text}{_cite_or_mark(item.source_ids, item.uncited)}")
        out.append("")
    else:
        out += ["_It didn't survive the first two seconds, so there's no closer read._", ""]
    out += ["**Flags**", ""]
    if c.flags:
        out += ["| Flag | Where | Severity | Issue |", "|---|---|---|---|"]
        order = {"High": 0, "Medium": 1, "Low": 2}
        for f in sorted(c.flags, key=lambda f: order[f.severity]):
            label = " _(about the wording)_" if f.about_wording else _cite(f.source_ids)
            out.append(f"| {f.kind} | {_cell(f.location)} | {f.severity} | {_cell(f.issue)}{label} |")
    else:
        out.append("_None._")
    out += ["", "**Ranked changes**", ""]
    if c.changes:
        for i, ch in enumerate(c.changes, 1):
            text = " ".join(ch.rewrite.split())
            fix = (f"**Question for you:** {text} _(your about-me doesn't say)_" if ch.needs_confirmation
                   else f"**Try:** \"{text}\"")
            out += [f"{i}. **Now:** \"{' '.join(ch.current.split())}\"  ",
                    f"   **Why it fails for them:** {ch.why}"
                    f"{' _(about the wording)_' if ch.about_wording and not ch.source_ids else _cite(ch.source_ids)}  ",
                    f"   {fix}{_late(ch)}"]
    else:
        out.append("_None._")
    out.append("")
    return out


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")
