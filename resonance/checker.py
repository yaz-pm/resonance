"""Citation checker: a finding passes only if its citations hold up against the saved sources.

Rules for one finding:
  - it cites at least one source ID;
  - every cited ID exists in the person's sources;
  - every cited ID was in the chunk the model read (an ID from outside it is a guess);
  - the quote is not empty and appears in at least one cited source's text.

Matching ignores differences that aren't about wording: Unicode forms, curly versus straight
quotes, dash styles and runs of whitespace. It is case-sensitive, and an ellipsis in a quote
is not treated as a wildcard, so a quote stitched from separate parts fails.
"""

from __future__ import annotations

import re
import unicodedata

from .models import ExtractedFinding, Finding, Source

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


def check_finding(f: ExtractedFinding, chunk: int, sources: dict[str, Source],
                  chunk_ids: set[str]) -> Finding:
    problems: list[str] = []
    found_in: list[str] = []
    quote = _clean_quote(f.quote)
    if not f.source_ids:
        problems.append("no source cited")
    if not quote:
        problems.append("empty quote")
    readable: list[str] = []
    for sid in f.source_ids:
        if sid not in sources:
            problems.append(f"{sid}: no such source")
        elif sid not in chunk_ids:
            problems.append(f"{sid}: not in the chunk the model read")
        else:
            readable.append(sid)
    if quote:
        found_in = [sid for sid in readable if quote in normalize(sources[sid].text)]
        if readable and not found_in:
            problems.append(f"quote not found in {', '.join(readable)}")
    return Finding(**f.model_dump(), chunk=chunk, status="failed" if problems else "passed",
                   problems=problems, quote_found_in=found_in)


def check_findings(findings: list[ExtractedFinding], chunk: int, sources: dict[str, Source],
                   chunk_ids: set[str]) -> list[Finding]:
    return [check_finding(f, chunk, sources, chunk_ids) for f in findings]


def passed(findings: list[Finding]) -> list[Finding]:
    """The findings later steps may use."""
    return [f for f in findings if f.status == "passed"]
