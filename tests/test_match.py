"""YAS-12, renamed in YAS-21: `resonance match` writes new talking points from a saved profile.
Uses the fake Social Fetch and fake Claude in conftest.py, so no real calls are made."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance.cli import app
from resonance.models import MatchResult, Overlap, Profile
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
    return sorted((person_dir(tmp_path) / "runs").iterdir())


def first_run(fake_api) -> None:
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    result = runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, "--yes"])
    assert result.exit_code == 0, result.output
    fake_api.requests.clear()
    fake_api.llm.calls.clear()


def match(*args, input=None):
    extra = () if input is not None else ("--yes",)
    return runner.invoke(app, ["match", "example-founder", "--goal", NEW_GOAL, *extra, *args], input=input)


def test_match_reuses_the_profile_with_one_match_call_and_no_fetch(fake_api, tmp_path, about_me):
    first_run(fake_api)
    fetch_log = (person_dir(tmp_path) / "fetch_log.jsonl").read_text()
    source = runs(tmp_path)[0]

    result = match()
    assert result.exit_code == 0, result.output
    assert fake_api.requests == []  # no Social Fetch calls
    assert (person_dir(tmp_path) / "fetch_log.jsonl").read_text() == fetch_log
    # no extraction and no profile, and the world model the first run built is reused
    assert [c["output_type"] for c in fake_api.llm.calls] == ["MatchResult", "SupportResult"]
    assert fake_api.llm.calls[0]["model"] == "claude-opus-5-5"
    assert f"Using the profile from run {source.name}" in result.output

    new = runs(tmp_path)[-1]
    assert new != source and len(runs(tmp_path)) == 2
    assert (new / "profile.json").read_bytes() == (source / "profile.json").read_bytes()
    run = json.loads((new / "run.json").read_text())
    assert run["command"] == "match" and run["profile_from"] == source.name and run["goal"] == NEW_GOAL
    assert "extraction" not in run and "profile" not in run
    assert run["match"]["cost_usd"] > 0 and run["world_model"]["world_model"] == "reused"
    assert run["total_cost_usd"] == pytest.approx(run["match"]["cost_usd"] + run["final_check"]["cost_usd"], abs=1e-4)
    assert run["check"]["failures"] == 0
    assert (new / "match.json").exists() and (new / "about_me.md").read_text() == ABOUT


def test_match_report_is_complete_and_the_new_goal_reaches_the_prompt(fake_api, tmp_path, about_me):
    first_run(fake_api)
    source = runs(tmp_path)[0]
    result = match()
    assert result.exit_code == 0, result.output
    new = runs(tmp_path)[-1]
    report = (new / "report.md").read_text()
    for title in ("Profile", "Their world", "Talking points", "Sources", "Citation check"):
        assert f"\n## {title}\n" in report, title
    assert report.startswith("# Resonance report: Example Founder")
    assert f"**Goal:** {NEW_GOAL}" in report
    assert f"reused from run {source.name}" in report
    assert "opening words of the post" not in report  # quotes.json was copied from the source run
    assert (new / "quotes.json").read_bytes() == (source / "quotes.json").read_bytes()
    # same profile section as the source run's report
    old_report = (source / "report.md").read_text()
    profile_of = lambda r: r.split("## Profile\n", 1)[1].split("\n## Talking points", 1)[0]
    assert profile_of(report) == profile_of(old_report)
    assert NEW_GOAL in fake_api.llm.calls[0]["user"] and GOAL not in fake_api.llm.calls[0]["user"]
    assert "citations in the report, 0 failures" in result.output
    assert "Actual cost: $" in result.output


def test_match_may_cite_only_what_the_profile_cites(fake_api, tmp_path, about_me):
    first_run(fake_api)
    source = runs(tmp_path)[0]
    # Keep only the first profile point, so most saved posts are not cited by the profile.
    profile = Profile.model_validate_json((source / "profile.json").read_text())
    first = next(p for name in Profile.model_fields for p in getattr(profile, name))
    trimmed = Profile(**{name: [] for name in Profile.model_fields})
    trimmed.background = [first]
    (source / "profile.json").write_text(trimmed.model_dump_json(indent=2))
    outside = "P20"
    assert outside not in first.source_ids

    def add_outside(m):
        m.overlaps.append(Overlap(their_side="Something else", your_side="x", source_ids=[outside]))
        m.lead_angle.source_ids.append(outside)
        return m
    fake_api.llm.match_edit = add_outside

    result = match()
    assert result.exit_code == 0, result.output
    run = json.loads((runs(tmp_path)[-1] / "run.json").read_text())
    assert any(outside in d and "not backed by a checked finding" in d for d in run["check"]["dropped"])
    assert "overlap: Something else" in run["check"]["removed"]
    saved = json.loads((runs(tmp_path)[-1] / "match.json").read_text())
    assert outside not in saved["lead_angle"]["source_ids"]


def test_match_does_not_read_findings(fake_api, tmp_path, about_me):
    first_run(fake_api)
    shutil.rmtree(person_dir(tmp_path) / "findings")  # as if a later run had cleared it
    result = match()
    assert result.exit_code == 0, result.output
    assert json.loads((runs(tmp_path)[-1] / "run.json").read_text())["check"]["failures"] == 0


def test_no_saved_profile_means_a_clear_message_and_no_calls(fake_api, tmp_path, about_me):
    result = match()
    assert result.exit_code == 1
    assert "No saved profile for 'example-founder'" in result.output and "resonance run" in result.output
    assert fake_api.llm.calls == [] and fake_api.requests == []

    # Posts saved but the run stopped before a profile: still nothing to match.
    fake_api.linkedin = [li_activity(i) for i in range(1, 6)]
    runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    fake_api.llm.calls.clear()
    for d in runs(tmp_path):
        (d / "profile.json").unlink()
    result = match()
    assert result.exit_code == 1 and "No saved profile" in result.output
    assert fake_api.llm.calls == []


def test_uses_the_newest_run_that_has_a_profile(fake_api, tmp_path, about_me):
    first_run(fake_api)
    good = runs(tmp_path)[0]
    failed = good.parent / "20991231T000000Z"  # a newer run that stopped before its profile
    failed.mkdir()
    (failed / "run.json").write_text("{}")
    result = match()
    assert result.exit_code == 0, result.output
    assert f"Using the profile from run {good.name}" in result.output
    new = max(runs(tmp_path), key=lambda d: (d / "run.json").stat().st_mtime)
    assert json.loads((new / "run.json").read_text())["profile_from"] == good.name


def test_no_at_the_prompt_means_no_calls(fake_api, tmp_path, about_me):
    first_run(fake_api)
    result = match(input="n\n")
    assert result.exit_code == 0
    assert "About to run the model" in result.output and "at most $" in result.output
    assert "No model calls made. Nothing charged." in result.output
    assert fake_api.llm.calls == [] and len(runs(tmp_path)) == 1


def test_missing_about_me_stops_before_any_call(fake_api, tmp_path, about_me):
    first_run(fake_api)
    about_me.unlink()
    result = match()
    assert result.exit_code == 1 and "about_me.md was not found" in result.output
    assert fake_api.llm.calls == [] and len(runs(tmp_path)) == 1


def test_match_failure_exits_non_zero_and_keeps_the_run_record(fake_api, tmp_path, about_me):
    first_run(fake_api)
    fake_api.llm.fail_steps = {"match"}
    result = match()
    assert result.exit_code == 1
    new = runs(tmp_path)[-1]
    run = json.loads((new / "run.json").read_text())
    assert run["match"]["error"] and not (new / "report.md").exists()


def test_opening_words_trims_wrapping_quotes_and_long_text():
    from resonance.report import opening_words
    assert opening_words('"Be quick." he said') == 'Be quick." he said'
    assert opening_words(" ".join(["w"] * 40), words=30) == " ".join(["w"] * 30) + " …"


def test_forget_after_match_removes_everything(fake_api, tmp_path, about_me):
    first_run(fake_api)
    match()
    result = runner.invoke(app, ["forget", "example-founder", "--yes"])
    assert result.exit_code == 0
    assert not person_dir(tmp_path).exists()


def test_a_run_saved_before_drafting_was_cut_still_works(fake_api, tmp_path, about_me):
    first_run(fake_api)
    old = runs(tmp_path)[0]
    saved = json.loads((old / "match.json").read_text())
    saved["drafts"] = [{"strategy": "Proof of work", "subject": "s", "body": "b"}]
    assert MatchResult.model_validate(saved).lead_angle.angle == saved["lead_angle"]["angle"]
    (old / "critique.json").write_text(json.dumps({"gut_pass": {}, "picked": 2, "versions": []}))
    assert match().exit_code == 0


def test_an_old_run_without_quotes_shows_opening_words(fake_api, tmp_path, about_me):
    first_run(fake_api)
    (runs(tmp_path)[-1] / "quotes.json").unlink()
    assert match().exit_code == 0
    assert "opening words of the post" in (runs(tmp_path)[-1] / "report.md").read_text()
