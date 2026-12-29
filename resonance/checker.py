"""Citation checker: a finding passes only if its citations hold up against the saved sources.

A finding has one or more citations, each a source ID plus a quote from that source.
A citation holds up when:
  - the ID exists in the person's sources;
  - the ID was in the chunk the model read (an ID from outside it is a guess);
  - the quote is not empty and appears in that source's own text;
  - if the claim is about what the person themselves thinks or did, the quote is their own view (YAS-22).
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
from datetime import date

from .deadlines import passed as deadline_passed
from .models import (BriefPoint, Basis, CheckedCitation, Citation, ExtractedFinding, Finding, Gap, LeadAngle, MatchResult,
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


OTHERS_VIEW = "someone else's view, not their own"


def _clean_quote(quote: str) -> str:
    q = normalize(quote)
    # The model sometimes wraps the quote in quote marks; those aren't part of the source.
    while len(q) >= 2 and q[0] == q[-1] and q[0] in "\"'":
        q = q[1:-1].strip()
    return q


def check_citation(c: Citation, sources: dict[str, Source], chunk_ids: set[str],
                   basis: Basis = "own") -> CheckedCitation:
    quote = _clean_quote(c.quote)
    # A repost is known from the post itself, so the model's tag can't override it.
    view = "repost" if c.source_id in sources and sources[c.source_id].kind == "repost" else c.view
    if c.source_id not in sources:
        problem = f"{c.source_id}: no such source"
    elif c.source_id not in chunk_ids:
        problem = f"{c.source_id}: not in the chunk the model read"
    elif not quote:
        problem = f"{c.source_id}: empty quote"
    elif quote not in normalize(sources[c.source_id].text):
        problem = f"{c.source_id}: quote not found in this source"
    elif basis == "own" and view != "own":
        problem = f"{c.source_id}: {OTHERS_VIEW}"
    else:
        problem = None
    return CheckedCitation(source_id=c.source_id, quote=c.quote, view=view, whose=c.whose, ok=problem is None,
                           problem=problem)


def check_finding(f: ExtractedFinding, chunk: int, sources: dict[str, Source],
                  chunk_ids: set[str]) -> Finding:
    checked = [check_citation(c, sources, chunk_ids, f.basis) for c in f.citations]
    kept = [c for c in checked if c.ok]
    dropped = [c for c in checked if not c.ok]
    problems = [c.problem for c in dropped]
    if not checked:
        problems.append("no source cited")
    names = [c.whose for c in kept if c.view != "own"]
    if kept and f.basis == "shared" and not credits(f.claim, names):
        problems.append(f"passes on {OTHERS_VIEW}, without saying whose")
        kept = []
    return Finding(category=f.category, claim=f.claim, basis=f.basis, source_ids=[c.source_id for c in kept],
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

# Whose view a claim is (YAS-22) follows the same path. Each source ID carries what checked claims used it for:
# "own", "shared" or "habit". A claim about what the person thinks keeps only the IDs that back their own view,
# unless its text credits the view to the person who holds it.

_PASSED_ON = re.compile(r"\b(shar(?:e|es|ed|ing)|post(?:s|ed|ing)?|pass(?:es|ed|ing)? (?:along|on)|relay\w*|quot(?:e|es|ed|ing)|"
                        r"repost\w*|amplif\w*|featur\w*|highlight\w*|prais\w*|recommend\w*|cit(?:e|es|ed|ing))\b", re.I)
_SOMEONE = re.compile(r"\b(guests?|interviewees?|someone else|other people|others)\b", re.I)


def credits(text: str, names: list[str]) -> bool:
    """True if the text says the person passed the view on, and whose it is: a name, or a word like "guest"."""
    if not _PASSED_ON.search(text):
        return False
    words = {w.lower() for n in names for w in re.findall(r"[^\W\d_]{3,}", n) if w[0].isupper()}
    return bool(_SOMEONE.search(text) or words & {w.lower() for w in re.findall(r"[^\W\d_]{3,}", text)})


@dataclass
class Evidence:
    """What each checked source ID may support, and who else's views it carries."""

    basis: dict[str, set[str]] = field(default_factory=dict)
    names: dict[str, list[str]] = field(default_factory=dict)

    def add(self, sid: str, basis: str, whose: str = "") -> None:
        self.basis.setdefault(sid, set()).add(basis)
        if whose:
            self.names.setdefault(sid, []).append(whose)

    @classmethod
    def from_findings(cls, findings: list[Finding]) -> "Evidence":
        out = cls()
        for f in findings:
            for c in f.citations:
                out.add(c.source_id, f.basis, c.whose if c.view != "own" else "")
        return out

    @classmethod
    def from_profile(cls, profile: Profile) -> "Evidence":
        out = cls()
        for name in Profile.model_fields:
            for p in getattr(profile, name):
                for sid in p.source_ids:
                    out.add(sid, p.basis or "own", p.whose)
        return out

    def supports(self, sid: str, text: str, basis: str | None, may_share: bool = True) -> bool:
        has = self.basis.get(sid, set())
        if may_share and "shared" in has and credits(text, self.names.get(sid, [])):
            return True
        if basis == "shared":
            return False
        if basis == "own":
            return "own" in has
        if basis == "habit":
            return bool(has & {"own", "habit"})
        return "own" in has or has == {"habit"}  # not stated: anything that also carries another view needs credit


INLINE_IDS = re.compile(r"\s*\[(?:[PS]\d+)(?:\s*,\s*[PS]\d+)*\]")


@dataclass
class ReportCheck:
    citations_kept: int = 0
    dropped: list[str] = field(default_factory=list)  # "where: ID (reason)"
    removed: list[str] = field(default_factory=list)  # claims removed because no citation held up
    inline_ids_removed: int = 0  # bracketed IDs found inside text, where they don't belong
    warnings: list[str] = field(default_factory=list)
    softened: list[dict] = field(default_factory=list)  # claims the final check reworded: before, after, why (YAS-24)
    evidence: Evidence | None = None  # whose view each ID carries; None skips that check


def post_dates(ids: list[str], sources: dict[str, Source]) -> list[date]:
    return sorted(date.fromisoformat(sources[i].published_at[:10]) for i in ids if i in sources and sources[i].published_at)


def span(ids: list[str], sources: dict[str, Source]) -> str:
    """When the cited posts are from: "2021-04-02", or "2021-04-02 to 2023-01-09"."""
    d = post_dates(ids, sources)
    return "" if not d else d[0].isoformat() if d[0] == d[-1] else f"{d[0].isoformat()} to {d[-1].isoformat()}"


def _keep_ids(ids: list[str], where: str, verified: set[str], sources: dict[str, Source],
              check: ReportCheck, text: str = "", basis: str | None = None, may_share: bool = True) -> list[str]:
    kept: list[str] = []
    for sid in ids:
        if sid in kept:
            continue
        if sid in verified and check.evidence and not check.evidence.supports(sid, text, basis, may_share):
            check.dropped.append(f"{where}: {sid} ({OTHERS_VIEW})")
        elif sid in verified:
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
            ids = _keep_ids(p.source_ids, f"profile {name} #{i}", verified, sources, check, text, p.basis or "own")
            if ids:
                points.append(p.model_copy(update={"text": text, "source_ids": ids, "dates": span(ids, sources)}))
            else:
                check.removed.append(f"profile {name}: {text}")
        sections[name] = points
    return Profile(**sections)


def check_match(match: MatchResult, verified: set[str], sources: dict[str, Source], check: ReportCheck) -> MatchResult:
    overlaps = []
    for i, o in enumerate(match.overlaps, 1):
        ids = _keep_ids(o.source_ids, f"overlap #{i}", verified, sources, check, o.their_side, o.basis)
        o = Overlap(their_side=_strip_inline(o.their_side, check),
                    your_side=_strip_inline(o.your_side, check), source_ids=ids, basis=o.basis,
                    deadline_passed=deadline_passed(o.your_side, ids, sources))
        if ids:
            overlaps.append(o)
        else:
            check.removed.append(f"overlap: {o.their_side}")
    lead = match.lead_angle
    lead_ids = _keep_ids(lead.source_ids, "lead angle", verified, sources, check, lead.angle, lead.basis)
    angle = _strip_inline(lead.angle, check)
    if not lead_ids and any(d.startswith("lead angle:") and OTHERS_VIEW in d for d in check.dropped):
        check.removed.append(f"lead angle: {angle}")
        check.warnings.append("The lead credited someone else's view to them, so it was removed. "
                              "Run `resonance match` for a new one.")
        angle = "No lead passed the check on whose view it is. Run `resonance match` for a new one."
    elif not lead_ids:
        check.warnings.append("The lead angle has no checked citation; treat it as a suggestion.")
    lead = LeadAngle(angle=angle, source_ids=lead_ids, basis=lead.basis,
                     deadline_passed=deadline_passed(angle, lead_ids, sources))

    def brief(p: BriefPoint | None, where: str) -> BriefPoint | None:
        if p is None:
            return None
        ids = _keep_ids(p.source_ids, where, verified, sources, check, p.text, p.basis)
        text = _strip_inline(p.text, check)
        if not ids:
            check.removed.append(f"{where}: {text}")
            return None
        return p.model_copy(update={"text": text, "source_ids": ids, "deadline_passed": deadline_passed(text, ids, sources)})

    one, ref = brief(match.one_thing, "one thing to say"), brief(match.reference, "one thing to reference")
    recent = [r for i, p in enumerate(match.recent, 1) if (r := brief(p, f"posted lately #{i}"))]
    gap = Gap(gap=_strip_inline(match.gap.gap, check), how_to_handle=_strip_inline(match.gap.how_to_handle, check))
    if len(overlaps) != 3:
        check.warnings.append(f"{len(overlaps)} overlaps after the check, not 3.")
    if one is None:
        check.warnings.append("The brief has no top sentence: none passed the check. Run `resonance match` for a new one.")
    return MatchResult(overlaps=overlaps, gap=gap, lead_angle=lead, one_thing=one, reference=ref, recent=recent)


def check_report(profile: Profile, match: MatchResult | None, verified: set[str],
                 sources: dict[str, Source]) -> tuple[Profile, MatchResult | None, ReportCheck]:
    check = ReportCheck()
    profile = check_profile(profile, verified, sources, check)
    if match is not None:
        match = check_match(match, verified, sources, check)
    return profile, match, check
