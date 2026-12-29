"""YAS-26: the report opens with a brief. Its parts follow the same citation rules as everything else."""

from __future__ import annotations

from datetime import date

import pytest

from resonance import support
from resonance.checker import ReportCheck, check_match
from resonance.extract import load_prompt
from resonance.models import BriefPoint, Gap, LeadAngle, MatchResult, Overlap, Profile, ProfilePoint, Source
from resonance.report import _linked, is_dont, when
from resonance.synth import build_match_prompt


def src(sid: str, day: str, text: str = "words") -> Source:
    return Source(id=sid, platform="linkedin", platform_id=sid, kind="post", url=f"https://x.test/{sid}",
                  published_at=f"{day}T00:00:00+00:00", text=text)


SOURCES = {"P1": src("P1", "2022-12-01"), "P2": src("P2", "2023-09-20"), "P3": src("P3", "2023-11-05"), "P4": src("P4", "2023-12-20")}


def match(**extra) -> MatchResult:
    return MatchResult(overlaps=[Overlap(their_side="t", your_side="y", source_ids=["P4"])], gap=Gap(gap="g", how_to_handle="h"),
                       lead_angle=LeadAngle(angle="a", source_ids=["P4"]), **extra)


def test_a_part_with_no_checked_source_is_left_out_of_the_brief():
    check = ReportCheck()
    m = check_match(match(one_thing=BriefPoint(text="Say this.", source_ids=["P999"]), reference=BriefPoint(text="A story.", source_ids=["P3"]),
                          recent=[BriefPoint(text="New.", source_ids=["P4"]), BriefPoint(text="Bad.", source_ids=[])]), set(SOURCES), SOURCES, check)
    assert m.one_thing is None and m.reference.source_ids == ["P3"] and [p.text for p in m.recent] == ["New."]
    assert any("no top sentence" in w for w in check.warnings) and any("Say this." in r for r in check.removed)


def test_lately_means_the_last_90_days(monkeypatch):
    monkeypatch.setattr(support, "today", lambda: date(2024, 1, 1))
    m, check = match(recent=[BriefPoint(text="Mixed.", source_ids=["P2", "P4"]), BriefPoint(text="Old.", source_ids=["P2"])]), ReportCheck()
    support.apply_rules(support.claims_in(m), set(SOURCES), SOURCES, check)
    assert [p.source_ids for p in m.recent] == [["P4"], []] and "over 90 days old" in check.dropped[0]


def test_every_part_of_the_brief_gets_the_final_check():
    m = match(one_thing=BriefPoint(text="1", source_ids=["P4"]), reference=BriefPoint(text="2", source_ids=["P4"]),
              recent=[BriefPoint(text="3", source_ids=["P4"])])
    assert [c.text for c in support.claims_in(m)] == ["1", "a", "t", "2", "3"]


def test_a_run_from_before_the_brief_still_loads():
    m = MatchResult.model_validate({"overlaps": [], "gap": {"gap": "g", "how_to_handle": "h"}, "lead_angle": {"angle": "a", "source_ids": []}})
    assert m.one_thing is None and m.recent == []


def test_claims_link_to_their_posts_and_say_when():
    assert _linked(["P2", "P3"], SOURCES) == " ([P2](https://x.test/P2), [P3](https://x.test/P3); Sep to Nov 2023)"
    assert when(["P1", "P4"], SOURCES) == "Dec 2022 to Dec 2023" and when(["P4"], SOURCES) == "Dec 2023" and _linked([], SOURCES) == ""


@pytest.mark.parametrize("rule, dont", [("Don't pitch a demo.", True), ("Don\u2019t open with praise.", True), ("Avoid jargon.", True),
                                        ("Keep it short.", False), ("Donate nothing.", False)])
def test_rules_split_into_do_and_dont(rule, dont):
    assert is_dont(rule) is dont


def test_the_prompt_gives_each_posts_date_and_keeps_shared_work_shared():
    p = Profile(**{n: [] for n in Profile.model_fields} | {"values": [ProfilePoint(text="t", source_ids=["P1", "P4"])]})
    prompt = build_match_prompt(p, "about", "goal", sources=SOURCES)
    assert "P4 2023-12-20 post\nP1 2022-12-01 post" in prompt and "P2 2023" not in prompt
    assert "hired someone" in load_prompt("match_system.txt") and "others helped with" in load_prompt("critique_system.txt")
