"""YAS-22: whose view a quote is. Only the person's own view may back a claim about what they think."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from resonance.checker import (OTHERS_VIEW, Evidence, ReportCheck, check_finding, check_match, check_profile,
                               credits)
from resonance.cli import app
from resonance.critic import check_critique, check_world_model
from resonance.models import (Citation, Critique, Draft, ExtractedFinding, Flag, Gap, LeadAngle, MatchResult, Overlap,
                              Profile, ProfilePoint, Source, WorldModel, WorldPoint)
from tests.conftest import li_activity

runner = CliRunner()

# The three shapes that went wrong in the first public sample, with made-up people.
POSTS = {
    "P1": "My biggest takeaways from Ada Stone:\n\n1. Pricing is a promise.\n2. Roadmaps are mostly theater.",
    "P2": "\"Hire for slope, not intercept.\" \u2014 Ben Okoro",
    "P3": "Most brands are not an advantage. Speed isn't one either.\n\nIn today's guest post, Cy Lund explains why.",
    "P4": "I read every support ticket myself. It's the best hour of my day.",
}
SOURCES = {k: Source(id=k, platform="linkedin", text=v) for k, v in POSTS.items()}
IDS = set(SOURCES)


def cite(sid, quote, view="own", whose=""):
    return Citation(source_id=sid, quote=quote, view=view, whose=whose)


def check(claim, basis, *cites, sources=SOURCES):
    return check_finding(ExtractedFinding(category="value", claim=claim, basis=basis, citations=list(cites)), 1,
                         sources, IDS)


RELAYED = [("P1", "Roadmaps are mostly theater.", "Ada Stone"), ("P2", "Hire for slope, not intercept.", "Ben Okoro"),
           ("P3", "Most brands are not an advantage.", "Cy Lund")]


@pytest.mark.parametrize("sid,quote,whose", RELAYED, ids=["takeaways list", "quoted guest", "guest post intro"])
def test_a_relayed_view_cant_back_a_belief_but_can_be_shared_with_credit(sid, quote, whose):
    c = cite(sid, quote, "relayed", whose)
    belief = check("They believe this.", "own", c)
    assert belief.status == "failed" and belief.dropped_citations[0].problem == f"{sid}: {OTHERS_VIEW}"
    assert check(f"They shared {whose}'s view that this is so.", "shared", c).source_ids == [sid]
    uncredited = check("They think this is so.", "shared", c)
    assert uncredited.status == "failed" and uncredited.source_ids == [] and "without saying whose" in uncredited.problems[0]


def test_an_own_claim_keeps_its_own_quotes_and_loses_the_rest():
    f = check("They stay close to customers.", "own", cite("P4", "I read every support ticket myself."),
              cite("P1", "Pricing is a promise.", "relayed", "Ada Stone"))
    assert f.status == "passed" and f.source_ids == ["P4"]


def test_a_repost_is_never_their_own_view_whatever_the_model_says():
    sources = {**SOURCES, "P4": SOURCES["P4"].model_copy(update={"kind": "repost"})}
    f = check("They read tickets.", "own", cite("P4", "I read every support ticket myself."), sources=sources)
    assert f.status == "failed" and f.dropped_citations[0].view == "repost"


def test_credit_needs_both_the_sharing_and_whose_view_it_is():
    assert credits("They shared Ada Stone's view that roadmaps are theater.", ["Ada Stone"])
    assert credits("They passed along a guest's view.", [])
    assert credits("They often post guests' views on pricing.", ["Ada Stone"])
    assert not credits("They shared the view that roadmaps are theater.", ["Ada Stone"])
    assert not credits("Ada Stone is right about roadmaps.", ["Ada Stone"])


def point(text, *ids, basis="own", whose=""):
    return ProfilePoint(text=text, source_ids=list(ids), basis=basis, whose=whose)


def profile(*values):
    return Profile(background=[], values=list(values), hiring_signals=[], pet_peeves=[], recurring_stories=[],
                   writing_style=[])


SHARED = point("They shared Ada Stone's view that roadmaps are theater.", "P1", basis="shared", whose="Ada Stone")
OWN = point("They read every ticket.", "P4")


def test_the_profile_cant_turn_a_shared_view_into_a_belief():
    evidence = Evidence()
    evidence.add("P1", "shared", "Ada Stone")
    evidence.add("P4", "own")
    rc = ReportCheck(evidence=evidence)
    out = check_profile(profile(SHARED, OWN, point("They think roadmaps are theater.", "P1"),
                                point("They think roadmaps are theater.", "P1", basis="shared", whose="Ada Stone"),
                                point("They value closeness to customers.", "P4", "P1")), IDS, SOURCES, rc)
    assert [p.source_ids for p in out.values] == [["P1"], ["P4"], ["P4"]] and len(rc.removed) == 2
    assert out.values[0].whose == "Ada Stone"


def later():
    return ReportCheck(evidence=Evidence.from_profile(profile(SHARED, OWN)))


def test_talking_points_must_credit_a_shared_view():
    def build(lead):
        return MatchResult(overlaps=[Overlap(their_side="They hate roadmaps.", your_side="x", source_ids=["P1"]),
                                     Overlap(their_side="They shared Ada Stone's view on roadmaps.", your_side="x",
                                             source_ids=["P1"], basis="shared"),
                                     Overlap(their_side="They read tickets.", your_side="x", source_ids=["P4"], basis="own")],
                           gap=Gap(gap="g", how_to_handle="h"), lead_angle=lead)
    rc = later()
    out = check_match(build(LeadAngle(angle="They argue roadmaps are theater.", source_ids=["P1"], basis="own")),
                      IDS, SOURCES, rc)
    assert [o.source_ids for o in out.overlaps] == [["P1"], ["P4"]]
    assert "roadmaps" not in out.lead_angle.angle and any("someone else's view" in w for w in rc.warnings)
    ok = check_match(build(LeadAngle(angle="They shared Ada Stone's view on roadmaps.", source_ids=["P1"])), IDS,
                     SOURCES, later())
    assert ok.lead_angle.source_ids == ["P1"]


def test_a_rule_cant_rest_only_on_someone_elses_view():
    rule = lambda t, *ids, **kw: WorldPoint(text=t, source_ids=list(ids), **kw)
    world = WorldModel(their_rules=[rule("Skip roadmaps.", "P1", basis="own"), rule("Don't show a roadmap.", "P1"),
                                    rule("They shared Ada Stone's view: no roadmaps.", "P1", basis="shared"),
                                    rule("Show you've read tickets.", "P4", "P1", basis="own")],
                       max_words=None, daily_reality=[], inbox_behavior=[],
                       psychology=[rule("They shared Ada Stone's view on roadmaps.", "P1", basis="shared")])
    out = check_world_model(world, IDS, SOURCES, later())
    assert [(r.text, r.source_ids) for r in out.their_rules] == [("Show you've read tickets.", ["P4"])]
    assert len(out.psychology) == 1  # elsewhere a credited view is fine


def test_the_critique_must_credit_a_shared_view():
    flag = lambda issue: Flag(kind="weak bridge", location="subject", severity="Low", issue=issue, source_ids=["P1"])
    c = Critique(subject_reaction="Plain.", opening_reaction="Plain.", vibe="human", red_flags=[], survived_gut=True,
                 verdict="Maybe", verdict_reason="They dislike roadmaps.", verdict_source_ids=["P1", "P4"],
                 likely_action="reply", changes=[],
                 flags=[flag("They dislike roadmaps."), flag("It misses Ada Stone's view on roadmaps, which they shared.")])
    out = check_critique(c, Draft(subject="s", body="b"), IDS, SOURCES, later())
    assert len(out.flags) == 1 and "Ada Stone" in out.flags[0].issue and out.verdict_source_ids == ["P4"]


def test_a_run_tells_the_profile_step_whose_view_it_is_and_reports_what_it_dropped(fake_api, tmp_path):
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    other = cite("P1", "LinkedIn post number", "relayed", "Ada Stone")
    fake_api.llm.extra = [
        ExtractedFinding(category="value", claim="They shared Ada Stone's view.", basis="shared", citations=[other]),
        ExtractedFinding(category="value", claim="They believe it.", basis="own", citations=[other])]
    (tmp_path / "about_me.md").write_text("I fix messy operations.")
    result = runner.invoke(app, ["run", "--linkedin", "https://www.linkedin.com/in/example-founder/", "--goal", "g", "--yes"])
    assert result.exit_code == 0, result.output
    assert f"1 dropped: {OTHERS_VIEW}" in result.output
    prompt = next(c["user"] for c in fake_api.llm.calls if c["output_type"] == "Profile")
    assert '"basis": "shared"' in prompt and '"whose": "Ada Stone"' in prompt and "They believe it." not in prompt
    run = next((tmp_path / "data/people/example-founder/runs").iterdir())
    points = json.loads((run / "profile.json").read_text())["values"]
    assert [p["whose"] for p in points if p["basis"] == "shared"] == ["Ada Stone"]


def test_a_profile_saved_before_views_were_tagged_still_works_with_a_warning(fake_api, tmp_path):
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    (tmp_path / "about_me.md").write_text("I fix messy operations.")
    runner.invoke(app, ["run", "--linkedin", "https://www.linkedin.com/in/example-founder/", "--goal", "g", "--yes"])
    path = next((tmp_path / "data/people/example-founder/runs").iterdir()) / "profile.json"
    old = json.loads(path.read_text())
    path.write_text(json.dumps({k: [{"text": p["text"], "source_ids": p["source_ids"]} for p in v] for k, v in old.items()}))
    result = runner.invoke(app, ["match", "example-founder", "--goal", "g", "--yes"])
    assert result.exit_code == 0 and "saved before views were tagged" in result.output
