"""Settings read from the environment (and a local .env file)."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_LINKEDIN_CAP = 200
DEFAULT_X_CAP = 300


def load_env() -> None:
    """Load .env from the current folder, without overriding real environment variables."""
    load_dotenv(Path.cwd() / ".env", override=False)


def data_dir() -> Path:
    return Path(os.environ.get("RESONANCE_DATA_DIR", "data"))


def socialfetch_key() -> str | None:
    key = os.environ.get("SOCIALFETCH_API_KEY", "").strip()
    return key or None


# Extraction (YAS-7). Model choices are the owner's call: check before changing them.
EXTRACT_MODEL = "claude-sonnet-5-5"
EXTRACT_EFFORT = "high"
EXTRACT_MAX_TOKENS = 32_000  # per chunk, includes thinking; also the "at most" figure in the estimate
EXTRACT_TYPICAL_OUTPUT_TOKENS = 9_000  # per chunk, for the "about" figure (live run 2026-11-15: ~8.7k with one quote per citation)
EXTRACT_WORKERS = 4  # chunks extracted at the same time
DEFAULT_CHUNK_TOKENS = 10_000  # research notes section 6 started at 20k; 10k kept more concrete detail (YAS-9)


def anthropic_key_set() -> bool:
    """True if a key is set. Never read or print the value."""
    return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())


# Synthesis (YAS-8). Opus merges findings into the profile, then writes the match and drafts.
SYNTH_MODEL = "claude-opus-5-5"
SYNTH_EFFORT = "high"  # Opus 5.5 defaults to medium; quality matters most in this step
SYNTH_MAX_TOKENS = 32_000  # per call, includes thinking
SYNTH_TYPICAL_OUTPUT_TOKENS = 8_000  # per call, for the "about" figure

# Drafts: the owner's decisions of 2026-11-15. Ask before changing them.
DRAFT_CHANNEL = "email"
DRAFT_MAX_WORDS = 100  # body only, not the subject line. A ceiling: a person's own rule can only lower it (YAS-15)
RULE_MIN_WORDS = 40  # a rule-derived limit is never set below this, so a draft can still say something
DRAFT_STRATEGIES = [
    ("Shared belief", "Open with a value you both hold, shown by something they said, and tie it to "
                      "something true about the writer."),
    ("Proof of work", "Open with something the writer made or did that maps directly to what they look for."),
    ("Direct and brief", "A short, plain ask that respects their time: who the writer is, why this person, "
                         "and what they want. The shortest of the three."),
]

# Persona critic (YAS-10): the owner approved Opus 5.5 and this design on 2026-11-15
# (plans/design_persona_critic.md). Ask before changing the flag list or verdict scale.
CRITIC_MODEL = SYNTH_MODEL
CRITIC_EFFORT = SYNTH_EFFORT
CRITIC_MAX_TOKENS = 32_000  # per call, includes thinking; the "at most" figure in the estimate
CRITIC_TYPICAL_OUTPUT_TOKENS = 4_500  # per call, for the "about" figure (a guess until the first live run)
CRITIC_MAX_CHANGES = 5
CRITIC_FLAG_KINDS = ("broke their rule", "wrong motivation", "weak bridge", "bad personalization", "CTA mismatch",
                     "tone clash", "credibility gap", "unclear wording", "length", "spam", "confessed weakness")
# YAS-16 (owner, 2026-11-15): flags about the message's own wording need no source ID; they're labelled instead.
WORDING_FLAG_KINDS = ("unclear wording", "length", "spam", "tone clash", "confessed weakness")
# YAS-16 follow-up (owner, 2026-11-16): a message that admits a weakness is flagged at least Medium, so it
# can't end the loop on a Yes. Severities below are enforced by the checker, whatever the critic said.
FORCED_SEVERITY = {"broke their rule": "High"}
MIN_SEVERITY = {"confessed weakness": "Medium"}
CRITIC_FLAG_HINTS = {"bad personalization": "including \"I noticed…\" openers and flattery",
                     "weak bridge": "the proof isn't connected to what you care about most; High if the connection is missing",
                     "confessed weakness": "the message admits a gap or lack of experience; at least Medium",
                     "unclear wording": "a phrase you'd misread or have to reread, such as an ambiguous claim",
                     "broke their rule": "the message breaks one of your rules from the world model; always High"}
# YAS-15 (owner, 2026-11-15): the person's own rules are hard constraints. Breaking one, or going over the
# word limit, is always a High flag, and the report marks such a version (the owner picks which to send, YAS-16).

# Critic rewrite loop (YAS-13): the owner's choices of 2026-11-15. Ask before changing them.
CRITIC_MAX_REWRITES = 2  # so at most 3 full reads of the picked draft
# The first rewrite always runs when the critic suggests changes, even after a Yes with no High flags;
# that rule stops the loop only from the second round on (owner's choice after the first live loop run).
REWRITE_TOP_CHANGES = 3  # the writer applies only the critic's top-ranked changes
REWRITE_MIN_CHANGE = 0.10  # stop when a rewrite changes less than this share of words
# A change that needs a fact the about-me doesn't give is never applied. The report asks the owner for the fact
# instead (owner, 2026-12-28, after a rewrite claimed a store visit that never happened).

# The most one run may spend on Claude, in dollars (owner, 2026-12-28). Enforced before every call.
MAX_RUN_COST = 3.00
