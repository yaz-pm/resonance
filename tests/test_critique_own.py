"""YAS-14 acceptance criteria: `resonance critique` reads the owner's own draft once, with no rewrites. The
rules on what the critic may say (citations, the person's rules, wording flags) are in test_critic.py.
Uses the fakes in conftest.py; no real calls."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance.cli import app
from resonance.critic import parse_own_draft
from tests.conftest import li_activity

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"
GOAL = "I want an interview for the Future AI Founder role"
ABOUT = "I built a claims-triage tool that cut review time by 40%. I like owning messy operations."
MINE = ("**Subject:** Claims triage, 40% faster\n\nHi Example,\n\nI built a claims-triage tool that cut review time "
        "by 40%. Could I interview for the role?\n")


@pytest.fixture
def about_me(tmp_path):
    path = tmp_path / "about_me.md"
    path.write_text(ABOUT)
    return path


@pytest.fixture
def my_edit(tmp_path):
    path = tmp_path / "my_edit.md"
    path.write_text(MINE)
    return path


def person_dir(tmp_path: Path) -> Path:
    return tmp_path / "data/people/example-founder"


def runs(tmp_path: Path) -> list[Path]:
    return sorted((person_dir(tmp_path) / "runs").iterdir())


def first_run(fake_api, *args) -> None:
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    result = runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, "--yes", *args])
    assert result.exit_code == 0, result.output
    fake_api.llm.calls.clear()


def critique(*args):
    return runner.invoke(app, ["critique", "example-founder", "--draft", "my_edit.md", "--yes", *args])


# --- parsing ----------------------------------------------------------------------------------

@pytest.mark.parametrize("first", ["Subject: Hello there", "**Subject:** Hello there", "subject : Hello there"])
def test_a_subject_line_is_split_from_the_body(first):
    d = parse_own_draft(f"\n{first}\n\nHi,\n\nBody text.\n")
    assert d.subject == "Hello there" and d.body == "Hi,\n\nBody text."


def test_a_draft_without_a_subject_is_all_body():
    d = parse_own_draft("Hi,\n\nBody text.")
    assert d.subject == "" and d.body == "Hi,\n\nBody text."


# --- the main path --------------------------------------------------------------------------

def test_one_critique_of_your_draft_is_saved_with_no_rewrites(fake_api, tmp_path, about_me, my_edit):
    first_run(fake_api)
    before = runs(tmp_path)
    result = critique()
    assert result.exit_code == 0, result.output
    # the full read and the check of its claims. No world model build and no rewrite.
    assert [c["output_type"] for c in fake_api.llm.calls] == ["Critique", "SupportResult"]
    prompt = fake_api.llm.calls[0]["user"]
    assert "Subject: Claims triage, 40% faster\n\nHi Example," in prompt
    d = runs(tmp_path)[-1]
    assert d not in before and all(p.name != "profile.json" for p in d.iterdir())
    assert {p.name for p in d.iterdir()} == {"draft.md", "about_me.md", "world_model.json", "critique.json",
                                             "critique.md", "critique.html", "run.json"}
    assert (d / "draft.md").read_text() == MINE
    run = json.loads((d / "run.json").read_text())
    assert run["command"] == "critique" and run["check"]["failures"] == 0
    assert run["critic"]["world_model"] == "reused" and list(run["critic"]["calls"]) == ["critique", "check_critique"]
    assert run["total_cost_usd"] > 0
    md = (d / "critique.md").read_text()
    for part in ("## Your draft", "**Subject:** Claims triage, 40% faster", "## Their rules", "## Full read",
                 "**Verdict: Maybe**", "**Ranked changes**", "## Sources", "## Citation check", "**0 failures.**"):
        assert part in md, part
    assert "Rewrite" not in md
    assert "One full read (claude-opus-5-5) and a check of its claims (claude-sonnet-5-5)" in result.output and "Actual cost: $" in result.output
    assert f"Critique: {d / 'critique.html'}" in result.output
    # earlier run folders are untouched, and the next `match` still uses the run's profile
    assert all((r / "profile.json").is_file() for r in before)


def test_the_word_limit_still_applies_to_your_draft(fake_api, tmp_path, about_me, my_edit):
    first_run(fake_api)
    my_edit.write_text("Subject: Hi\n\n" + "word " * 130)
    result = critique()
    assert result.exit_code == 0, result.output
    assert "130 words in the body (their limit is 100)" in result.output
    saved = json.loads((runs(tmp_path)[-1] / "critique.json").read_text())
    assert any(f["kind"] == "length" and f["severity"] == "High" for f in saved["critique"]["flags"])


def test_the_critique_does_not_change_which_profile_match_reuses(fake_api, tmp_path, about_me, my_edit):
    first_run(fake_api)
    profile_run = runs(tmp_path)[0].name
    critique()
    fake_api.llm.calls.clear()
    result = runner.invoke(app, ["match", "example-founder", "--goal", GOAL, "--yes"])
    assert result.exit_code == 0, result.output
    assert f"Using the profile from run {profile_run}" in result.output


def test_asking_first_and_saying_no_makes_no_call(fake_api, tmp_path, about_me, my_edit):
    first_run(fake_api)
    n = len(runs(tmp_path))
    result = runner.invoke(app, ["critique", "example-founder", "--draft", "my_edit.md"], input="n\n")
    assert result.exit_code == 0 and "Nothing charged" in result.output
    assert fake_api.llm.calls == [] and len(runs(tmp_path)) == n


def test_a_failed_critique_exits_non_zero_and_records_it(fake_api, tmp_path, about_me, my_edit):
    first_run(fake_api)
    fake_api.llm.fail_steps = {"critique"}
    result = critique()
    assert result.exit_code == 1
    d = runs(tmp_path)[-1]
    assert not (d / "critique.md").exists()
    assert "critique" in json.loads((d / "run.json").read_text())["critic"]["error"]


# --- errors before any call -----------------------------------------------------------------

@pytest.mark.parametrize("content", [None, "", "   \n", "Subject: only a subject\n"])
def test_a_missing_or_empty_draft_is_an_error_before_any_call(fake_api, tmp_path, about_me, my_edit, content):
    first_run(fake_api)
    if content is None:
        my_edit.unlink()
    else:
        my_edit.write_text(content)
    n = len(runs(tmp_path))
    result = critique()
    assert result.exit_code == 1
    assert "Draft file not found" in result.output or "has no message body" in result.output
    assert fake_api.llm.calls == [] and len(runs(tmp_path)) == n


def test_no_profile_yet_says_what_to_run_first(fake_api, tmp_path, about_me, my_edit):
    result = critique()
    assert result.exit_code == 1
    assert "No saved profile for 'example-founder'. Run `resonance run`" in result.output
    assert fake_api.llm.calls == []


def test_no_world_model_yet_says_what_to_run_first(fake_api, tmp_path, about_me, my_edit):
    first_run(fake_api)
    next((person_dir(tmp_path) / "world_models").iterdir()).unlink()
    n = len(runs(tmp_path))
    result = critique()
    assert result.exit_code == 1
    assert "There's no brief for 'example-founder' yet" in result.output
    assert "resonance match example-founder" in result.output
    assert fake_api.llm.calls == [] and len(runs(tmp_path)) == n


def test_an_old_world_model_without_rules_counts_as_none(fake_api, tmp_path, about_me, my_edit):
    first_run(fake_api)
    saved = next((person_dir(tmp_path) / "world_models").iterdir())
    old = json.loads(saved.read_text())
    del old["their_rules"]
    saved.write_text(json.dumps(old))
    result = critique()
    assert result.exit_code == 1 and "There's no brief" in result.output
    assert fake_api.llm.calls == []


# --- forget ---------------------------------------------------------------------------------

def test_forget_removes_the_critique_files(fake_api, tmp_path, about_me, my_edit):
    first_run(fake_api)
    assert critique().exit_code == 0
    result = runner.invoke(app, ["forget", "example-founder", "--yes"])
    assert result.exit_code == 0
    assert not person_dir(tmp_path).exists()
