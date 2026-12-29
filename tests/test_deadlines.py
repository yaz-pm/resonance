"""A suggestion that points at something already over is flagged, not removed."""

from datetime import date

import pytest

from resonance.checker import ReportCheck, check_match
from resonance.critic import check_critique
from resonance.deadlines import deadline, passed
from resonance.models import Change, Critique, Draft, Gap, LeadAngle, MatchResult, Overlap, Source
from resonance.report import _late

CALL = "Share your best workflow! This project we're calling \"Plainwork\" collects real ones.\n\nYou have until Friday, Oct 30th to submit your entry."
AFTER, BEFORE = date(2026, 12, 28), date(2026, 10, 20)


def post(text, sid="P1", when="2026-10-12"):
    return Source(id=sid, platform="linkedin", text=text, published_at=f"{when}T09:00:00+00:00")


@pytest.mark.parametrize("text,expected", [
    (CALL, date(2026, 10, 30)),
    ("Share yours here (by 10/23).", date(2026, 10, 23)),
    ("Applications close on January 5.", date(2027, 1, 5)),  # no year: the next one after the post
    ("Deadline: 2026-11-02", date(2026, 11, 2)),
    ("For the next 48 hours, shipping is free.", date(2026, 10, 14)),
    ("Register by Friday.", date(2026, 10, 16)),
    ("Last chance: tomorrow", date(2026, 10, 13)),
    ("Join us on November 3 for a talk. Tickets are free.", date(2026, 11, 3)),
    ("I started this company on March 3.", None),
    ("We grew 3x by 2025 and hired 24/7 support.", None),
    ("Down from 21% in late 2022.", None),
    ("Offer ends 13/45.", None),
])
def test_deadlines_are_read_from_the_post(text, expected):
    assert deadline(post(text)) == expected


def test_only_a_suggestion_that_names_the_closed_thing_is_flagged():
    sources = {"P1": post(CALL)}
    assert passed("Happy to write it up for Plainwork.", ["P1"], sources, AFTER) == "The deadline in P1 passed on 2026-10-30."
    assert passed("Happy to write it up for Plainwork.", ["P1"], sources, BEFORE) == ""
    assert passed("Show real results, not hype.", ["P1"], sources, AFTER) == ""  # cites the post for something else
    assert passed("Happy to write it up for Plainwork.", ["P2"], sources, AFTER) == ""


def test_talking_points_and_changes_carry_the_flag():
    sources = {"P1": post(CALL)}
    offer = "Offer an entry for Plainwork."
    m = check_match(MatchResult(overlaps=[Overlap(their_side="They run Plainwork.", your_side="Your results.", source_ids=["P1"]),
                                          Overlap(their_side="t", your_side=offer, source_ids=["P1"])],
                                gap=Gap(gap="g", how_to_handle="h"), lead_angle=LeadAngle(angle=offer, source_ids=["P1"])),
                    {"P1"}, sources, ReportCheck())
    assert "2026-10-30" in _late(m.lead_angle) and _late(m.overlaps[0]) == "" and _late(m.overlaps[1])
    c = check_critique(Critique(subject_reaction="a", opening_reaction="b", vibe="human", red_flags=[], survived_gut=True,
                                verdict="Maybe", verdict_reason="r", likely_action="reply", flags=[],
                                changes=[Change(current="Hello", why="w", rewrite=offer, source_ids=["P1"])]),
                       Draft(subject="s", body="Hello there"), {"P1"}, sources, ReportCheck())
    assert len(c.changes) == 1 and "2026-10-30" in _late(c.changes[0])
