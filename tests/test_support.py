"""YAS-24: a claim says only what its posts say. The final check, and the rules in code that run after it."""

from __future__ import annotations

import json
from datetime import date

import pytest
from typer.testing import CliRunner

from resonance import support
from resonance.checker import ReportCheck
from resonance.cli import app
from resonance.models import (BriefPoint, CloseItem, CloseRead, Critique, Gap, LeadAngle, MatchResult, Overlap, Person, Profile, ProfilePoint,
                              Source, SupportCheck, SupportResult, WorldModel, WorldPoint)
from resonance.synth import StepResult
from tests.conftest import li_activity

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"


def src(sid: str, day: str) -> Source:
    return Source(id=sid, platform="linkedin", platform_id=sid, kind="post", url=None, published_at=f"{day}T00:00:00+00:00",
                  text=f"text of {sid}")


OLD = {i: src(i, d) for i, d in [("P1", "2020-05-01"), ("P2", "2021-03-01"), ("P3", "2021-06-01")]}
NEW = {i: src(i, "2023-11-01") for i in ("P7", "P8", "P9")}
SOURCES = OLD | NEW


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(support, "today", lambda: date(2024, 1, 1))


def profile(**sections) -> Profile:
    return Profile(**{n: sections.get(n, []) for n in Profile.model_fields})


def point(text: str, *ids: str) -> ProfilePoint:
    return ProfilePoint(text=text, source_ids=list(ids), basis="own")


class Checker:
    """Replies to the final check with whatever a test gives, "supported" for the rest."""

    def __init__(self, **answers):
        self.answers, self.user = answers, None

    def call(self, *, model, system, user, max_tokens, effort, output_type):
        from resonance.extract import ModelReply
        self.user = user
        claims = [json.loads(x) for x in user.split("<claims>\n")[1].split("\n</claims>")[0].splitlines()]
        out = []
        for c in claims:
            a = self.answers.get(c["id"], {})
            if a is not None:
                out.append(SupportCheck(**({"id": c["id"], "verdict": "supported", "text": "", "source_ids": c["source_ids"],
                                            "stated": False, "reason": ""} | a)))
        return ModelReply(SupportResult(checks=out), 100, 50, "end_turn", served_by=model)


def checked(result, **answers):
    check, llm = ReportCheck(), Checker(**answers)
    out, _ = support.final_check(llm, result, set(SOURCES), SOURCES, support.now_block(None), check, lambda *a: a[1](), "profile")
    return out, check, llm


# --- the final check ---------------------------------------------------------------------------

def test_claims_are_kept_softened_or_dropped():
    before = profile(values=[point("They value candor.", "P7"), point("They think candor matters most.", "P7", "P8"),
                             point("They hate meetings.", "P9")])
    out, check, _ = checked(before, c2=dict(verdict="soften", text="They think candor matters.", source_ids=["P8"], reason="Not most."),
                            c3=dict(verdict="drop", reason="P9 says nothing about meetings."))
    assert [(p.text, p.source_ids) for p in out.values] == [
        ("They value candor.", ["P7"]), ("They think candor matters.", ["P8"]), ("They hate meetings.", [])]
    assert check.softened == [{"before": "They think candor matters most.", "after": "They think candor matters.", "why": "Not most."}]
    assert "P9 says nothing about meetings." in check.dropped[0]
    assert before.values[2].source_ids == ["P9"]  # the input isn't changed


def test_a_claim_the_check_skips_is_dropped_and_it_cant_add_a_source():
    out, check, _ = checked(profile(values=[point("One.", "P7"), point("Two.", "P8")]), c1=None, c2=dict(source_ids=["P8", "P9"]))
    assert [p.source_ids for p in out.values] == [[], ["P8"]]
    assert "skipped" in check.dropped[0]


def test_the_check_sees_the_full_posts_their_dates_today_and_the_current_role():
    person = Person(slug="x", headline="Adviser", headline_at="2023-12-30T00:00:00+00:00")
    assert "headline on 2023-12-30: Adviser" in support.now_block(person)
    _, _, llm = checked(profile(values=[point("One.", "P2")]))
    assert "text of P2" in llm.user and "2021-03-01" in llm.user and "text of P7" not in llm.user
    assert "<today>2024-01-01</today>" in llm.user and "Nothing here shows their current role" in llm.user


def test_batches_run_side_by_side_and_one_failure_leaves_the_rest_checked():
    import threading
    from resonance.extract import ModelReply
    meet = threading.Barrier(3, timeout=5)  # passes only if all three calls are running at once

    class Llm(Checker):
        def call(self, **k):
            meet.wait()
            if '"claim": "Claim 0."' in k["user"]:
                return ModelReply(None, 10, 0, "refusal", "declined")
            return super().call(**k)

    check = ReportCheck()
    out, s = support.final_check(Llm(), profile(values=[point(f"Claim {i}.", "P7") for i in range(20)]), set(SOURCES), SOURCES, "",
                                 check, lambda *a: a[1](), "profile")
    assert [p.text for p in out.values] == [f"Claim {i}." for i in range(20)]
    assert len(check.warnings) == 1 and "6 claims in the profile failed (declined)" in check.warnings[0]
    assert s.input_tokens == 210 and s.error == "declined"


def test_a_failed_check_warns_and_the_rules_in_code_still_run():
    check = ReportCheck()
    failed = lambda *_: StepResult(name="check_profile", result=None, error="declined")  # noqa: E731
    out, _ = support.final_check(None, profile(values=[point("They value candor.", "P2")]), set(SOURCES), SOURCES, "", check,
                                 failed, "profile")
    assert "weren't compared with their posts" in check.warnings[0]
    assert out.values[0].text == "They value candor (posted in 2021)."


# --- the rules in code --------------------------------------------------------------------------

@pytest.mark.parametrize("text, ids, flagged", [
    ("They often praise teams.", ["P7", "P8"], True),
    ("They often praise teams.", ["P7", "P7", "P7"], True),
    ("They often praise teams.", ["P7", "P8", "P9"], False),
    ("They keep coming back to craft.", ["P7"], True),
    ("They keep a notebook.", ["P7"], False),
    ("They wrote \"I often fail\".", ["P7"], False),
    ("They praised one team.", ["P7"], False),
    ("They said they had always wanted a tool like it.", ["P7"], False),
    ("In 2026, they said they struggle with saying yes too often.", ["P7"], False),
    ("In 2023, they regularly credited others.", ["P7"], True),
    ("Their comments are often short.", ["P7"], True),
    ("They wrote one post. They also usually reply.", ["P7"], True),
])
def test_often_needs_several_posts(text, ids, flagged):
    assert support.too_often(text, ids) is flagged


def test_a_softened_claim_still_has_to_pass_the_rules():
    out, check, _ = checked(profile(values=[point("They love teams.", "P7")]),
                            c1=dict(verdict="soften", text="They often praise teams.", reason="Weaker."))
    assert out.values[0].source_ids == [] and "says it happens often" in check.dropped[-1]


def test_a_theme_they_come_back_to_needs_several_posts():
    out, _, _ = checked(profile(recurring_stories=[point("A story about a store.", "P7"), point("Craft.", "P7", "P8", "P9")]))
    assert [bool(p.source_ids) for p in out.recurring_stories] == [False, True]


@pytest.mark.parametrize("text, ids, expected", [
    ("They run a team.", ["P2"], "They run a team (posted in 2021)."),
    ("They run a team.", ["P1", "P3"], "They run a team (posted from 2020 to 2021)."),
    ("In 2021, they ran a team.", ["P2"], "In 2021, they ran a team."),
    ("They wrote about the 2008 crash.", ["P2"], "They wrote about the 2008 crash (posted in 2021)."),
    ("They run a team.", ["P1", "P7"], "They run a team."),
])
def test_old_claims_say_when(text, ids, expected):
    assert support.with_year(text, ids, SOURCES) == expected


def test_a_rule_may_say_always_and_records_whether_it_was_stated():
    world = WorldModel(their_rules=[WorldPoint(text="Always give a number.", source_ids=["P7"]),
                                    WorldPoint(text="Keep it short.", source_ids=["P8"])],
                       max_words=None, daily_reality=[], psychology=[], inbox_behavior=[])
    out, _, _ = checked(world, c2=dict(stated=True))
    assert [(p.source_ids, p.stated) for p in out.their_rules] == [(["P7"], False), (["P8"], True)]


def test_the_lead_and_the_bridge_are_checked():
    match = MatchResult(lead_angle=LeadAngle(angle="Lead with your numbers. They care about data.", source_ids=["P2"], basis="own"),
                        overlaps=[Overlap(their_side="They like data.", your_side="You ran one.", source_ids=["P7"], basis="own")],
                        gap=Gap(gap="None.", how_to_handle="Nothing."))
    out, _, _ = checked(match, c2=dict(verdict="drop", reason="No."))
    assert out.lead_angle.angle.endswith("(The posts behind this are from 2021 or earlier.)") and out.overlaps[0].source_ids == []


def test_the_critiques_first_look_keeps_only_the_sources_that_hold_up():
    item = CloseItem(text="Fine.", source_ids=["P9"])
    c = Critique.model_construct(subject_reaction="S.", opening_reaction="O.", first_look_source_ids=["P7", "P8"],
                                 verdict_reason="V.", verdict_source_ids=["P9"], flags=[], changes=[],
                                 close_read=CloseRead(**{k: item.model_copy() for k in CloseRead.model_fields}))
    out, _, _ = checked(c, c1=dict(verdict="drop", reason="No."), c2=dict(source_ids=["P8"]))
    assert out.first_look_source_ids == ["P8"] and out.opening_reaction == "O." and "removed" in out.subject_reaction


# --- the whole command ----------------------------------------------------------------------------

def test_a_run_reports_what_was_reworded_and_what_it_cost(fake_api, tmp_path):
    (tmp_path / "about_me.md").write_text("I built a tool.")
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    def edit(claims, result):
        if claims[0]["kind"] == "claim":
            result.checks[0] = result.checks[0].model_copy(update={"verdict": "soften", "text": "They said it once.", "reason": "Too strong."})
        return result
    fake_api.llm.support_edit = edit
    result = runner.invoke(app, ["run", "--linkedin", LI, "--goal", "A call", "--yes"])
    assert result.exit_code == 0, result.output
    d = next((tmp_path / "data/people/example-founder/runs").iterdir())
    report, run = (d / "report.md").read_text(), json.loads((d / "run.json").read_text())
    assert "They said it once." in report and "Reworded to say only what the posts say" in report
    assert {c["model"] for c in fake_api.llm.calls if c["output_type"] == "SupportResult"} == {"claude-sonnet-5-5"}
    assert "profile with claude-sonnet-5-5" in result.output
    assert run["final_check"]["cost_usd"] > 0 and run["final_check"]["errors"] == [] and run["check"]["softened"]
    assert "(inferred from their posts)" in report
    person = json.loads((d.parent.parent / "person.json").read_text())  # their own headline, not a reposted author's
    assert person["headline"] == "Runs a claims startup" and person["headline_at"]
    assert "Runs a claims startup" in next(c["user"] for c in fake_api.llm.calls if c["output_type"] == "Profile")
    assert "2023" in json.loads((d / "profile.json").read_text())["values"][0]["dates"]


# --- the check mustn't break the brief (YAS-26) -------------------------------------------------

class Twice(Checker):
    """Gives `first` on the first call and `second` when it's asked again."""

    def __init__(self, first, second):
        super().__init__(**first)
        self.second, self.users = second, []

    def call(self, *, user, **kw):
        self.users.append(user)
        reply = super().call(user=user, **kw)
        self.answers = self.second
        return reply


def twice(result, first, second):
    check, llm = ReportCheck(), Twice(first, second)
    out, step = support.final_check(llm, result, set(SOURCES), SOURCES, support.now_block(None), check, lambda *a: a[1](), "talking_points")
    return out, check, llm, step


ADVICE = "Your agent made $60K from 10 clients. That is the kind of result they collect."


def brief(text: str = ADVICE) -> MatchResult:
    return MatchResult(one_thing=BriefPoint(text=text, source_ids=["P7"], basis="own"), overlaps=[],
                       lead_angle=LeadAngle(angle="Lead with it.", source_ids=["P8"], basis="own"), gap=Gap(gap="g", how_to_handle="h"))


def test_a_skipped_claim_is_asked_about_once_more():
    out, check, llm, step = twice(profile(values=[point("One.", "P7"), point("Two.", "P8"), point("Three.", "P9")]),
                                  dict(c2=None), dict(c1=dict(verdict="soften", text="Two, once.", reason="Once.")))
    assert [(p.text, p.source_ids) for p in out.values] == [("One.", ["P7"]), ("Two, once.", ["P8"]), ("Three.", ["P9"])]
    assert len(llm.users) == 2 and '"claim": "One."' not in llm.users[1] and "You left this claim out." in llm.users[1]
    assert check.dropped == [] and step.input_tokens == 200  # both calls are paid for, and both are counted


def test_a_rewrite_that_loses_the_writers_facts_is_asked_for_again():
    bad = dict(verdict="soften", text="They run a project that collects results.", reason="The posts don't show $60K.")
    good = dict(verdict="soften", text="Your agent made $60K from 10 clients. They asked for results like that once.", reason="Once.")
    out, check, llm, _ = twice(brief(), dict(c1=bad), dict(c1=good))
    assert out.one_thing.text == good["text"] and out.one_thing.source_ids == ["P7"] and "Copy them exactly" in llm.users[1]
    out, check, _, _ = twice(brief(), dict(c1=bad), dict(c1=bad))
    assert out.one_thing.source_ids == [] and "keep it as advice" in check.dropped[0] and check.softened == []


def test_a_lead_the_check_skips_twice_doesnt_stay_in_the_report_unchecked():
    out, _, _, _ = twice(brief(), dict(c2=None), dict(c1=None))
    assert out.lead_angle.source_ids == [] and "No lead passed" in out.lead_angle.angle


@pytest.mark.parametrize("kind, before, after, ok", [
    ("rule", "Don't pitch hype.", "In October 2026, they wrote that there is too much hype.", False),
    ("rule", "Don't pitch hype.", "They dislike hype.", False),
    ("rule", "Always give a number.", "Give a number.", True),
    ("advice", ADVICE, ADVICE.replace("is the kind of result they collect", "is like results they asked for"), True),
    ("advice", ADVICE, "Your agent made money from 10 clients.", False),
    ("advice", "Lead with your survey. They cited 14% of roles.", "Lead with your survey. They cited a share of roles.", True),
    ("claim", "They value 3 things.", "They named two things.", True)])
def test_a_rewrite_keeps_advice_as_advice(kind, before, after, ok):
    assert (support.lost_its_form(support.Claim(BriefPoint(text=before, source_ids=["P7"]), "text", kind=kind), after) == "") is ok
