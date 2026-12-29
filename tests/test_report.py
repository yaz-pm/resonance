"""YAS-8 acceptance criteria: profile, talking points, the final citation pass and report.md.
Uses the fake Claude in conftest.py, so no model calls are made."""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance.checker import check_report
from resonance.cli import app
from resonance.extract import load_prompt
from resonance.models import Citation, ExtractedFinding, Gap, LeadAngle, MatchResult, Overlap, Profile, ProfilePoint, Source
from resonance.synth import build_match_prompt
from tests.conftest import li_activity

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"
GOAL = "I want an interview for the Future AI Founder role"
ABOUT = "I built a claims-triage tool that cut review time by 40%. I like owning messy operations."


@pytest.fixture
def about_me(tmp_path):
    path = tmp_path / "about_me.md"  # the CLI's default --about is about_me.md in the working folder
    path.write_text(ABOUT)
    return path


def run_dir(tmp_path: Path) -> Path:
    dirs = sorted((tmp_path / "data/people/example-founder/runs").iterdir())
    assert len(dirs) == 1
    return dirs[0]


def section(report: str, title: str) -> str:
    return report.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]


def full_run(fake_api, args=()):
    fake_api.linkedin = [li_activity(i) for i in range(1, 21)]
    return runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, "--yes", *args])


# --- the whole pipeline ------------------------------------------------------------------

def test_report_has_all_five_parts_and_run_folder_is_complete(fake_api, tmp_path, about_me):
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    d = run_dir(tmp_path)
    report = (d / "report.md").read_text()
    for title in ("Brief", "Profile", "Their world", "Sources", "Citation check"):
        assert f"\n## {title}\n" in report, title
    run = json.loads((d / "run.json").read_text())
    assert run["goal"] == GOAL
    assert (d / "about_me.md").read_text() == ABOUT and run["about_me_snapshot"] == "about_me.md"
    assert run["models"] == {"extraction": "claude-sonnet-5-5", "synthesis": "claude-opus-5-5", "final_check": "claude-sonnet-5-5"}
    for step in ("extraction", "profile", "match"):
        assert run[step]["input_tokens"] > 0 and run[step]["output_tokens"] > 0 and run[step]["cost_usd"] > 0
    assert run["total_cost_usd"] == pytest.approx(
        sum(run[s]["cost_usd"] for s in ("extraction", "profile", "world_model", "match", "final_check")), abs=1e-3)
    assert run["check"]["failures"] == 0
    # the CLI prints the report path, the citation summary and the actual cost
    assert f"Report: {d / 'report.html'}" in result.output
    assert "citations in the report, 0 failures" in result.output
    assert re.search(r"Actual cost: \$\d+\.\d\d \(read posts \$.*profile \$.*their rules \$.*brief \$", result.output)


def test_every_profile_point_is_cited_and_every_citation_is_in_sources(fake_api, tmp_path, about_me):
    full_run(fake_api)
    report = (run_dir(tmp_path) / "report.md").read_text()
    profile = section(report, "Profile")
    points = [line for line in profile.splitlines() if line.startswith("- ")]
    assert points and all(re.search(r"\(\[P\d+\]\(https://\S+\)(, \[P\d+\]\(https://\S+\))*; \w{3} 2023\)$", p) for p in points)
    cited = set(re.findall(r"P\d+", profile + section(report, "Their world") + section(report, "Brief")))
    sources = section(report, "Sources")
    for sid in cited:
        line = re.search(rf"^- \*\*{sid}\*\* · (\S+) · .*\[link\]\((\S+)\)\s*\n\s+\"(.+)\"$", sources, re.M)
        assert line, sid  # date, link and quoted line
    assert "**0 failures.**" in section(report, "Citation check")


def test_talking_points_lead_first_then_the_bridge_the_rules_and_the_gap(fake_api, tmp_path, about_me):
    result = full_run(fake_api)
    report = (run_dir(tmp_path) / "report.md").read_text()
    points = section(report, "Brief")
    order = [points.index(f"### {t}") for t in ("Lead with", "The bridge", "Their rules", "One thing to reference", "What they've posted about lately")]
    assert order == sorted(order) and points.strip().startswith("**If you say only one thing, say this:** Your tool cut")
    assert report.index("## Brief") < report.index("## Biggest gap") < report.index("## Profile")  # evidence comes last
    assert re.search(r"Lead with the shared belief\. \(\[P\d+", points)
    assert "Draft" not in report and "draft" not in result.output.lower()


def test_synthesis_uses_opus_with_the_checked_findings(fake_api, tmp_path, about_me):
    full_run(fake_api)
    synth = [c for c in fake_api.llm.calls if c["output_type"] not in ("ExtractionResult", "SupportResult")]
    order = [c["output_type"] for c in fake_api.llm.calls if c["output_type"] != "ExtractionResult"]
    # each one is followed by its check, in one or more batches (YAS-24, YAS-25)
    assert [k for k, _ in itertools.groupby(order)] == ["Profile", "SupportResult", "WorldModel", "SupportResult", "MatchResult", "SupportResult"]
    # the world model comes first, so the talking points fit the person's rules (YAS-15)
    assert [c["output_type"] for c in synth] == ["Profile", "WorldModel", "MatchResult"]
    assert all(c["model"] == "claude-opus-5-5" for c in synth)
    assert '"id": "P1"' in synth[0]["user"] and GOAL in synth[0]["user"]
    assert ABOUT in synth[2]["user"] and GOAL in synth[2]["user"]


# --- the final citation pass -------------------------------------------------------------

def test_final_pass_drops_unchecked_citations_and_removes_uncited_claims(fake_api, tmp_path, about_me):
    fake_api.llm.profile_extra = [("values", ProfilePoint(text="Mixed support.", source_ids=["P1", "P9999"])),
                                  ("pet_peeves", ProfilePoint(text="Made up.", source_ids=["P9999"])),
                                  ("values", ProfilePoint(text="No citation at all.", source_ids=[]))]
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    report = (run_dir(tmp_path) / "report.md").read_text()
    profile = section(report, "Profile")
    assert "- Mixed support. ([P1](" in profile
    assert "Made up." not in profile and "No citation at all." not in profile and "P9999" not in profile
    check = section(report, "Citation check")
    assert "P9999 (no such source)" in check and "Removed because no citation held up (2)" in check
    assert "**0 failures.**" in check
    assert "2 dropped before writing; 2 claims removed with no checked citation" in result.output


def test_ids_written_into_text_and_missing_overlaps_are_caught(fake_api, tmp_path, about_me):
    def edit(m: MatchResult) -> MatchResult:
        m.lead_angle.angle = "Lead with your post [P1] about this."
        m.overlaps = m.overlaps[:2]
        return m
    fake_api.llm.match_edit = edit
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    report = (run_dir(tmp_path) / "report.md").read_text()
    assert "Lead with your post about this." in section(report, "Brief")
    assert "1 IDs written inside text were removed" in report
    assert "2 overlaps after the check, not 3." in result.output


def test_check_report_unit_rules():
    sources = {"P1": Source(id="P1", platform="x", text="a"), "P2": Source(id="P2", platform="x", text="b")}
    profile = Profile(background=[], values=[ProfilePoint(text="ok [P1]", source_ids=["P1", "P1"]),
                              ProfilePoint(text="unchecked", source_ids=["P2"])],
                      hiring_signals=[], pet_peeves=[], recurring_stories=[], writing_style=[])
    match = MatchResult(overlaps=[Overlap(their_side="t", your_side="y", source_ids=["P2"])],
                        gap=Gap(gap="g", how_to_handle="h"), lead_angle=LeadAngle(angle="a", source_ids=[]))
    p, m, check = check_report(profile, match, {"P1"}, sources)
    assert [pt.source_ids for pt in p.values] == [["P1"]] and p.values[0].text == "ok"
    assert "profile values #2: P2 (not backed by a checked finding)" in check.dropped
    assert m.overlaps == [] and any("lead angle has no checked citation" in w for w in check.warnings)
    assert check.citations_kept == 1


# --- skipping and failures ---------------------------------------------------------------

def test_without_about_me_the_match_is_skipped_but_the_profile_is_written(fake_api, tmp_path):
    result = full_run(fake_api)
    assert result.exit_code == 0, result.output
    assert "You'd get a profile with no brief: about_me.md was not found" in result.output
    report = (run_dir(tmp_path) / "report.md").read_text()
    assert "_Skipped: about_me.md was not found" in section(report, "Brief")
    assert {c["output_type"] for c in fake_api.llm.calls} == {"ExtractionResult", "Profile", "SupportResult"}
    run = json.loads((run_dir(tmp_path) / "run.json").read_text())
    assert run["about_me_snapshot"] is None and "skipped" in run["match"]


def test_profile_failure_stops_without_a_report(fake_api, tmp_path, about_me):
    fake_api.llm.fail_steps = {"profile"}
    result = full_run(fake_api)
    assert result.exit_code == 1
    assert "Profile: failed" in result.output
    d = run_dir(tmp_path)
    assert not (d / "report.md").exists()
    assert json.loads((d / "run.json").read_text())["profile"]["error"]


def test_match_failure_still_writes_the_profile_report(fake_api, tmp_path, about_me):
    fake_api.llm.fail_steps = {"match"}
    result = full_run(fake_api)
    assert result.exit_code == 1
    report = (run_dir(tmp_path) / "report.md").read_text()
    assert "_Skipped: the model call failed" in section(report, "Brief")
    assert "- " in section(report, "Profile")


def test_failed_chunk_stops_before_synthesis(fake_api, tmp_path, about_me):
    fake_api.llm.fail_chunks = {1}
    result = full_run(fake_api)
    assert result.exit_code == 1 and "Stopping before the profile" in result.output
    assert all(c["output_type"] == "ExtractionResult" for c in fake_api.llm.calls)


# --- estimate and prompts ----------------------------------------------------------------

def test_one_estimate_covers_extraction_and_synthesis_and_no_means_no(fake_api, tmp_path, about_me):
    runner.invoke(app, ["run", "--linkedin", LI, "--yes"])  # fetch first
    fake_api.llm.calls.clear()
    result = runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL], input="n\n")
    assert result.exit_code == 0, result.output
    assert "posts (claude-sonnet-5-5): about $" in result.output
    assert "Write the profile, their rules and the brief (claude-opus-5-5)" in result.output
    assert result.output.count("Go ahead?") == 1
    assert fake_api.llm.calls == [] and "No model calls made" in result.output


def test_synthesis_prompts_are_domain_neutral():
    for name in ("profile_system.txt", "profile_user.txt", "match_system.txt", "match_user.txt"):
        text = load_prompt(name).lower()
        for word in ("founder", "job", "outreach", "interview"):
            assert word not in text, (name, word)
    profile = Profile(background=[], values=[ProfilePoint(text="v", source_ids=["P1"])], hiring_signals=[], pet_peeves=[],
                      recurring_stories=[], writing_style=[])
    prompt = build_match_prompt(profile, ABOUT, GOAL)
    assert GOAL in prompt and ABOUT in prompt


def test_reposts_are_labelled_in_sources(fake_api, tmp_path, about_me):
    fake_api.linkedin = [li_activity(1), li_activity(2, repost=True)]
    fake_api.llm.extra = [ExtractedFinding(category="value", claim="They shared Someone Else's view.", basis="shared", citations=[
        Citation(source_id="P2", quote="LinkedIn post number 2", view="repost", whose="Someone Else")])]
    runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, "--yes"])
    sources = section((run_dir(tmp_path) / "report.md").read_text(), "Sources")
    assert "repost (someone else's words)" in sources


# --- the person's name -------------------------------------------------------------------

def test_name_comes_from_linkedin_posts_and_reaches_the_title_and_the_prompt(fake_api, tmp_path, about_me):
    fake_api.linkedin = [li_activity(1, repost=True), *[li_activity(i) for i in range(2, 21)]]
    result = runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, "--yes"])
    assert result.exit_code == 0, result.output
    person = json.loads((tmp_path / "data/people/example-founder/person.json").read_text())
    assert person["name"] == "Example Founder"  # the authored posts' author, not the reposted one
    assert (run_dir(tmp_path) / "report.md").read_text().startswith("# Resonance report: Example Founder")
    match_call = next(c for c in fake_api.llm.calls if c["output_type"] == "MatchResult")
    assert "<person_name>\nExample Founder\n</person_name>" in match_call["user"]


def test_person_name_flag_sets_the_name_without_a_fetch(fake_api, tmp_path, about_me):
    runner.invoke(app, ["run", "--linkedin", LI, "--yes"])  # fetch first
    fake_api.llm.calls.clear()
    result = runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, "--person-name", "Dee Example", "--yes"])
    assert result.exit_code == 0, result.output
    assert "Social Fetch:" not in result.output
    assert json.loads((tmp_path / "data/people/example-founder/person.json").read_text())["name"] == "Dee Example"
    match_call = next(c for c in fake_api.llm.calls if c["output_type"] == "MatchResult")
    assert "Dee Example" in match_call["user"]


def test_no_name_means_no_name_block():
    profile = Profile(background=[], values=[ProfilePoint(text="v", source_ids=["P1"])], hiring_signals=[], pet_peeves=[],
                      recurring_stories=[], writing_style=[])
    assert "<person_name>" not in build_match_prompt(profile, ABOUT, GOAL, None)


def test_background_section_comes_first_in_the_report(fake_api, tmp_path, about_me):
    fake_api.llm.profile_extra = [("background", ProfilePoint(text="Grew up somewhere specific.", source_ids=["P1"]))]
    full_run(fake_api)
    profile = section((run_dir(tmp_path) / "report.md").read_text(), "Profile")
    assert profile.index("### ") == profile.index("### Background and motivations")
    assert "- Grew up somewhere specific. ([P1](" in profile
    assert "background:" in load_prompt("extract_system.txt") and "background:" in load_prompt("profile_system.txt")
