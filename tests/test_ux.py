"""YAS-30: running the tool from a new person to a critique, without paying twice or hunting for files."""

from __future__ import annotations

import json
import re
from datetime import date

import pytest
from typer.testing import CliRunner

from resonance import cli
from resonance.cli import app
from resonance.deadlines import named_anywhere
from resonance.models import BriefCheck, Source
from tests.conftest import li_activity

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"
GOAL = "I want a call"
MESSAGE = "Subject: Claims triage\n\nHi Example, I built a claims-triage tool that cut review time by 40%. Could we talk?"


@pytest.fixture
def setup(fake_api, tmp_path, monkeypatch):
    (tmp_path / "about_me.md").write_text("I built a claims-triage tool that cut review time by 40%.")
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    monkeypatch.setattr(cli, "read_clipboard", lambda: MESSAGE)
    return fake_api


def go(*args, input=None):
    return runner.invoke(app, list(args), input=input)


def runs(tmp_path):
    return sorted((tmp_path / "data/people/example-founder/runs").iterdir())


def page_data(path):
    return json.loads(re.search(r"window\.RESONANCE = (.*);</script>", path.read_text()).group(1))


# --- the profile URL is enough --------------------------------------------------------------

def test_a_url_alone_asks_for_the_goal_before_spending_anything(setup, tmp_path):
    result = go(LI, input=f"{GOAL}\nn\n")
    assert result.exit_code == 0, result.output
    assert result.output.index("Goal") < result.output.index("About to fetch")
    assert setup.requests == [] and setup.llm.calls == []


def test_a_url_and_a_goal_make_a_report(setup, tmp_path):
    result = go(LI, input=f"{GOAL}\ny\ny\n")
    assert result.exit_code == 0, result.output
    run = runs(tmp_path)[0]
    assert json.loads((run / "run.json").read_text())["goal"] == GOAL
    assert result.output.rstrip().endswith("resonance critique example-founder")
    assert f"Report: {run / 'report.html'}" in result.output


@pytest.mark.parametrize("who", [LI, "example-founder", "Example Founder", "example f"])
def test_match_and_critique_take_a_url_handle_or_name(setup, tmp_path, who):
    go(LI, "--goal", GOAL, "--yes")
    for args in (["match", who, "--goal", GOAL, "--yes"], ["critique", who, "--yes"]):
        result = go(*args)
        assert result.exit_code == 0, result.output
    assert len(list((tmp_path / "data/people").iterdir())) == 1


def test_an_unknown_person_lists_who_is_saved(setup, tmp_path):
    go(LI, "--goal", GOAL, "--yes")
    result = go("critique", "nobody", "--yes")
    assert result.exit_code == 1 and "Saved people: example-founder" in result.output


def test_forget_needs_an_exact_match(setup, tmp_path):
    go(LI, "--goal", GOAL, "--yes")
    assert "Nothing saved for 'example'" in go("forget", "Example", "--yes").output
    assert "Deleted" in go("forget", LI, "--yes").output


# --- the goal and paying twice ----------------------------------------------------------------

def test_the_last_goal_is_offered_and_can_be_replaced(setup, tmp_path):
    go(LI, "--goal", GOAL, "--yes")
    result = go("match", LI, input="\nn\n")
    assert f"[{GOAL}]" in result.output
    go("match", LI, input="\ny\n")
    assert json.loads((runs(tmp_path)[-1] / "run.json").read_text())["goal"] == GOAL
    go("match", LI, input="Something new\ny\n")
    assert json.loads((runs(tmp_path)[-1] / "run.json").read_text())["goal"] == "Something new"


def test_a_profile_without_a_brief_ends_with_the_cheap_way_to_get_one(setup, tmp_path):
    result = go(LI, "--yes")
    assert result.exit_code == 0, result.output
    assert 'resonance match example-founder --goal "..."' in result.output.splitlines()[-1]
    assert "no --goal was given" in page_data(runs(tmp_path)[0] / "report.html")["no_brief"]


def test_a_second_run_says_a_new_brief_is_cheaper(setup, tmp_path):
    first = go(LI, "--goal", GOAL, "--yes")
    assert "You already have a profile" not in first.output
    again = go(LI, "--goal", GOAL, input="n\n")
    assert re.search(r"You already have a profile from \d{4}-\d\d-\d\d.*`resonance match example-founder` costs about \$0\.\d\d",
                     again.output)
    assert "You already have a profile" not in go(LI, "--goal", GOAL, "--refresh", input="n\n").output


# --- the message on the clipboard -------------------------------------------------------------

def test_critique_reads_the_message_you_copied(setup, tmp_path):
    go(LI, "--goal", GOAL, "--yes")
    result = go("critique", LI, input="y\n")
    assert result.exit_code == 0, result.output
    assert 'From your clipboard: "Claims triage"' in result.output
    assert result.output.index("From your clipboard") < result.output.index("Go ahead?")
    assert (runs(tmp_path)[-1] / "draft.md").read_text() == MESSAGE


def test_a_clipboard_without_a_message_is_never_shown_or_sent(setup, monkeypatch):
    go(LI, "--goal", GOAL, "--yes")
    setup.llm.calls.clear()
    monkeypatch.setattr(cli, "read_clipboard", lambda: "hunter2-secret")
    result = go("critique", LI, "--yes")
    assert result.exit_code == 1 and "doesn't hold a message" in result.output
    assert "hunter2" not in result.output and setup.llm.calls == []


# --- the home screen and the folder -------------------------------------------------------------

def test_home_shows_saved_people_and_what_to_do_next(setup, tmp_path):
    assert "No one saved yet" in go().output
    go(LI, "--goal", GOAL, "--yes")
    go("critique", LI, "--yes")
    out = go().output
    report, critique = runs(tmp_path)
    assert "Example Founder (example-founder)" in out
    assert str(report / "report.html") in out and str(critique / "critique.html") in out
    assert "resonance critique example-founder" in out


def test_another_folder_gives_a_clear_error_before_anything_happens(setup, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.delenv("RESONANCE_DATA_DIR")
    for args in ([], [LI, "--yes"], ["critique", LI, "--yes"], ["match", LI, "--yes"], ["forget", LI, "--yes"]):
        result = go(*args)
        assert result.exit_code == 1 and f"cd {cli.PROJECT}" in result.output
    assert list(elsewhere.iterdir()) == [] and setup.requests == []


# --- the web page -----------------------------------------------------------------------------

def test_the_page_holds_the_whole_report_and_text_cannot_break_out(setup, tmp_path):
    setup.linkedin[0]["text"] = "Fix it </script><script>alert(1)</script> now"
    go(LI, "--goal", GOAL, "--yes")
    path = runs(tmp_path)[0] / "report.html"
    data = page_data(path)
    assert "alert(1)</script>" not in path.read_text()
    assert data["points"]["gap"] and data["points"]["lead_angle"] and data["goal"] == GOAL
    assert any("</script>" in s["text"] for s in data["sources"].values())
    assert set(data["sources"]) >= set(data["points"]["lead_angle"]["source_ids"])


def test_the_page_opens_only_in_a_real_terminal(setup, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(cli, "open_page", opened.append)
    go(LI, "--goal", GOAL, "--yes")
    assert opened == []
    monkeypatch.setattr(cli, "sys", type("S", (), {"stdout": type("T", (), {"isatty": staticmethod(lambda: True)})}))
    go("match", LI, "--goal", GOAL, "--yes")
    go("critique", LI, "--yes", "--no-open")
    assert opened == [runs(tmp_path)[1] / "report.html"]


# --- the critique and the brief -----------------------------------------------------------------

def test_the_critique_says_how_the_message_compares_with_the_brief(setup, tmp_path):
    go(LI, "--goal", GOAL, "--yes")
    setup.llm.critic_edit["critique"] = lambda c: c.model_copy(update={"brief_check": BriefCheck(
        followed="partly", disagrees=True, text="It tells the story but leaves out the tie.", source_ids=c.verdict_source_ids)})
    result = go("critique", LI, "--yes")
    assert result.exit_code == 0, result.output
    run = runs(tmp_path)[-1]
    assert "**Compared with the brief:** You partly followed it, and the critic disagrees with it. It tells the story" in (run / "critique.md").read_text()
    data = page_data(run / "critique.html")
    assert data["tab"] == "critique" and data["points"]["lead_angle"]
    assert [g["title"] for g in data["message"]["groups"]][1] == "Compared with the brief"


def test_a_suggestion_naming_something_over_is_flagged_even_if_it_cites_another_post():
    def post(i, text):
        return Source(id=i, platform="linkedin", platform_id=i, kind="post", url=None, published_at="2026-10-01T00:00:00+00:00",
                      text=text, metrics={}, title=None)
    sources = {"P1": post("P1", "We want your entries for Hype(less) and a mini Grant. Submit by October 30."), "P2": post("P2", "Other.")}
    today = date(2026, 12, 29)
    assert named_anywhere("For Hype(less): a working workflow", sources, today) == "The deadline in P1 passed on 2026-10-30."
    assert named_anywhere("At Gemini I built a grantmaking tool", sources, today) == ""  # only whole words count
    assert named_anywhere("For Hype(less)", sources, date(2026, 10, 15)) == ""
    common = sources | {f"P{n}": post(f"P{n}", "We love Hype(less) here.") for n in range(3, 7)}
    assert named_anywhere("For Hype(less)", common, today) == ""  # a name many posts use isn't enough


def test_runs_started_together_get_their_own_folders(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from resonance.store import PersonStore
    with ThreadPoolExecutor(8) as pool:
        made = list(pool.map(lambda _: PersonStore(tmp_path, "x").new_run_dir(), range(16)))
    assert len(set(made)) == 16
