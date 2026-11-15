"""YAS-10 acceptance criteria: the persona critic (world model, gut pass, one full read).
Uses the fake Social Fetch and fake Claude in conftest.py, so no real calls are made."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance import config
from resonance.cli import app
from resonance.extract import load_prompt
from resonance.models import Change, Flag, WorldPoint
from tests.conftest import li_activity

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"
GOAL = "I want an interview for the Future AI Founder role"
NEW_GOAL = "I want to swap notes on running ops with AI agents"
ABOUT = "I built a claims-triage tool that cut review time by 40%. I like owning messy operations."


@pytest.fixture
def about_me(tmp_path):
    path = tmp_path / "about_me.md"
    path.write_text(ABOUT)
    return path


def person_dir(tmp_path: Path) -> Path:
    return tmp_path / "data/people/example-founder"


def runs(tmp_path: Path) -> list[Path]:
    return sorted((person_dir(tmp_path) / "runs").iterdir(), key=lambda d: (d / "run.json").stat().st_mtime)


def full_run(fake_api, *args, input=None):
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    extra = () if input is not None else ("--yes",)
    return runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, *extra, *args], input=input)


def draft(*args):
    return runner.invoke(app, ["draft", "example-founder", "--goal", NEW_GOAL, "--yes", *args])


def section(report: str, title: str) -> str:
    return report.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]


def calls(fake_api) -> list[str]:
    return [c["output_type"] for c in fake_api.llm.calls]


# --- the whole critic ----------------------------------------------------------------------

def test_run_writes_a_full_critique_section_and_files(fake_api, tmp_path, about_me):
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    d = runs(tmp_path)[-1]
    report = (d / "report.md").read_text()
    assert report.index("\n## Drafts\n") < report.index("\n## Critique\n") < report.index("\n## Sources\n")
    crit = section(report, "Critique")
    for part in ("### Their world", "**Daily reality**", "**How they decide**", "**Their inbox**",
                 "### First two seconds", "### Full read: Draft 2 (Proof of work)", "**Verdict: Maybe**",
                 "**Flags**", "| weak bridge | paragraph 1 | High |", "**Ranked changes**", "**Now:**"):
        assert part in crit, part
    assert crit.count("\n| 1. ") + crit.count("\n| 2. ") + crit.count("\n| 3. ") == 3  # one gut row per draft
    assert "← picked" in crit and "_(unknown: inferred from role)_" in crit
    # High flags come first in the table
    assert crit.index("| High |") < crit.index("| Low |")

    # files: shared world model, a copy in the run, the critique, and the checked quotes
    shared = person_dir(tmp_path) / "world_models" / f"{d.name}.json"
    assert shared.is_file() and (d / "world_model.json").read_text() == shared.read_text()
    saved = json.loads((d / "critique.json").read_text())
    assert saved["picked"] == 2 and saved["world_model"] == "built" and saved["critique"]["verdict"] == "Maybe"
    assert json.loads((d / "quotes.json").read_text())

    run = json.loads((d / "run.json").read_text())
    assert run["critic"]["picked"] == 2 and run["critic"]["verdict"] == "Maybe" and run["critic"]["high_flags"] == 1
    assert run["critic"]["world_model"] == "built" and run["critic"]["cost_usd"] > 0
    assert all(run["critic"]["calls"][s]["cost_usd"] > 0 for s in ("world_model", "gut_pass", "critique"))
    assert "Gut pass: picked Draft 2 (Proof of work)." in result.output
    assert "Critique: Maybe, 2 flags (1 High), 1 changes." in result.output
    assert run["check"]["failures"] == 0


def test_critic_calls_use_opus_and_see_the_right_inputs(fake_api, tmp_path, about_me):
    full_run(fake_api)
    by_type = {c["output_type"]: c for c in fake_api.llm.calls}
    for t in ("WorldModel", "GutPass", "Critique"):
        assert by_type[t]["model"] == "claude-opus-5-5"
    assert "<profile>" in by_type["WorldModel"]["user"] and ABOUT not in by_type["WorldModel"]["user"]
    assert by_type["GutPass"]["user"].count("<message strategy=") == 3 and ABOUT not in by_type["GutPass"]["user"]
    crit = by_type["Critique"]
    assert ABOUT in crit["user"] and "Subject for Proof of work" in crit["user"]
    assert "- weak bridge" in crit["user"] and f"at most {config.CRITIC_MAX_CHANGES}" in crit["system"]
    # the match analysis is never shown to the critic
    for c in (by_type["WorldModel"], by_type["GutPass"], crit):
        assert "Something true from the about-me file." not in c["user"]


def test_world_model_is_built_once_and_reused_by_drafts(fake_api, tmp_path, about_me):
    full_run(fake_api)
    first = runs(tmp_path)[-1]
    fake_api.llm.calls.clear()
    result = draft()
    assert result.exit_code == 0, result.output
    assert "WorldModel" not in calls(fake_api)
    assert "world model reused" in result.output
    new = runs(tmp_path)[-1]
    assert (new / "world_model.json").read_text() == (first / "world_model.json").read_text()
    assert json.loads((new / "run.json").read_text())["critic"]["world_model"] == "reused"
    assert "### Their world (reused)" in (new / "report.md").read_text()

    # a draft of a draft still traces back to the run that wrote the profile
    fake_api.llm.calls.clear()
    result = draft()
    assert result.exit_code == 0, result.output
    assert "WorldModel" not in calls(fake_api)
    assert json.loads((runs(tmp_path)[-1] / "run.json").read_text())["profile_from"] == first.name


# --- grounding -----------------------------------------------------------------------------

def test_uncited_world_points_are_removed_and_inferred_ones_kept(fake_api, tmp_path, about_me):
    def edit(w):
        w.psychology.append(WorldPoint(text="Loves long emails.", source_ids=["P999"]))
        w.psychology.append(WorldPoint(text="Hates cold calls.", source_ids=[]))
        return w
    fake_api.llm.critic_edit = {"world_model": edit}
    full_run(fake_api)
    d = runs(tmp_path)[-1]
    crit = section((d / "report.md").read_text(), "Critique")
    assert "Loves long emails." not in crit and "Hates cold calls." not in crit
    assert "Skims stranger emails fast. _(unknown: inferred from role)_" in crit
    check = json.loads((d / "run.json").read_text())["check"]
    assert "world model psychology: Loves long emails." in check["removed"]
    assert any("P999" in x and "no such source" in x for x in check["dropped"])
    assert "Loves long emails." not in (d / "world_model.json").read_text()


def test_flags_and_changes_need_a_citation_and_changes_must_quote_the_draft(fake_api, tmp_path, about_me):
    def edit(c):
        c.flags.append(Flag(kind="credibility gap", location="subject", severity="High", issue="Uncited flag.",
                            source_ids=["P999"]))
        c.changes.append(Change(current="text that is not in the draft at all", why="x", rewrite="y",
                                source_ids=c.changes[0].source_ids))
        c.changes.append(Change(current=c.changes[0].current, why="Uncited change.", rewrite="z", source_ids=[]))
        return c
    fake_api.llm.critic_edit = {"critique": edit}
    full_run(fake_api)
    d = runs(tmp_path)[-1]
    crit = section((d / "report.md").read_text(), "Critique")
    assert "Uncited flag." not in crit and "Uncited change." not in crit
    assert "text that is not in the draft at all" not in crit
    removed = json.loads((d / "run.json").read_text())["check"]["removed"]
    assert "flag (credibility gap): Uncited flag." in removed
    assert "change (its text isn't in the draft): text that is not in the draft at all" in removed
    saved = json.loads((d / "critique.json").read_text())["critique"]
    assert len(saved["changes"]) == 1 and len(saved["flags"]) == 2


def test_a_change_to_the_subject_may_keep_its_label(fake_api, tmp_path, about_me):
    def edit(c):
        c.changes.append(Change(current="Subject: Subject for Proof of work", why="Vague subject.",
                                rewrite="Sharper subject", source_ids=c.changes[0].source_ids))
        return c
    fake_api.llm.critic_edit = {"critique": edit}
    full_run(fake_api)
    d = runs(tmp_path)[-1]
    assert "Vague subject." in section((d / "report.md").read_text(), "Critique")
    assert json.loads((d / "run.json").read_text())["check"]["removed"] == []


def test_gut_reactions_without_a_citation_are_kept_and_marked(fake_api, tmp_path, about_me):
    def edit(g):
        g.reads[0].source_ids = ["P999"]
        return g
    fake_api.llm.critic_edit = {"gut_pass": edit}
    full_run(fake_api)
    report = (runs(tmp_path)[-1] / "report.md").read_text()
    row = next(line for line in report.splitlines() if line.startswith("| 1. Shared belief"))
    assert "_(no citation)_" in row and "The opening is plain." in row


def test_ids_written_inside_critic_text_are_stripped(fake_api, tmp_path, about_me):
    def edit(c):
        c.verdict_reason = "Close [P1, P2], but thin."
        return c
    fake_api.llm.critic_edit = {"critique": edit}
    full_run(fake_api)
    report = (runs(tmp_path)[-1] / "report.md").read_text()
    assert "Close, but thin." in report and "[P1, P2], but" not in report


# --- picking -------------------------------------------------------------------------------

def test_when_no_draft_survives_the_least_bad_one_is_still_read(fake_api, tmp_path, about_me):
    def edit(g):
        for r in g.reads:
            r.survives = "no"
        g.pick = "Direct and brief"
        return g
    fake_api.llm.critic_edit = {"gut_pass": edit}
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    report = (runs(tmp_path)[-1] / "report.md").read_text()
    assert "None of the drafts survived the first two seconds." in report
    assert "### Full read: Draft 3 (Direct and brief)" in report
    assert "Critique" in calls(fake_api)


def test_an_unknown_pick_falls_back_with_a_warning(fake_api, tmp_path, about_me):
    def edit(g):
        g.pick = "Not a strategy"
        return g
    fake_api.llm.critic_edit = {"gut_pass": edit}
    full_run(fake_api)
    d = runs(tmp_path)[-1]
    assert "### Full read: Draft 2 (Proof of work)" in (d / "report.md").read_text()  # the one marked "yes"
    assert any("Not a strategy" in w for w in json.loads((d / "run.json").read_text())["check"]["warnings"])


# --- skipping, failing and the estimate -------------------------------------------------------

def test_no_critic_gives_v1_behaviour(fake_api, tmp_path, about_me):
    result = full_run(fake_api, "--no-critic")
    assert result.exit_code == 0, result.output
    assert not set(calls(fake_api)) & {"WorldModel", "GutPass", "Critique"}
    assert "Persona critic" not in result.output
    d = runs(tmp_path)[-1]
    run = json.loads((d / "run.json").read_text())
    assert run["critic"] == "skipped (--no-critic)"
    assert "Skipped: --no-critic was given" in section((d / "report.md").read_text(), "Critique")
    assert not (d / "critique.json").exists() and not (person_dir(tmp_path) / "world_models").exists()

    fake_api.llm.calls.clear()
    result = draft("--no-critic")
    assert result.exit_code == 0, result.output
    assert calls(fake_api) == ["MatchResult"] and "Persona critic" not in result.output


def test_the_estimate_includes_the_critic(fake_api, tmp_path, about_me):
    runner.invoke(app, ["run", "--linkedin", LI, "--yes", "--no-critic"])  # fetch first, no goal
    fake_api.llm.calls.clear()
    result = full_run(fake_api, input="n\n")
    assert ("Persona critic (claude-opus-5-5): world model, gut pass, a full read and up to 2 rewrites. About $"
            in result.output)
    assert fake_api.llm.calls == []


def test_a_critic_failure_keeps_the_drafts_and_exits_non_zero(fake_api, tmp_path, about_me):
    fake_api.llm.fail_steps = {"critique"}
    result = full_run(fake_api)
    assert result.exit_code == 1
    d = runs(tmp_path)[-1]
    report = (d / "report.md").read_text()
    assert "### Draft 1:" in report and "### First two seconds" in report
    assert "**The critic stopped early:** critique:" in report
    assert (d / "match.json").exists()
    run = json.loads((d / "run.json").read_text())
    assert run["critic"]["error"].startswith("critique:") and "verdict" not in run["critic"]


def test_a_world_model_failure_writes_no_world_model(fake_api, tmp_path, about_me):
    fake_api.llm.fail_steps = {"world_model"}
    result = full_run(fake_api)
    assert result.exit_code == 1
    assert not (person_dir(tmp_path) / "world_models").exists()
    assert "**The critic stopped early:** world model:" in (runs(tmp_path)[-1] / "report.md").read_text()


# --- quotes and forget ----------------------------------------------------------------------

def test_a_draft_from_an_old_run_without_quotes_shows_opening_words(fake_api, tmp_path, about_me):
    full_run(fake_api, "--no-critic")
    (runs(tmp_path)[-1] / "quotes.json").unlink()
    result = draft("--no-critic")
    assert result.exit_code == 0, result.output
    assert "opening words of the post" in (runs(tmp_path)[-1] / "report.md").read_text()


def test_forget_removes_world_models_and_critiques(fake_api, tmp_path, about_me):
    full_run(fake_api)
    draft()
    assert (person_dir(tmp_path) / "world_models").exists()
    assert runner.invoke(app, ["forget", "example-founder", "--yes"]).exit_code == 0
    assert not person_dir(tmp_path).exists()


def test_critic_prompts_are_domain_neutral():
    for name in ("world_model_system.txt", "world_model_user.txt", "gut_system.txt", "gut_user.txt",
                 "critique_system.txt", "critique_user.txt", "rewrite_system.txt", "rewrite_user.txt"):
        text = load_prompt(name).lower()
        for word in ("founder", "job", "outreach", "interview", "example-founder", "hiring"):
            assert word not in text, (name, word)
