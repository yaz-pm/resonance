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

from .models import CheckedCitation, Citation, ExtractedFinding, Finding, Source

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
