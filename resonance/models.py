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


Category = Literal["background", "value", "hiring_signal", "pet_peeve", "recurring_story", "writing_style"]
CheckStatus = Literal["passed", "failed"]


class Citation(BaseModel):
    """One cited source and a passage copied exactly from that source."""

    source_id: str
    quote: str


class ExtractedFinding(BaseModel):
    """One finding as the model returns it, before checking. Every cited source carries its
    own quote, so each citation can be checked against that source's text."""

    category: Category
    claim: str
    citations: list[Citation]


class ExtractionResult(BaseModel):
    """The structured output schema for one chunk."""

    findings: list[ExtractedFinding]


class CheckedCitation(Citation):
    ok: bool
    problem: str | None = None


class Finding(BaseModel):
    """A checked finding, saved to findings/chunk_NN.json. Only `passed` findings go to later
    steps. A finding passes if at least one citation checked out; citations that didn't are
    moved to `dropped_citations` and never used."""

    category: Category
    claim: str
    source_ids: list[str]  # IDs of the citations that checked out, the only ones later steps may cite
    citations: list[CheckedCitation]  # the citations that checked out
    dropped_citations: list[CheckedCitation] = Field(default_factory=list)  # each with its problem
    chunk: int
    status: CheckStatus
    problems: list[str] = Field(default_factory=list)  # why citations were dropped, or why it failed


# --- synthesis (YAS-8) ----------------------------------------------------------------------

class ProfilePoint(BaseModel):
    text: str  # one specific statement about the person, without inline IDs
    source_ids: list[str]  # IDs from the checked findings that back it


class Profile(BaseModel):
    """What Opus writes from the checked findings."""

    background: list[ProfilePoint]
    values: list[ProfilePoint]
    hiring_signals: list[ProfilePoint]
    pet_peeves: list[ProfilePoint]
    recurring_stories: list[ProfilePoint]
    writing_style: list[ProfilePoint]


class Overlap(BaseModel):
    their_side: str  # what they care about
    your_side: str  # the true thing about the reader that meets it
    source_ids: list[str]  # backs their side


class Gap(BaseModel):
    gap: str
    how_to_handle: str


class LeadAngle(BaseModel):
    angle: str
    source_ids: list[str]


class Draft(BaseModel):
    strategy: str
    subject: str
    body: str


class MatchResult(BaseModel):
    """What Opus writes from the profile, the reader's about-me and the goal."""

    overlaps: list[Overlap]
    gap: Gap
    lead_angle: LeadAngle
    drafts: list[Draft]


# --- persona critic (YAS-10) ----------------------------------------------------------------

from . import config as _config  # noqa: E402  (the flag kinds live in config)

FlagKind = Literal[_config.CRITIC_FLAG_KINDS]  # type: ignore[valid-type]
Vibe = Literal["spam", "bot", "human", "gets_me"]


class WorldPoint(BaseModel):
    text: str
    source_ids: list[str]  # profile IDs that support it; empty only when inferred
    inferred: bool = False  # True: "unknown: inferred from role"


class WorldModel(BaseModel):
    """How the person lives, decides and treats their inbox, built once per profile."""

    their_rules: list[WorldPoint]  # how they want to be written to, from their own words; hard constraints (YAS-15)
    max_words: int | None  # a word limit one of their rules implies, or None
    daily_reality: list[WorldPoint]
    psychology: list[WorldPoint]
    inbox_behavior: list[WorldPoint]


class GutRead(BaseModel):
    strategy: str
    subject_reaction: str
    opening_reaction: str
    vibe: Vibe
    survives: Literal["yes", "maybe", "no"]
    source_ids: list[str]
    uncited: bool = False  # set by the checker: no citation held up, text kept and marked


class GutPass(BaseModel):
    """The first two seconds on every draft, and which one gets the full read."""

    reads: list[GutRead]
    pick: str  # a strategy name
    pick_reason: str


class CloseItem(BaseModel):
    text: str
    source_ids: list[str]
    uncited: bool = False


class CloseRead(BaseModel):
    motivation_fit: CloseItem
    bridge: CloseItem
    credibility: CloseItem
    ask_worth_it: CloseItem


class Flag(BaseModel):
    kind: FlagKind
    location: str  # "subject" or "paragraph N"
    severity: Literal["High", "Medium", "Low"]
    issue: str
    source_ids: list[str]
    about_wording: bool = False  # set by the checker: an uncited flag about the message's own wording (YAS-16)


class Change(BaseModel):
    current: str  # exact text from the draft
    why: str
    rewrite: str
    needs_confirmation: bool = False  # needs a fact the writer hasn't given; `rewrite` is then a question to them
    about_wording: bool = False  # only fixes wording, so it needs no source ID (YAS-16)
    source_ids: list[str]


class Critique(BaseModel):
    """The person's two-pass read of one draft."""

    subject_reaction: str
    opening_reaction: str
    vibe: Vibe
    red_flags: list[str]
    survived_gut: bool
    close_read: CloseRead | None = None  # only if it survived the gut pass
    verdict: Literal["Yes", "Maybe", "No"]
    verdict_reason: str
    likely_action: Literal["reply", "forward", "skim_and_forget", "archive", "delete"]
    flags: list[Flag]
    changes: list[Change]
