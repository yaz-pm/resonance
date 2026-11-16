"""Render report.md: Profile, Match, Drafts, Sources, Citation check."""

from __future__ import annotations

from dataclasses import dataclass

from .checker import ReportCheck
from .models import Critique, Finding, GutPass, MatchResult, Profile, Source, WorldModel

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


def _id_key(sid: str) -> tuple[str, int]:
    return (sid[0], int(sid[1:]) if sid[1:].isdigit() else 0)


def cited_ids(profile: Profile, match: MatchResult | None) -> list[str]:
    ids = {i for name in Profile.model_fields for p in getattr(profile, name) for i in p.source_ids}
    if match:
        ids |= {i for o in match.overlaps for i in o.source_ids} | set(match.lead_angle.source_ids)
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
           profile_from: str | None = None, critic=None, critic_note: str | None = None) -> str:
    """`quotes` maps source IDs to a checked quote; without it (a redraft), Sources shows each post's
    opening words. `profile_from` names the run whose profile was reused."""
    out: list[str] = [f"# Resonance report: {title}", ""]
    if goal:
        out.append(f"**Goal:** {goal}  ")
    out.append(f"**Made:** {created} with {', '.join(f'{v} ({k})' for k, v in models.items())}"
               + ("  " if profile_from else ""))
    if profile_from:
        out.append(f"**Profile:** reused from run {profile_from}")
    out += ["", "## Profile", ""]
    for name, heading in SECTION_TITLES.items():
        out += [f"### {heading}", ""]
        points = getattr(profile, name)
        out += [f"- {p.text}{_cite(p.source_ids)}" for p in points] or ["_Nothing with enough evidence._"]
        out.append("")

    out += ["## Match", ""]
    if match is None:
        out += [f"_Skipped: {match_skipped}_", ""]
    else:
        out += ["### Strongest overlaps", ""]
        for i, o in enumerate(match.overlaps, 1):
            out += [f"{i}. **They care about:** {o.their_side}{_cite(o.source_ids)}  ",
                    f"   **You bring:** {o.your_side}"]
        out += ["", "### Biggest gap", "", match.gap.gap, "", f"**How to handle it:** {match.gap.how_to_handle}",
                "", "### Lead angle", "", f"{match.lead_angle.angle}{_cite(match.lead_angle.source_ids)}", ""]

    out += ["## Drafts", ""]
    if match is None:
        out += [f"_Skipped: {match_skipped}_", ""]
    else:
        for i, d in enumerate(match.drafts, 1):
            out += [f"### Draft {i}: {d.strategy} ({len(d.body.split())} words)", "",
                    f"**Subject:** {d.subject}", "", d.body.strip(), ""]

    if critic is not None or critic_note:
        out += critique_section(critic, match, title, critic_note)

    out += ["## Sources", ""]
    if quotes is None:
        out += ["_Each line shows the opening words of the post. The checked quotes are in the report of run "
                f"{profile_from}._", ""]
    out += [_source_line(sid, sources[sid], quotes) for sid in cited_ids(profile, match)]
    out.append("")

    out += ["## Citation check", ""]
    out.append(f"- **Final report:** {check.citations_kept} citations, every one backed by a quote checked "
               f"against its source. **0 failures.**")
    if check.dropped:
        out.append(f"- Dropped before writing ({len(check.dropped)}): " + "; ".join(check.dropped))
    if check.removed:
        out.append(f"- Removed because no citation held up ({len(check.removed)}): " + "; ".join(check.removed))
    if check.inline_ids_removed:
        out.append(f"- {check.inline_ids_removed} IDs written inside text were removed (citations go in brackets "
                   "at the end of a point).")
    if extraction is not None:
        out.append(f"- **Extraction:** {extraction.findings_passed} findings passed, "
                   f"{extraction.findings_failed} failed, {extraction.citations_dropped} citations dropped.")
    if profile_from:
        out.append(f"- **Profile:** reused from run {profile_from}, where its citations were checked. The match "
                   "may cite only the posts that profile cites.")
    if critic is not None and critic.steps:
        out.append(f"- **Critique:** played by {critic.record()['model']} from the profile; it may cite only "
                   "posts the profile cites, and every suggested change quotes text that is really in the draft.")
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
           f"_How {title} would likely read your message, played by {model} from their saved profile. "
           "A simulation to sharpen the message, not a prediction. No rewrites are made._", "",
           "## Your draft", "", f"**Subject:** {draft.subject or '_(none)_'}", "", draft.body.strip(), ""]
    if critic.world is not None:
        out += ["## Their rules", ""]
        out += [f"- {r.text}{_cite(r.source_ids)}" for r in critic.world.their_rules] or ["_None found._"]
        out += [f"- **Word limit:** {limit} words for the body.", ""]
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


WORLD_TITLES = {"their_rules": "Their rules (every draft and rewrite must follow these)",
                "daily_reality": "Daily reality", "psychology": "How they decide",
                "inbox_behavior": "Their inbox"}
VIBES = {"spam": "spam", "bot": "bot", "human": "human", "gets_me": "gets me"}
ACTIONS = {"reply": "reply", "forward": "forward it", "skim_and_forget": "skim and forget",
           "archive": "archive", "delete": "delete"}


def _cite_or_mark(ids: list[str], uncited: bool) -> str:
    return " _(no citation)_" if uncited else _cite(ids)


def critique_section(critic, match: MatchResult | None, name: str, note: str | None) -> list[str]:
    out = ["## Critique", ""]
    if critic is None:
        return out + [f"_Skipped: {note}_", ""]
    model = critic.record()["model"]
    out += [f"_How {name} would likely read these drafts, played by {model} from the profile above. "
            "A simulation to sharpen the drafts, not a prediction._", ""]
    if critic.world is not None:
        out += ["### Their world" + (" (reused)" if critic.world_reused else ""), ""]
        for key, heading in WORLD_TITLES.items():
            out += [f"**{heading}**", ""]
            points = getattr(critic.world, key)
            out += [f"- {p.text}" + (" _(unknown: inferred from role)_" if p.inferred else _cite(p.source_ids))
                    for p in points] or ["_Nothing with enough evidence._"]
            if key == "their_rules":
                from . import config
                from .critic import word_limit
                set_by = ("set by their rules" if word_limit(critic.world) < config.DRAFT_MAX_WORDS
                          else "the default ceiling")
                out.append(f"- **Word limit:** {word_limit(critic.world)} words for the body ({set_by}).")
            out.append("")
    gut: GutPass | None = critic.gut
    if gut is not None and match is not None:
        out += ["### First two seconds", "", "| Draft | Subject | Opening | Vibe | Keeps reading? |",
                "|---|---|---|---|---|"]
        reads = {r.strategy.strip().lower(): r for r in gut.reads}
        for i, d in enumerate(match.drafts):
            r = reads.get(d.strategy.strip().lower())
            if r is None:
                out.append(f"| {i + 1}. {d.strategy} | _no reaction_ | | | |")
                continue
            mark = " ← picked" if i == critic.picked else ""
            out.append(f"| {i + 1}. {d.strategy} | {_cell(r.subject_reaction)} | "
                       f"{_cell(r.opening_reaction)}{_cite_or_mark(r.source_ids, r.uncited)} | {VIBES[r.vibe]} | "
                       f"{r.survives}{mark} |")
        out.append("")
        if all(r.survives == "no" for r in gut.reads):
            out += ["**None of the drafts survived the first two seconds.** The least bad one is read below anyway.",
                    ""]
        if critic.picked is not None:
            out += [f"**Picked Draft {critic.picked + 1}:** {gut.pick_reason}", ""]
    c: Critique | None = critic.critique
    if c is not None and match is not None and critic.picked is not None:
        d = match.drafts[critic.picked]
        out += [f"### Full read: Draft {critic.picked + 1} ({d.strategy})", ""] + _read_block(c)
        out += _rewrites_block(critic)
    if critic.error:
        out += [f"**The critic stopped early:** {critic.error}", ""]
    return out


def _read_block(c: Critique) -> list[str]:
    """Verdict, both passes, flags and ranked changes for one full read."""
    out = [f"**Verdict: {c.verdict}** (likely: {ACTIONS[c.likely_action]}). {c.verdict_reason}", "",
           f"**First two seconds** ({VIBES[c.vibe]}): {c.subject_reaction} {c.opening_reaction}"]
    if c.red_flags:
        out.append(f"Red flags: {'; '.join(c.red_flags)}.")
    out.append("")
    if c.close_read is not None and c.survived_gut:
        out += ["**The closer read**", ""]
        for key, label in (("motivation_fit", "What they want vs what I offer"), ("bridge", "The bridge"),
                           ("credibility", "Credibility"), ("ask_worth_it", "Is the ask worth it")):
            item = getattr(c.close_read, key)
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
            confirm = " **Confirm first:** this says something your about-me doesn't." if ch.needs_confirmation else ""
            out += [f"{i}. **Now:** \"{' '.join(ch.current.split())}\"  ",
                    f"   **Why it fails for them:** {ch.why}"
                    f"{' _(about the wording)_' if ch.about_wording and not ch.source_ids else _cite(ch.source_ids)}  ",
                    f"   **Try:** \"{' '.join(ch.rewrite.split())}\"{confirm}"]
    else:
        out.append("_None._")
    out.append("")
    return out


def _version_name(i: int) -> str:
    return "Original" if i == 0 else f"Rewrite {i}"


def _rewrites_block(critic) -> list[str]:
    """Every version of the picked draft side by side, then each rewrite in full with its read."""
    versions = critic.versions
    if len(versions) < 2:
        return [f"_No rewrite: {critic.stop_reason}._", ""] if critic.stop_reason and not critic.error else []
    best = critic.best
    out = ["### Rewrites", "",
           f"_The writer applied the critic's top {_top_changes()} changes each round, and the critic read the "
           f"result again. Stopped: {critic.stop_reason}._", "",
           "| Version | Verdict | High flags | All flags | Words | Words changed |", "|---|---|---|---|---|---|"]
    for i, v in enumerate(versions):
        c = v.critique
        mark = " ← best" if i == best else ""
        changed = f"{v.change_share:.0%}" if v.change_share is not None else "—"
        if c is None:
            out.append(f"| {_version_name(i)}{mark} | _not read_ | | | {len(v.draft.body.split())} | {changed} |")
        else:
            highs = sum(f.severity == "High" for f in c.flags)
            out.append(f"| {_version_name(i)}{mark} | {c.verdict} | {highs} | {len(c.flags)} | "
                       f"{len(v.draft.body.split())} | {changed} |")
    out.append("")
    if best is not None:
        tie = " Ties go to the earlier version, to avoid over-polishing." if best == 0 else ""
        out += [f"**Best version: {_version_name(best)}.** Every version is kept here, so you can send any of them.{tie}",
                ""]
    for i, v in enumerate(versions[1:], 1):
        cut = f", cut from {v.cut_from} to fit their limit" if v.cut_from else ""
        out += [f"#### {_version_name(i)} ({len(v.draft.body.split())} words{cut})", "",
                f"**Subject:** {v.draft.subject}", "", v.draft.body.strip(), ""]
        if v.confirm:
            out += ["**Check before sending.** These lines come from changes marked \"confirm first\": your "
                    "about-me doesn't say them, so make sure they're true.", ""]
            body = " ".join(v.draft.body.split())
            for text in v.confirm:
                t = " ".join(text.split())
                where = "" if t in body else " _(the writer may have reworded it)_"
                out.append(f"- \"{t}\"{where}")
            out.append("")
        out += ["_Changes applied:_ " + "; ".join(f"\"{' '.join(ch.current.split())}\"" for ch in v.applied), ""]
        if v.critique is not None:
            out += _read_block(v.critique)
        else:
            out += ["_Not read again: it changed too little from the previous version._", ""]
    return out


def _top_changes() -> int:
    from . import config
    return config.REWRITE_TOP_CHANGES


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")
