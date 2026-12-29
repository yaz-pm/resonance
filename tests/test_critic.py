"""The persona critic: the world model that `run` and `match` build (YAS-10), the person's rules (YAS-15), and
what the critique of an own message may say (YAS-16). Uses the fakes in conftest.py; no real calls."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance import config
from resonance.cli import app
from resonance.critic import rules_block, word_limit
from resonance.extract import load_prompt
from resonance.models import Change, Flag, WorldModel, WorldPoint
from tests.conftest import li_activity

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"
GOAL = "I want an interview for the Future AI Founder role"
ABOUT = "I built a claims-triage tool that cut review time by 40%. I like owning messy operations."
RULE = "Get to the point in the first sentence."
MINE = "Subject: Claims triage\n\nHi Example, I built a claims-triage tool. Could we talk?\n"


@pytest.fixture
def about_me(tmp_path):
    path = tmp_path / "about_me.md"
    path.write_text(ABOUT)
    return path


def person_dir(tmp_path: Path) -> Path:
    return tmp_path / "data/people/example-founder"


def last_run(tmp_path: Path) -> Path:
    return max((person_dir(tmp_path) / "runs").iterdir(), key=lambda d: (d / "run.json").stat().st_mtime)


def full_run(fake_api):
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    return runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, "--yes"])


def match():
    return runner.invoke(app, ["match", "example-founder", "--goal", "Swap notes", "--yes"])


def critique(fake_api, tmp_path, text=MINE) -> tuple[dict, str, dict]:
    """Run, then critique `text`. Returns the saved critique, critique.md and run.json."""
    assert full_run(fake_api).exit_code == 0
    (tmp_path / "mine.md").write_text(text)
    result = runner.invoke(app, ["critique", "example-founder", "--draft", "mine.md", "--yes"])
    assert result.exit_code == 0, result.output
    d = last_run(tmp_path)
    return (json.loads((d / "critique.json").read_text())["critique"], (d / "critique.md").read_text(),
            json.loads((d / "run.json").read_text()))


def section(report: str, title: str) -> str:
    return report.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]


def prompt_for(fake_api, output_type: str) -> str:
    return next(c["user"] for c in fake_api.llm.calls if c["output_type"] == output_type)


# --- the world model -------------------------------------------------------------------------

def test_run_builds_the_world_model_and_reports_it(fake_api, tmp_path, about_me):
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    d = last_run(tmp_path)
    world = section((d / "report.md").read_text(), "Their world")
    for part in ("### Daily reality", "### How they decide", "### Their inbox", "_(unknown: inferred from role)_"):
        assert part in world, part
    shared = person_dir(tmp_path) / "world_models" / f"{d.name}.json"
    assert (d / "world_model.json").read_text() == shared.read_text()
    assert not (d / "critique.json").exists()  # only `critique` reads a message
    run = json.loads((d / "run.json").read_text())
    assert run["world_model"]["world_model"] == "built" and run["world_model"]["cost_usd"] > 0
    assert "Their rules: 1 found; word limit 100." in result.output
    call = next(c for c in fake_api.llm.calls if c["output_type"] == "WorldModel")
    assert call["model"] == "claude-opus-5-5" and ABOUT not in call["user"]


def test_match_reuses_it_and_traces_back_to_the_run_that_wrote_the_profile(fake_api, tmp_path, about_me):
    full_run(fake_api)
    first = last_run(tmp_path)
    for _ in range(2):  # the second match starts from the first match's copy of the profile
        fake_api.llm.calls.clear()
        assert match().exit_code == 0
        assert [c["output_type"] for c in fake_api.llm.calls] == ["MatchResult", "SupportResult"]
        assert json.loads((last_run(tmp_path) / "run.json").read_text())["profile_from"] == first.name


def test_an_old_world_model_without_rules_is_rebuilt(fake_api, tmp_path, about_me):
    full_run(fake_api)
    saved = next((person_dir(tmp_path) / "world_models").iterdir())
    old = json.loads(saved.read_text())
    del old["their_rules"], old["max_words"]
    saved.write_text(json.dumps(old))
    fake_api.llm.calls.clear()
    result = match()
    assert result.exit_code == 0, result.output
    assert "has no rules section yet; building a new one" in result.output
    assert "Their rules, worked out from the profile (claude-opus-5-5): about $" in result.output  # it's in the estimate
    assert [c["output_type"] for c in fake_api.llm.calls] == ["WorldModel", "SupportResult", "MatchResult", "SupportResult"]
    assert "their_rules" in json.loads(saved.read_text())


def test_a_world_model_failure_keeps_the_talking_points_and_exits_non_zero(fake_api, tmp_path, about_me):
    fake_api.llm.fail_steps = {"world_model"}
    assert full_run(fake_api).exit_code == 1
    assert not (person_dir(tmp_path) / "world_models").exists()
    points = section((last_run(tmp_path) / "report.md").read_text(), "Brief")
    assert "### Lead with" in points and "_Not available: world model:" in points


def test_uncited_world_points_are_removed_and_inferred_ones_kept(fake_api, tmp_path, about_me):
    def edit(w):
        w.psychology.append(WorldPoint(text="Loves long emails.", source_ids=["P999"]))
        w.psychology.append(WorldPoint(text="Hates cold calls.", source_ids=[]))
        return w
    fake_api.llm.critic_edit = {"world_model": edit}
    full_run(fake_api)
    d = last_run(tmp_path)
    world = section((d / "report.md").read_text(), "Their world")
    assert "Loves long emails." not in world and "Hates cold calls." not in world
    assert "Skims stranger emails fast. _(unknown: inferred from role)_" in world
    check = json.loads((d / "run.json").read_text())["check"]
    assert "world model psychology: Loves long emails." in check["removed"]
    assert any("P999" in x and "no such source" in x for x in check["dropped"])


# --- the person's rules (YAS-15) ----------------------------------------------------------------

def test_the_word_limit_is_100_and_a_rule_can_only_lower_it():
    def world(max_words):
        return WorldModel(their_rules=[WorldPoint(text=RULE, source_ids=["P1"])], max_words=max_words,
                          daily_reality=[], psychology=[], inbox_behavior=[])
    assert config.MESSAGE_MAX_WORDS == 100
    assert word_limit(None) == 100 and word_limit(world(None)) == 100
    assert word_limit(world(60)) == 60
    assert word_limit(world(300)) == 100  # never raised above the ceiling
    assert word_limit(world(10)) == config.RULE_MIN_WORDS == 40  # never set absurdly low
    assert RULE in rules_block(world(None)) and rules_block(None) == ""


def test_the_rules_reach_the_talking_points_and_the_report(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"world_model": lambda w: w.model_copy(update={"max_words": 60})}
    full_run(fake_api)
    assert "<their_rules>" in prompt_for(fake_api, "MatchResult") and RULE in prompt_for(fake_api, "MatchResult")
    points = section((last_run(tmp_path) / "report.md").read_text(), "Brief")
    assert f"- {RULE} ([P" in points
    assert "**Word limit:** 60 words for the body (set by their rules)." in points


def test_uncited_or_inferred_rules_are_removed(fake_api, tmp_path, about_me):
    def edit(w):
        w.their_rules = [WorldPoint(text="Never use emoji.", source_ids=["P999"]),
                         WorldPoint(text="Probably hates long emails.", source_ids=[], inferred=True)]
        w.max_words = 30
        return w
    fake_api.llm.critic_edit = {"world_model": edit}
    full_run(fake_api)
    d = last_run(tmp_path)
    assert "<their_rules>" not in prompt_for(fake_api, "MatchResult")
    # with no cited rule left, the limit it implied goes too
    assert "**Word limit:** 100 words for the body (the default ceiling)." in (d / "report.md").read_text()
    removed = json.loads((d / "run.json").read_text())["check"]["removed"]
    assert {"world model their_rules: Never use emoji.",
            "world model their_rules: Probably hates long emails."} <= set(removed)


# --- what a critique may say -----------------------------------------------------------------------

def test_flags_and_changes_need_a_citation_and_changes_must_quote_the_message(fake_api, tmp_path, about_me):
    def edit(c):
        ids = c.changes[0].source_ids
        c.flags.append(Flag(kind="credibility gap", location="subject", severity="High", issue="Uncited flag.",
                            source_ids=["P999"]))
        c.changes += [Change(current="text that is not in the draft at all", why="x", rewrite="y", source_ids=ids),
                      Change(current=c.changes[0].current, why="Uncited change.", rewrite="z", source_ids=[]),
                      Change(current="Subject: Claims triage", why="Vague subject.", rewrite="Sharper", source_ids=ids)]
        c.verdict_reason = "Close [P1, P2], but thin."
        return c
    fake_api.llm.critic_edit = {"critique": edit}
    saved, md, run = critique(fake_api, tmp_path)
    assert "Uncited flag." not in section(md, "Full read") and "Uncited change." not in md
    assert "Vague subject." in md  # a quoted subject may keep its label
    assert "Close, but thin." in md  # IDs inside text are stripped
    assert "flag (credibility gap): Uncited flag." in run["check"]["removed"]
    assert "change (its text isn't in the draft): text that is not in the draft at all" in run["check"]["removed"]
    assert len(saved["changes"]) == 2 and len(saved["flags"]) == 2


def test_uncited_wording_flags_and_changes_are_kept_and_labelled(fake_api, tmp_path, about_me):
    def edit(c):
        c.flags.append(Flag(kind="unclear wording", location="subject", severity="Medium", issue="Ambiguous phrase.",
                            source_ids=[]))
        c.changes.append(Change(current="Could we talk?", why="Vague ask.", rewrite="Could we talk Tuesday?",
                                about_wording=True, source_ids=[]))
        return c
    fake_api.llm.critic_edit = {"critique": edit}
    _, md, _ = critique(fake_api, tmp_path)
    assert "Ambiguous phrase. _(about the wording)_" in md and "Vague ask. _(about the wording)_" in md


@pytest.mark.parametrize("kind,given,kept", [("confessed weakness", "Low", "Medium"), ("confessed weakness", "High", "High"),
                                             ("broke their rule", "Low", "High")])
def test_severities_the_owner_fixed_are_enforced(fake_api, tmp_path, about_me, kind, given, kept):
    def edit(c):
        c.flags = [Flag(kind=kind, location="paragraph 1", severity=given, issue="x.", source_ids=c.flags[0].source_ids)]
        return c
    fake_api.llm.critic_edit = {"critique": edit}
    saved, _, _ = critique(fake_api, tmp_path)
    assert [f["severity"] for f in saved["flags"]] == [kept]


def test_a_change_needing_a_fact_becomes_a_question(fake_api, tmp_path, about_me):
    """A live rewrite of 2026-12-28 claimed a store visit the critic had made up."""
    asked = "Have you visited a store like theirs?"

    def edit(c):
        c.changes[0].needs_confirmation, c.changes[0].rewrite = True, asked
        return c
    fake_api.llm.critic_edit = {"critique": edit}
    _, md, _ = critique(fake_api, tmp_path)
    assert f"**Question for you:** {asked} _(your about-me doesn't say)_" in md


def test_the_critic_prompt(fake_api, tmp_path, about_me):
    critique(fake_api, tmp_path)
    call = next(c for c in fake_api.llm.calls if c["output_type"] == "Critique")
    assert ABOUT in call["user"] and "Hi Example, I built" in call["user"] and "- weak bridge" in call["user"]
    assert f"at most {config.CRITIC_MAX_CHANGES}" in call["system"]
    assert "Something true from the about-me file." not in call["user"]  # it sees the brief's advice, not the overlaps
    assert "- Lead with: Lead with the shared belief. (sources: " in call["user"]
    system = load_prompt("critique_system.txt")
    assert 'flag "confessed weakness", at least Medium' in system
    assert "is met when the main point lands in the first paragraph" in system


def test_the_critique_is_written_about_the_person_not_as_them():
    system = load_prompt("critique_system.txt")
    assert "Write as an analyst describing them, never as the person." in system
    assert "stay in character" not in system.lower() and "You are the person" not in system


def test_critic_prompts_are_domain_neutral():
    for name in ("world_model_system.txt", "world_model_user.txt", "critique_system.txt", "critique_user.txt"):
        text = load_prompt(name).lower()
        for word in ("founder", "job", "outreach", "interview", "hiring"):
            assert word not in text, (name, word)
