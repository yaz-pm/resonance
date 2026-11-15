"""Render report.md: Profile, Match, Drafts, Sources, Citation check."""

from __future__ import annotations

from dataclasses import dataclass

from .checker import ReportCheck
from .models import Finding, MatchResult, Profile, Source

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
           profile_from: str | None = None) -> str:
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

    out += ["## Sources", ""]
    if quotes is None:
        out += ["_Each line shows the opening words of the post. The checked quotes are in the report of run "
                f"{profile_from}._", ""]
    for sid in cited_ids(profile, match):
        s = sources[sid]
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
        out.append(f"- {line}  \n  \"{quote}\"")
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
    for w in check.warnings:
        out.append(f"- Warning: {w}")
    out.append("")
    return "\n".join(out)
