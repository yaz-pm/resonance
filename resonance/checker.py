"""Citation checker: a finding passes only if its citations hold up against the saved sources.

A finding has one or more citations, each a source ID plus a quote from that source.
A citation holds up when:
  - the ID exists in the person's sources;
  - the ID was in the chunk the model read (an ID from outside it is a guess);
  - the quote is not empty and appears in that source's own text.
Citations that don't hold up are dropped: they're kept on file with the reason, but never
passed on. The finding keeps the citations that held up, and fails only if none did.
(Owner's choice, 2026-11-15: a copying slip in one quote shouldn't lose an important finding.)

Matching ignores differences that aren't about wording: Unicode forms, curly versus straight
quotes, dash styles and runs of whitespace. It is case-sensitive, and an ellipsis in a quote
is not treated as a wildcard, so a quote stitched from separate parts fails.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .models import (CheckedCitation, Citation, Draft, ExtractedFinding, Finding, Gap, LeadAngle, MatchResult,
                     Overlap, Profile, ProfilePoint, Source)

_TRANSLATE = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-",
    " ": " ", "​": "",
})
_SPACE = re.compile(r"\s+")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_TRANSLATE)
    return _SPACE.sub(" ", text).strip()


def _clean_quote(quote: str) -> str:
    q = normalize(quote)
    # The model sometimes wraps the quote in quote marks; those aren't part of the source.
    while len(q) >= 2 and q[0] == q[-1] and q[0] in "\"'":
        q = q[1:-1].strip()
    return q


def check_citation(c: Citation, sources: dict[str, Source], chunk_ids: set[str]) -> CheckedCitation:
    quote = _clean_quote(c.quote)
    if c.source_id not in sources:
        problem = f"{c.source_id}: no such source"
    elif c.source_id not in chunk_ids:
        problem = f"{c.source_id}: not in the chunk the model read"
    elif not quote:
        problem = f"{c.source_id}: empty quote"
    elif quote not in normalize(sources[c.source_id].text):
        problem = f"{c.source_id}: quote not found in this source"
    else:
        problem = None
    return CheckedCitation(source_id=c.source_id, quote=c.quote, ok=problem is None, problem=problem)


def check_finding(f: ExtractedFinding, chunk: int, sources: dict[str, Source],
                  chunk_ids: set[str]) -> Finding:
    checked = [check_citation(c, sources, chunk_ids) for c in f.citations]
    kept = [c for c in checked if c.ok]
    dropped = [c for c in checked if not c.ok]
    problems = [c.problem for c in dropped]
    if not checked:
        problems.append("no source cited")
    return Finding(category=f.category, claim=f.claim, source_ids=[c.source_id for c in kept],
                   citations=kept, dropped_citations=dropped, chunk=chunk,
                   status="passed" if kept else "failed", problems=problems)


def check_findings(findings: list[ExtractedFinding], chunk: int, sources: dict[str, Source],
                   chunk_ids: set[str]) -> list[Finding]:
    return [check_finding(f, chunk, sources, chunk_ids) for f in findings]


def passed(findings: list[Finding]) -> list[Finding]:
    """The findings later steps may use."""
    return [f for f in findings if f.status == "passed"]


# --- final pass over the report (YAS-8) ------------------------------------------------------
#
# The same rule as extraction, applied to what Opus wrote: a citation stays only if it names a
# source that a checked finding quoted. Others are dropped and listed. A profile point or overlap
# left with no citation is removed, so every claim in the report carries a checked citation.

INLINE_IDS = re.compile(r"\s*\[(?:[PS]\d+)(?:\s*,\s*[PS]\d+)*\]")


@dataclass
class ReportCheck:
    citations_kept: int = 0
    dropped: list[str] = field(default_factory=list)  # "where: ID (reason)"
    removed: list[str] = field(default_factory=list)  # claims removed because no citation held up
    inline_ids_removed: int = 0  # bracketed IDs found inside text, where they don't belong
    warnings: list[str] = field(default_factory=list)  # draft limits and strategy names


def _keep_ids(ids: list[str], where: str, verified: set[str], sources: dict[str, Source],
              check: ReportCheck) -> list[str]:
    kept: list[str] = []
    for sid in ids:
        if sid in kept:
            continue
        if sid in verified:
            kept.append(sid)
        else:
            reason = "not backed by a checked finding" if sid in sources else "no such source"
            check.dropped.append(f"{where}: {sid} ({reason})")
    check.citations_kept += len(kept)
    return kept


def _strip_inline(text: str, check: ReportCheck) -> str:
    found = INLINE_IDS.findall(text)
    check.inline_ids_removed += len(found)
    return INLINE_IDS.sub("", text) if found else text


def check_profile(profile: Profile, verified: set[str], sources: dict[str, Source],
                  check: ReportCheck) -> Profile:
    sections = {}
    for name in Profile.model_fields:
        points = []
        for i, p in enumerate(getattr(profile, name), 1):
            text = _strip_inline(p.text, check)
            ids = _keep_ids(p.source_ids, f"profile {name} #{i}", verified, sources, check)
            if ids:
                points.append(ProfilePoint(text=text, source_ids=ids))
            else:
                check.removed.append(f"profile {name}: {text}")
        sections[name] = points
    return Profile(**sections)


def check_match(match: MatchResult, verified: set[str], sources: dict[str, Source], check: ReportCheck,
                max_words: int, strategies: list[str]) -> MatchResult:
    overlaps = []
    for i, o in enumerate(match.overlaps, 1):
        ids = _keep_ids(o.source_ids, f"overlap #{i}", verified, sources, check)
        o = Overlap(their_side=_strip_inline(o.their_side, check),
                    your_side=_strip_inline(o.your_side, check), source_ids=ids)
        if ids:
            overlaps.append(o)
        else:
            check.removed.append(f"overlap: {o.their_side}")
    lead_ids = _keep_ids(match.lead_angle.source_ids, "lead angle", verified, sources, check)
    if not lead_ids:
        check.warnings.append("The lead angle has no checked citation; treat it as a suggestion.")
    lead = LeadAngle(angle=_strip_inline(match.lead_angle.angle, check), source_ids=lead_ids)
    gap = Gap(gap=_strip_inline(match.gap.gap, check), how_to_handle=_strip_inline(match.gap.how_to_handle, check))
    drafts = []
    for d in match.drafts:
        body = _strip_inline(d.body, check)
        words = len(body.split())
        if words > max_words:
            check.warnings.append(f"Draft '{d.strategy}' is {words} words, over the {max_words}-word limit.")
        drafts.append(Draft(strategy=d.strategy, subject=_strip_inline(d.subject, check), body=body))
    names = [d.strategy for d in drafts]
    if [n.lower() for n in names] != [s.lower() for s in strategies]:
        check.warnings.append(f"Draft strategies came back as {names}, expected {strategies}.")
    if len(overlaps) != 3:
        check.warnings.append(f"{len(overlaps)} overlaps after the check, not 3.")
    return MatchResult(overlaps=overlaps, gap=gap, lead_angle=lead, drafts=drafts)


def check_report(profile: Profile, match: MatchResult | None, verified: set[str],
                 sources: dict[str, Source], max_words: int, strategies: list[str]
                 ) -> tuple[Profile, MatchResult | None, ReportCheck]:
    check = ReportCheck()
    profile = check_profile(profile, verified, sources, check)
    if match is not None:
        match = check_match(match, verified, sources, check, max_words, strategies)
    return profile, match, check
