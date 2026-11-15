"""Data shapes stored on disk."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Platform = Literal["linkedin", "x", "pasted"]
Kind = Literal["post", "repost", "reshare", "pasted"]


class Source(BaseModel):
    """One fetched post or pasted text. `id` (P#/S#) never changes once assigned."""

    id: str
    platform: Platform
    platform_id: str | None = None  # the platform's own ID, used to match posts on refresh
    kind: Kind = "post"
    url: str | None = None
    published_at: str | None = None  # ISO-8601, UTC
    text: str
    metrics: dict = Field(default_factory=dict)
    title: str | None = None  # pasted sources: the file name


class Person(BaseModel):
    slug: str
    name: str | None = None
    linkedin_handle: str | None = None
    linkedin_entity_id: str | None = None
    x_handle: str | None = None
    fetched_at: dict[str, str] = Field(default_factory=dict)  # platform -> ISO time of last fetch
    next_post_number: int = 1
    next_pasted_number: int = 1
