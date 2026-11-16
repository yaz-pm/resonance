"""YAS-15 acceptance criteria: the person's own rules are hard constraints on every draft and rewrite.
Uses the fakes in conftest.py; no real calls."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance import config
from resonance.cli import app
from resonance.critic import rules_block, word_limit
from resonance.models import Draft, Flag, WorldModel, WorldPoint
from tests.conftest import li_activity

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"
GOAL = "I want an interview for the Future AI Founder role"
NEW_GOAL = "I want to swap notes on running ops with AI agents"
ABOUT = "I built a claims-triage tool that cut review time by 40%. I like owning messy operations."
RULE = "Get to the point in the first sentence."


@pytest.fixture
def about_me(tmp_path):
    path = tmp_path / "about_me.md"
    path.write_text(ABOUT)
    return path


def person_dir(tmp_path: Path) -> Path:
    return tmp_path / "data/people/example-founder"


def last_run(tmp_path: Path) -> Path:
    return max((person_dir(tmp_path) / "runs").iterdir(), key=lambda d: (d / "run.json").stat().st_mtime)


def full_run(fake_api, *args):
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    return runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, "--yes", *args])


def prompts(fake_api, output_type: str) -> list[str]:
    return [c["user"] for c in fake_api.llm.calls if c["output_type"] == output_type]


def section(report: str, title: str) -> str:
    return report.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]


# --- the limit ---------------------------------------------------------------------------------

def world(max_words):
    return WorldModel(their_rules=[WorldPoint(text=RULE, source_ids=["P1"])], max_words=max_words,
                      daily_reality=[], psychology=[], inbox_behavior=[])


def test_the_word_limit_is_100_and_a_rule_can_only_lower_it():
    assert config.DRAFT_MAX_WORDS == 100
    assert word_limit(None) == 100 and word_limit(world(None)) == 100
    assert word_limit(world(60)) == 60
    assert word_limit(world(300)) == 100  # never raised above the ceiling
    assert word_limit(world(10)) == config.RULE_MIN_WORDS == 40  # never set absurdly low
    assert rules_block(world(None)).count(RULE) == 1 and "Word limit for the body: 100 words." in rules_block(world(None))
    assert rules_block(None) == ""


# --- rules reach the writer before it writes -----------------------------------------------------

def test_the_world_model_comes_first_and_the_writer_gets_the_rules(fake_api, tmp_path, about_me):
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    order = [c["output_type"] for c in fake_api.llm.calls if c["output_type"] != "ExtractionResult"]
    assert order.index("WorldModel") < order.index("MatchResult")
    match_prompt = prompts(fake_api, "MatchResult")[0]
    assert "<their_rules>" in match_prompt and RULE in match_prompt and "at most 100 words" in match_prompt
    rewrite_prompt = prompts(fake_api, "Draft")[0]
    assert "<their_rules>" in rewrite_prompt and RULE in rewrite_prompt
    assert "Their rules: 1 found; word limit 100." in result.output


def test_a_rule_limit_lowers_every_prompt_and_check(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"world_model": lambda w: w.model_copy(update={"max_words": 60})}
    def long_draft(m):
        m.drafts[0].body = "word " * 70
        return m
    fake_api.llm.match_edit = long_draft
    full_run(fake_api)
    assert "at most 60 words" in prompts(fake_api, "MatchResult")[0]
    assert "Word limit for the body: 60 words." in prompts(fake_api, "Draft")[0]
    d = last_run(tmp_path)
    assert any("70 words, over the 60-word limit" in w for w in json.loads((d / "run.json").read_text())["check"]["warnings"])
    assert "**Word limit:** 60 words for the body (set by their rules)." in (d / "report.md").read_text()


def test_rules_show_in_the_report_with_citations(fake_api, tmp_path, about_me):
    full_run(fake_api)
    crit = section((last_run(tmp_path) / "report.md").read_text(), "Critique")
    assert "**Their rules (every draft and rewrite must follow these)**" in crit
    assert f"- {RULE} [P" in crit
    assert "**Word limit:** 100 words for the body (the default ceiling)." in crit
    assert "(set by their rules)" not in crit


def test_uncited_or_inferred_rules_are_removed(fake_api, tmp_path, about_me):
    def edit(w):
        w.their_rules += [WorldPoint(text="Never use emoji.", source_ids=["P999"]),
                          WorldPoint(text="Probably hates long emails.", source_ids=[], inferred=True)]
        return w
    fake_api.llm.critic_edit = {"world_model": edit}
    full_run(fake_api)
    d = last_run(tmp_path)
    assert "Never use emoji." not in prompts(fake_api, "MatchResult")[0]
    assert "Probably hates long emails." not in prompts(fake_api, "MatchResult")[0]
    removed = json.loads((d / "run.json").read_text())["check"]["removed"]
    assert "world model their_rules: Never use emoji." in removed
    assert "world model their_rules: Probably hates long emails." in removed


def test_a_word_limit_without_any_cited_rule_is_ignored(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"world_model": lambda w: w.model_copy(update={"their_rules": [], "max_words": 30})}
    full_run(fake_api)
    assert "at most 100 words" in prompts(fake_api, "MatchResult")[0]
    assert "<their_rules>" not in prompts(fake_api, "MatchResult")[0]


# --- breaking a rule is High ----------------------------------------------------------------------

def _critique_script(*script):
    """The Nth full read gets the Nth (verdict, extra flags) in `script`."""
    state = {"n": 0}

    def edit(c):
        verdict, extra = script[min(state["n"], len(script) - 1)]
        state["n"] += 1
        ids = c.flags[0].source_ids
        c.verdict = verdict
        c.flags = [f for f in c.flags if f.severity != "High"] + [f(ids) for f in extra]
        return c
    return edit


def broke_rule(ids):
    return Flag(kind="broke their rule", location="paragraph 1", severity="Low", issue=f"Broke: {RULE}",
                source_ids=ids)


def test_a_broken_rule_is_forced_to_high_and_forces_another_round(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"critique": _critique_script(("Yes", []), ("Yes", [broke_rule]), ("Yes", []))}
    full_run(fake_api)
    d = last_run(tmp_path)
    run = json.loads((d / "run.json").read_text())
    # rewrite 1 broke a rule: forced High, so the loop didn't stop on its Yes
    assert run["critic"]["versions"][1]["high_flags"] == 1 and run["critic"]["rewrites"] == 2
    saved = json.loads((d / "critique.json").read_text())
    assert saved["versions"][1]["critique"]["flags"][-1]["severity"] == "High"
    assert run["critic"]["versions"][1]["breaks_rules"] is True


def test_an_over_limit_draft_gets_a_counted_high_flag(fake_api, tmp_path, about_me):
    def long_draft(m):
        m.drafts[1].body = "word " * 120  # the draft the gut pass picks
        return m
    fake_api.llm.match_edit = long_draft
    fake_api.llm.critic_edit = {"critique": _critique_script(("Yes", []))}
    full_run(fake_api)
    d = last_run(tmp_path)
    saved = json.loads((d / "critique.json").read_text())
    flags = saved["versions"][0]["critique"]["flags"]
    assert any(f["kind"] == "length" and f["severity"] == "High" and "120 words, over their 100-word limit (counted)"
               in f["issue"] for f in flags)
    run = json.loads((d / "run.json").read_text())
    assert run["critic"]["versions"][0]["breaks_rules"] is True  # marked, so the owner doesn't send it
    assert "120 words, over their 100-word limit (counted)." in section((d / "report.md").read_text(), "Critique")


def test_an_over_limit_rewrite_is_cut_before_it_is_read(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"critique": _critique_script(("Yes", [])),
                                "rewrite": lambda d: d.model_copy(update={"body": "word " * 102})}
    result = full_run(fake_api)
    assert "Cutting rewrite 1 from 102 to 100 words" in result.output
    d = last_run(tmp_path)
    run = json.loads((d / "run.json").read_text())
    assert run["critic"]["versions"][1]["words"] == 95 and run["critic"]["versions"][1]["cut_from"] == 102
    assert "cut_1" in run["critic"]["calls"]
    cut_prompt = next(c["user"] for c in fake_api.llm.calls if "<cut>" in c["user"])
    assert "The body below is 102 words. Cut it to at most 100 words." in cut_prompt and RULE in cut_prompt
    # the critic reads the cut version, never the long one
    read = [c["user"] for c in fake_api.llm.calls if c["output_type"] == "Critique"][1]
    assert "word " * 96 not in read
    report = (d / "report.md").read_text()
    assert "#### Rewrite 1 (95 words, cut from 102 to fit their limit)" in report


def test_a_rewrite_still_over_after_the_cut_is_discarded(fake_api, tmp_path, about_me):
    fake_api.llm.critic_edit = {"critique": _critique_script(("Yes", [])),
                                "rewrite": lambda d: d.model_copy(update={"body": "word " * 120}),
                                "cut": lambda d: d.model_copy(update={"body": "word " * 104})}
    full_run(fake_api)
    d = last_run(tmp_path)
    run = json.loads((d / "run.json").read_text())
    assert run["critic"]["rewrites"] == 0
    assert "stayed over the 100-word limit after a cut" in run["critic"]["stop_reason"]
    assert any("still 104 after a cut" in w for w in run["check"]["warnings"])
    assert [c["output_type"] for c in fake_api.llm.calls].count("Critique") == 1  # never read


def test_a_rule_breaking_version_is_marked_in_the_report(fake_api, tmp_path, about_me):
    # the original says Yes but breaks a rule; rewrite 1 is only a Maybe but breaks nothing
    fake_api.llm.critic_edit = {"critique": _critique_script(("Yes", [broke_rule]), ("Maybe", []), ("Maybe", []))}
    full_run(fake_api)
    d = last_run(tmp_path)
    run = json.loads((d / "run.json").read_text())
    assert [v["breaks_rules"] for v in run["critic"]["versions"]] == [True, False, False]
    rows = [l for l in section((d / "report.md").read_text(), "Critique").splitlines() if l.startswith("| Original")]
    assert rows[0].endswith("| **yes** |")


# --- old world models and --no-critic ------------------------------------------------------------

def test_an_old_world_model_without_rules_is_rebuilt(fake_api, tmp_path, about_me):
    full_run(fake_api)
    saved = next((person_dir(tmp_path) / "world_models").iterdir())
    old = json.loads(saved.read_text())
    del old["their_rules"], old["max_words"]
    saved.write_text(json.dumps(old))
    fake_api.llm.calls.clear()
    result = runner.invoke(app, ["draft", "example-founder", "--goal", NEW_GOAL, "--yes"])
    assert result.exit_code == 0, result.output
    assert "has no rules section yet; building a new one" in result.output
    assert "Persona critic (claude-opus-5-5): world model, gut pass" in result.output  # estimated as a build
    assert [c["output_type"] for c in fake_api.llm.calls][:2] == ["WorldModel", "MatchResult"]
    assert "their_rules" in json.loads(saved.read_text())


def test_no_critic_drafts_use_the_100_word_ceiling_without_rules(fake_api, tmp_path, about_me):
    full_run(fake_api, "--no-critic")
    match_prompt = prompts(fake_api, "MatchResult")[0]
    assert "at most 100 words" in match_prompt and "<their_rules>" not in match_prompt
    assert "WorldModel" not in [c["output_type"] for c in fake_api.llm.calls]


def test_an_over_limit_rewrite_with_no_changes_left_is_cut_at_once(fake_api, tmp_path, about_me):
    state = {"n": 0}

    def no_more_changes(c):
        state["n"] += 1
        c.verdict = "Yes"
        c.flags = [f for f in c.flags if f.severity != "High"]
        if state["n"] > 1:
            c.changes = []  # the critic has nothing left to suggest, but the rewrite is too long
        return c

    def writer(d):
        state.setdefault("rewrites", 0)
        state["rewrites"] += 1
        return d.model_copy(update={"body": "word " * (120 if state["rewrites"] == 1 else 80)})
    fake_api.llm.critic_edit = {"critique": no_more_changes, "rewrite": writer}
    full_run(fake_api)
    run = json.loads((last_run(tmp_path) / "run.json").read_text())
    # rewrite 1 came back at 120 and was cut before the critic read it, so no second round was needed
    assert run["critic"]["rewrites"] == 1 and run["critic"]["versions"][1]["cut_from"] == 120
    assert run["critic"]["versions"][1]["words"] == 95 and run["critic"]["versions"][1]["verdict"] == "Yes"
