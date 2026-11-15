"""YAS-16: the fixes for the draft-quality regression (owner's decisions of 2026-11-15).
Uses the fakes in conftest.py; no real calls."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance.cli import app
from resonance.critic import Version
from resonance.extract import load_prompt
from resonance.models import Change, Critique, Draft, Flag
from tests.conftest import li_activity

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"
GOAL = "I want an interview for the Future AI Founder role"
ABOUT = "I built a claims-triage tool that cut review time by 40%. I like owning messy operations."


@pytest.fixture
def about_me(tmp_path):
    path = tmp_path / "about_me.md"
    path.write_text(ABOUT)
    return path


def last_run(tmp_path: Path) -> Path:
    return max((tmp_path / "data/people/example-founder/runs").iterdir(), key=lambda d: (d / "run.json").stat().st_mtime)


def full_run(fake_api):
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    return runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, "--yes"])


def critique(verdict: str, *severities: str) -> Critique:
    return Critique(subject_reaction="s", opening_reaction="o", vibe="human", red_flags=[], survived_gut=True,
                    verdict=verdict, verdict_reason="r", likely_action="reply", changes=[],
                    flags=[Flag(kind="credibility gap", location="p1", severity=s, issue="i", source_ids=["P1"])
                           for s in severities])


def version(c: Critique) -> Version:
    return Version(draft=Draft(strategy="s", subject="x", body="y"), critique=c)


# --- 1. every draft makes the full case; 4. no confessions ------------------------------------

def test_the_drafts_prompt_asks_every_draft_for_the_full_case_and_no_confessions():
    text = load_prompt("match_system.txt")
    assert "Every draft makes the full case" in text and "the proof" in text and "the bridge" in text
    assert "Don't spread the proof across one draft and the bridge across another." in text
    assert "Don't confess weaknesses." in text and "Each draft must read differently" not in text
    assert "it doesn't go in the drafts" in text  # the gap analysis stays in the Match section
    rewrite = load_prompt("rewrite_system.txt")
    assert "Keep the case intact" in rewrite and "Don't add confessions of weakness" in rewrite


# --- 2. scoring ignores Low flags ---------------------------------------------------------------

def test_low_flags_no_longer_decide_the_best_version():
    thin = version(critique("Yes", "Low"))
    fuller = version(critique("Yes", "Low", "Low", "Low"))  # the CityStream case: more nitpicks, nothing real
    assert thin.score() == fuller.score()  # a tie, so the earlier version wins only on equal real problems
    assert version(critique("Yes", "Medium")).score() > version(critique("Yes", "Low", "Low")).score()
    assert version(critique("Maybe")).score() > version(critique("Yes", "Medium")).score()


def test_a_fuller_rewrite_with_more_low_flags_is_not_beaten(fake_api, tmp_path, about_me):
    state = {"n": 0}

    def edit(c):
        state["n"] += 1
        ids = c.flags[0].source_ids
        c.verdict = "Maybe" if state["n"] == 1 else "Yes"
        lows = 1 if state["n"] == 1 else 3
        c.flags = [Flag(kind="credibility gap", location="p1", severity="Medium" if state["n"] == 1 else "Low",
                        issue="m", source_ids=ids)] + [
                  Flag(kind="credibility gap", location="p2", severity="Low", issue=f"l{i}", source_ids=ids)
                  for i in range(lows)]
        return c
    fake_api.llm.critic_edit = {"critique": edit}
    full_run(fake_api)
    run = json.loads((last_run(tmp_path) / "run.json").read_text())
    assert run["critic"]["best_version"] == 1


# --- 3. strictness -------------------------------------------------------------------------------

def test_the_critic_is_told_a_missing_bridge_is_high():
    text = load_prompt("critique_system.txt")
    assert 'If it doesn\'t make that connection, flag "weak bridge" as High.' in text


def test_a_yes_with_a_medium_flag_keeps_the_loop_going(fake_api, tmp_path, about_me):
    def edit(c):
        c.verdict = "Yes"
        c.flags = [Flag(kind="weak bridge", location="p2", severity="Medium", issue="Partial.",
                        source_ids=c.flags[0].source_ids)]
        return c
    fake_api.llm.critic_edit = {"critique": edit}
    full_run(fake_api)
    run = json.loads((last_run(tmp_path) / "run.json").read_text())
    assert run["critic"]["rewrites"] == 2 and run["critic"]["stop_reason"] == "reached the 2-rewrite limit"


# --- 5. wording flags ---------------------------------------------------------------------------

def test_uncited_wording_flags_and_changes_are_kept_and_labelled(fake_api, tmp_path, about_me):
    def edit(c):
        c.flags.append(Flag(kind="unclear wording", location="subject", severity="Medium",
                            issue="'Built and sold' reads like an acquisition.", source_ids=[]))
        c.flags.append(Flag(kind="credibility gap", location="p1", severity="Low", issue="Uncited claim about me.",
                            source_ids=[]))
        c.changes.append(Change(current="A short body", why="Ambiguous.", rewrite="A clearer body",
                                about_wording=True, source_ids=[]))
        c.changes.append(Change(current="A short body", why="Uncited reason about me.", rewrite="z", source_ids=[]))
        return c
    fake_api.llm.critic_edit = {"critique": edit}
    full_run(fake_api)
    d = last_run(tmp_path)
    report = (d / "report.md").read_text()
    assert "'Built and sold' reads like an acquisition. _(about the wording)_" in report
    assert "Ambiguous. _(about the wording)_" in report
    removed = json.loads((d / "run.json").read_text())["check"]["removed"]
    assert "flag (credibility gap): Uncited claim about me." in removed  # claims about the person still need a cite
    assert "change: A short body" in removed
