"""Split a person's sources into token-sized chunks of whole sources.

Every run is chunked the same way, for 20 posts or 500. A source is never split across
chunks; one that is bigger than the budget gets a chunk of its own. Posts go oldest first,
so each chunk covers a stretch of time, then pasted sources at the end.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from html import escape

from .models import Source

# Rough tokens per character for English social posts. Leans high (real is nearer 1/4),
# so chunks come out a little small and cost estimates a little high, never the reverse.
CHARS_PER_TOKEN = 3.5

KIND_NOTES = {
    "repost": "someone else's post that this person reposted; not their own words",
    "reshare": "this person's comment on someone else's post; the text is their own words",
}


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def format_source(s: Source) -> str:
    """One source as the model sees it. The id attribute is what findings must cite."""
    attrs = {"id": s.id, "platform": s.platform, "kind": s.kind}
    if s.published_at:
        attrs["date"] = s.published_at[:10]
    if s.title:
        attrs["title"] = s.title
    if s.kind in KIND_NOTES:
        attrs["note"] = KIND_NOTES[s.kind]
    head = " ".join(f'{k}="{escape(v, quote=True)}"' for k, v in attrs.items())
    return f"<source {head}>\n{s.text.strip()}\n</source>"


@dataclass
class Chunk:
    number: int  # 1-based, used in findings/chunk_NN.json
    sources: list[Source] = field(default_factory=list)
    tokens: int = 0

    @property
    def source_ids(self) -> list[str]:
        return [s.id for s in self.sources]

    @property
    def text(self) -> str:
        return "\n\n".join(format_source(s) for s in self.sources)


def order_sources(sources: list[Source]) -> list[Source]:
    """Dated posts oldest first, then undated posts, then pasted sources in S# order."""
    posts = [s for s in sources if s.platform != "pasted"]
    pasted = [s for s in sources if s.platform == "pasted"]
    posts.sort(key=lambda s: (s.published_at is None, s.published_at or "", s.id))
    pasted.sort(key=lambda s: int(s.id[1:]) if s.id[1:].isdigit() else 0)
    return posts + pasted


def chunk_sources(sources: list[Source], budget: int) -> list[Chunk]:
    """Fill each chunk with whole sources up to `budget` tokens. Empty sources are skipped."""
    chunks: list[Chunk] = []
    current = Chunk(number=1)
    for s in order_sources(sources):
        if not s.text.strip():
            continue
        cost = estimate_tokens(format_source(s)) + 1
        if current.sources and current.tokens + cost > budget:
            chunks.append(current)
            current = Chunk(number=len(chunks) + 1)
        current.sources.append(s)
        current.tokens += cost
    if current.sources:
        chunks.append(current)
    return chunks
