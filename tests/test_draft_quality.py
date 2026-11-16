"""YAS-16: the fixes for the draft-quality regression (owner's decisions of 2026-11-15).
Uses the fakes in conftest.py; no real calls."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance.cli import app
from resonance.extract import load_prompt
from resonance.models import Change, Flag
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


# --- 1. every draft makes the full case; 4. no confessions ------------------------------------

def test_the_drafts_prompt_asks_every_draft_for_the_full_case_and_no_confessions():
    text = load_prompt("match_system.txt")
    assert "Every draft makes the full case" in text and "the proof" in text and "the bridge" in text
    assert "Don't spread the proof across one draft and the bridge across another." in text
    assert "Don't confess weaknesses." in text and "Each draft must read differently" not in text
    assert "it doesn't go in the drafts" in text  # the gap analysis stays in the Match section
    rewrite = load_prompt("rewrite_system.txt")
    assert "Keep the case intact" in rewrite and "Don't add confessions of weakness" in rewrite


# --- 2. the owner picks the version (2026-11-16); the critic no longer scores versions ------------

def test_the_critic_no_longer_picks_a_best_version(fake_api, tmp_path, about_me):
    result = full_run(fake_api)
    d = last_run(tmp_path)
    run = json.loads((d / "run.json").read_text())
    assert "best_version" not in run["critic"] and "best_version" not in json.loads((d / "critique.json").read_text())
    report = (d / "report.md").read_text()
    assert "best" not in report.lower().replace("strongest", "")
    assert "**You pick which version to send.**" in report
    assert "you pick which to send" in result.output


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


# --- owner's decisions of 2026-11-16 -----------------------------------------------------------

def test_the_critic_flags_confessions_and_reads_first_line_rules_by_paragraph():
    text = load_prompt("critique_system.txt")
    assert 'flag "confessed weakness", at least Medium' in text
    assert "Don't count it as honesty in the writer's favour." in text
    assert "is met when the main point lands in the first paragraph" in text


def _with_flags(*flags):
    def edit(c):
        ids = c.flags[0].source_ids
        c.verdict = "Yes"
        c.flags = [Flag(kind=k, location="paragraph 2", severity=sev, issue=f"{k}.", source_ids=ids if cite else [])
                   for k, sev, cite in flags]
        return c
    return edit


@pytest.mark.parametrize("given,kept", [("Low", "Medium"), ("Medium", "Medium"), ("High", "High")])
def test_a_confession_is_at_least_medium_and_needs_no_citation(fake_api, tmp_path, about_me, given, kept):
    fake_api.llm.critic_edit = {"critique": _with_flags(("confessed weakness", given, False),
                                                        ("weak bridge", "Low", True))}
    full_run(fake_api)
    flags = json.loads((last_run(tmp_path) / "critique.json").read_text())["versions"][0]["critique"]["flags"]
    assert {f["kind"]: f["severity"] for f in flags} == {"confessed weakness": kept, "weak bridge": "Low"}
    assert flags[0]["about_wording"] and flags[0]["source_ids"] == []
