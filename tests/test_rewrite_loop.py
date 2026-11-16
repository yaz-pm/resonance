"""YAS-13 acceptance criteria: the critic rewrite loop. The writer applies the critic's top changes,
the critic reads the result again, at most twice. Uses the fakes in conftest.py; no real calls."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance import config
from resonance.cli import app
from resonance.models import Change, Draft, Flag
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
    runs = (tmp_path / "data/people/example-founder/runs").iterdir()
    return max(runs, key=lambda d: (d / "run.json").stat().st_mtime)


def full_run(fake_api, *args):
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    return runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, "--yes", *args])


def critic_types(fake_api) -> list[str]:
    return [c["output_type"] for c in fake_api.llm.calls if c["output_type"] in ("Critique", "Draft")]


def verdicts(*script):
    """A critique edit that gives the Nth full read the Nth (verdict, high_flags) in `script`."""
    state = {"n": 0}

    def edit(c):
        verdict, highs = script[min(state["n"], len(script) - 1)]
        state["n"] += 1
        c.verdict = verdict
        keep = [f for f in c.flags if f.severity != "High"]
        c.flags = keep + [Flag(kind="weak bridge", location="paragraph 1", severity="High", issue=f"High {i}.",
                               source_ids=c.flags[0].source_ids) for i in range(highs)]
        return c
    return edit


def section(report: str, title: str) -> str:
    return report.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]


# --- loop limits ---------------------------------------------------------------------------

def test_a_yes_still_gets_one_rewrite_then_stops(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"critique": verdicts(("Yes", 0))}
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    assert critic_types(fake_api) == ["Critique", "Draft", "Critique"]
    run = json.loads((last_run(tmp_path) / "run.json").read_text())
    assert run["critic"]["rewrites"] == 1 and run["critic"]["stop_reason"] == "yes with no High or Medium flags"


def test_no_changes_means_no_rewrite(fake_api, tmp_path, about_me):
    def no_changes(c):
        c.changes = []
        return verdicts(("Yes", 0))(c)
    fake_api.llm.critic_edit = {"critique": no_changes}
    full_run(fake_api)
    assert critic_types(fake_api) == ["Critique"]
    run = json.loads((last_run(tmp_path) / "run.json").read_text())
    assert run["critic"]["rewrites"] == 0 and run["critic"]["stop_reason"] == "no changes to apply"
    assert "_No rewrite: no changes to apply._" in (last_run(tmp_path) / "report.md").read_text()


def test_a_near_identical_rewrite_stops_without_another_read(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"rewrite": lambda d: d.model_copy(update={"body": "A short body for Proof of work."})}
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    assert critic_types(fake_api) == ["Critique", "Draft"]
    run = json.loads((last_run(tmp_path) / "run.json").read_text())
    assert run["critic"]["rewrites"] == 1
    assert run["critic"]["stop_reason"] == "rewrite 1 changed under 10% of words"
    assert run["critic"]["versions"][1]["verdict"] is None
    report = (last_run(tmp_path) / "report.md").read_text()
    assert "_Not read again: it changed too little from the previous version._" in report
    assert "only 0% of words changed, so it wasn't read again." in result.output


def test_never_yes_stops_at_two_rewrites_and_three_reads(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"critique": verdicts(("No", 1), ("Maybe", 1), ("Maybe", 1))}
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    assert critic_types(fake_api) == ["Critique", "Draft", "Critique", "Draft", "Critique"]
    run = json.loads((last_run(tmp_path) / "run.json").read_text())
    assert run["critic"]["rewrites"] == config.CRITIC_MAX_REWRITES == 2
    assert run["critic"]["stop_reason"] == "reached the 2-rewrite limit"
    assert [v["verdict"] for v in run["critic"]["versions"]] == ["No", "Maybe", "Maybe"]
    assert all(run["critic"]["calls"][k]["cost_usd"] > 0 for k in ("rewrite_1", "critique_2", "rewrite_2", "critique_3"))
    assert "Rewrite 1: Maybe, 1 High flags" in result.output and "Rewrite 2: Maybe" in result.output


def test_yes_after_the_first_rewrite_stops_there(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"critique": verdicts(("Maybe", 1), ("Yes", 0))}
    full_run(fake_api)
    assert critic_types(fake_api) == ["Critique", "Draft", "Critique"]
    run = json.loads((last_run(tmp_path) / "run.json").read_text())
    assert run["critic"]["stop_reason"] == "yes with no High or Medium flags" and run["critic"]["best_version"] == 1


# --- what the writer gets and keeps ----------------------------------------------------------

def test_the_writer_gets_only_the_top_changes(fake_api, tmp_path, about_me):
    def five_changes(c):
        ids = c.changes[0].source_ids
        c.changes = [Change(current=w, why=f"Reason {i}.", rewrite=f"Better {i} wording here now", source_ids=ids)
                     for i, w in enumerate(["A short", "body", "for", "Proof", "of work"], 1)]
        return c
    fake_api.llm.critic_edit = {"critique": five_changes}
    full_run(fake_api)
    rewrite_prompt = next(c["user"] for c in fake_api.llm.calls if c["output_type"] == "Draft")
    changes = rewrite_prompt.split("<changes_to_apply>", 1)[1]
    assert changes.count("Current:") == config.REWRITE_TOP_CHANGES == 3
    assert "Reason 3." in changes and "Reason 4." not in changes and "Reason 5." not in changes
    first = next(c for c in fake_api.llm.calls if c["output_type"] == "Draft")
    assert first["model"] == config.SYNTH_MODEL and ABOUT in first["user"]
    assert "at most 100 words" in first["user"] and '<message strategy="Proof of work">' in first["user"]


def test_rewrites_keep_the_strategy_and_long_ones_are_cut(fake_api, tmp_path, about_me):
    long_body = " ".join(["word"] * 160)
    fake_api.llm.critic_edit = {"rewrite": lambda d: Draft(strategy="Something else", subject=d.subject, body=long_body)}
    full_run(fake_api)
    d = last_run(tmp_path)
    saved = json.loads((d / "critique.json").read_text())
    assert all(v["draft"]["strategy"] == "Proof of work" for v in saved["versions"])
    warnings = json.loads((d / "run.json").read_text())["check"]["warnings"]
    assert any("Rewrite 1 came back as strategy 'Something else'" in w for w in warnings)
    assert any("Rewrite 1 came back at 160 words, over the 100-word limit, and was cut to 95." in w for w in warnings)
    assert all(len(v["draft"]["body"].split()) <= 100 for v in saved["versions"])


def test_confirm_first_changes_are_applied_and_highlighted(fake_api, tmp_path, about_me):
    def confirm(c):
        c.changes[0].needs_confirmation = True
        return c
    fake_api.llm.critic_edit = {"critique": confirm}
    full_run(fake_api)
    report = (last_run(tmp_path) / "report.md").read_text()
    rewrite1 = report.split("#### Rewrite 1", 1)[1].split("#### Rewrite 2", 1)[0]
    assert "**Check before sending.**" in rewrite1
    assert '- "Version 1 says something much sharper here."' in rewrite1  # applied, and found in the rewrite
    assert "Version 1 says something much sharper here." in rewrite1.split("**Check before sending.**")[0]
    run = json.loads((last_run(tmp_path) / "run.json").read_text())
    assert run["critic"]["versions"][1]["confirm_first"] == 1


# --- the report ------------------------------------------------------------------------------

def test_every_version_is_shown_with_the_best_marked(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"critique": verdicts(("No", 1), ("Maybe", 0), ("Maybe", 2))}
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    crit = section((last_run(tmp_path) / "report.md").read_text(), "Critique")
    assert "### Rewrites" in crit
    rows = [l for l in crit.splitlines() if l.startswith(("| Original", "| Rewrite"))]
    assert len(rows) == 3
    assert rows[1].startswith("| Rewrite 1 ← best | Maybe | 0 |")
    assert "**Best version: Rewrite 1.**" in crit
    assert "#### Rewrite 1" in crit and "#### Rewrite 2" in crit
    assert crit.count("**Verdict: ") == 3  # the original's read plus one per rewrite
    assert "Best version: rewrite 1." in result.output


def test_ties_go_to_the_earlier_version(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"critique": verdicts(("Maybe", 1), ("Maybe", 1), ("Maybe", 1))}
    full_run(fake_api)
    run = json.loads((last_run(tmp_path) / "run.json").read_text())
    assert run["critic"]["best_version"] == 0


def test_a_failed_rewrite_keeps_earlier_versions_and_exits_non_zero(fake_api, tmp_path, about_me):
    fake_api.llm.fail_steps = {"rewrite_2"}
    fake_api.llm.critic_edit = {"critique": verdicts(("No", 1), ("Maybe", 1))}
    result = full_run(fake_api)
    assert result.exit_code == 1
    d = last_run(tmp_path)
    run = json.loads((d / "run.json").read_text())
    assert run["critic"]["error"].startswith("rewrite 2:") and run["critic"]["rewrites"] == 1
    report = (d / "report.md").read_text()
    assert "#### Rewrite 1" in report and "**The critic stopped early:** rewrite 2:" in report


def test_no_critic_still_means_no_rewrites(fake_api, tmp_path, about_me):
    full_run(fake_api, "--no-critic")
    assert critic_types(fake_api) == []
