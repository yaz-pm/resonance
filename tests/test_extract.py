"""YAS-7 acceptance criteria: chunking, the citation checker, the cost prompt and saved findings.
Uses the fake Claude in conftest.py, so no model calls are made."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from resonance import pricing
from resonance.checker import check_finding, passed
from resonance.chunking import chunk_sources, estimate_tokens, format_source
from resonance.cli import app
from resonance.extract import build_user_prompt, estimate, load_prompt
from resonance.models import ExtractedFinding, Source
from tests.conftest import li_activity

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"


def src(n: int, text: str | None = None, **kw) -> Source:
    return Source(id=f"P{n}", platform="linkedin", text=text if text is not None else f"Post {n} says something.",
                  published_at=f"2026-01-{(n % 28) + 1:02d}T00:00:00+00:00", **kw)


def finding(ids, quote, category="value") -> ExtractedFinding:
    return ExtractedFinding(category=category, claim="A claim.", source_ids=ids, quote=quote)


SOURCES = {s.id: s for s in [
    src(1, "We hire for curiosity. Credentials matter less than what you’ve shipped."),
    src(2, "Slow   meetings\nare the worst."),
]}
CHUNK = {"P1", "P2"}


# --- checker -----------------------------------------------------------------------------

def test_checker_flags_nonexistent_id_and_missing_quote():
    bad_id = check_finding(finding(["P99"], "We hire for curiosity."), 1, SOURCES, CHUNK)
    bad_quote = check_finding(finding(["P1"], "We only hire from top schools."), 1, SOURCES, CHUNK)
    assert bad_id.status == "failed" and "P99: no such source" in bad_id.problems
    assert bad_quote.status == "failed" and any("quote not found" in p for p in bad_quote.problems)
    assert passed([bad_id, bad_quote]) == []


def test_checker_passes_correct_id_and_quote():
    good = check_finding(finding(["P1"], "We hire for curiosity."), 1, SOURCES, CHUNK)
    assert good.status == "passed" and good.problems == [] and good.quote_found_in == ["P1"]
    assert passed([good]) == [good]


def test_checker_ignores_typography_and_whitespace_only():
    # straight apostrophe vs the post's curly one, and collapsed whitespace
    assert check_finding(finding(["P1"], "what you've shipped"), 1, SOURCES, CHUNK).status == "passed"
    assert check_finding(finding(["P2"], "Slow meetings are the worst."), 1, SOURCES, CHUNK).status == "passed"
    assert check_finding(finding(["P1"], '"We hire for curiosity."'), 1, SOURCES, CHUNK).status == "passed"


def test_checker_rejects_changed_wording():
    for quote in ["we hire for curiosity.", "We hire for ... shipped.", "We hire for curiosity!", "  "]:
        assert check_finding(finding(["P1"], quote), 1, SOURCES, CHUNK).status == "failed", quote


def test_checker_rejects_ids_outside_the_chunk_and_missing_ids():
    outside = check_finding(finding(["P2"], "Slow"), 1, SOURCES, {"P1"})
    assert outside.status == "failed" and "P2: not in the chunk the model read" in outside.problems
    assert check_finding(finding([], "We hire"), 1, SOURCES, CHUNK).status == "failed"


def test_checker_one_bad_id_fails_the_whole_finding():
    f = check_finding(finding(["P1", "P99"], "We hire for curiosity."), 1, SOURCES, CHUNK)
    assert f.status == "failed" and f.quote_found_in == ["P1"]


# --- chunking ----------------------------------------------------------------------------

def test_chunks_hold_whole_sources_oldest_first_within_budget():
    sources = [src(n, "word " * 200) for n in range(1, 41)]
    sources.append(Source(id="S1", platform="pasted", kind="pasted", text="Pasted text.", title="a.md"))
    sources.append(src(99, "   "))  # empty: skipped
    chunks = chunk_sources(sources, budget=1000)
    assert len(chunks) > 1
    ids = [i for c in chunks for i in c.source_ids]
    assert sorted(ids) == sorted([s.id for s in sources if s.text.strip()])  # each once, none split
    assert ids[-1] == "S1"  # pasted sources last
    dates = [s.published_at for c in chunks for s in c.sources if s.published_at]
    assert dates == sorted(dates)
    assert all(c.tokens <= 1000 for c in chunks)
    assert [c.number for c in chunks] == list(range(1, len(chunks) + 1))


def test_oversized_source_gets_its_own_chunk():
    chunks = chunk_sources([src(1, "short"), src(2, "x" * 20_000), src(3, "short")], budget=1000)
    assert [c.source_ids for c in chunks] == [["P1"], ["P2"], ["P3"]]


def test_reposts_are_labelled_for_the_model():
    text = format_source(src(1, "Someone else's words", kind="repost"))
    assert 'id="P1"' in text and "not their own words" in text


# --- prompts and estimate ----------------------------------------------------------------

def test_prompts_are_domain_neutral_and_goal_comes_from_input():
    for name in ("extract_system.txt", "extract_user.txt"):
        text = load_prompt(name).lower()
        for word in ("founder", "job", "outreach", "interview", "example-founder"):
            assert word not in text, (name, word)
    chunk = chunk_sources([src(1)], 1000)[0]
    assert "Future AI Founder role" in build_user_prompt(chunk, 1, "I want an interview for the Future AI Founder role")
    assert "<reader_goal>" not in build_user_prompt(chunk, 1, None)


def test_estimate_uses_pricing_and_bounds():
    chunks = chunk_sources([src(n, "word " * 500) for n in range(1, 30)], 2000)
    est = estimate(chunks, "goal")
    assert est.chunks == len(chunks)
    assert est.input_tokens > sum(c.tokens for c in chunks)
    assert est.max_cost == pricing.model_cost("claude-sonnet-5-5", est.input_tokens, est.max_output_tokens)
    assert 0 < est.typical_cost < est.max_cost


# --- through the CLI ---------------------------------------------------------------------

def findings_dir(tmp_path: Path) -> Path:
    return tmp_path / "data" / "people" / "example-founder" / "findings"


def test_saying_no_to_the_model_makes_no_calls(fake_api, tmp_path):
    runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    fake_api.llm.calls.clear()
    result = runner.invoke(app, ["run", "--linkedin", LI], input="n\n")
    assert result.exit_code == 0, result.output
    assert "Estimated cost: about $" in result.output and "at most $" in result.output
    assert "No model calls made" in result.output
    assert fake_api.llm.calls == []


def test_missing_anthropic_key_stops_before_any_model_call(fake_api, tmp_path, monkeypatch):
    runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    fake_api.llm.calls.clear()
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    result = runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    assert result.exit_code == 1 and "ANTHROPIC_API_KEY is not set" in result.output
    assert fake_api.llm.calls == []


def test_large_profile_every_chunk_processed_and_oldest_newest_cited(fake_api, tmp_path):
    """A padded set of 350 posts, chunked small so there are many chunks."""
    fake_api.linkedin = [li_activity(i) for i in range(1, 351)]
    for a in fake_api.linkedin:
        a["text"] = f"Post {a['entityId']}: " + "a long reflection on building things. " * 30
    result = runner.invoke(app, ["run", "--linkedin", LI, "--linkedin-max", "400", "--chunk-tokens", "4000",
                                 "--yes"])
    assert result.exit_code == 0, result.output
    files = sorted(findings_dir(tmp_path).glob("chunk_*.json"))
    assert len(files) == len(fake_api.llm.calls) > 10
    sources = json.loads((tmp_path / "data/people/example-founder/sources/linkedin.json").read_text())
    assert len(sources) == 350
    cited, chunk_sources_seen = set(), []
    for f in files:
        data = json.loads(f.read_text())
        assert data["error"] is None
        chunk_sources_seen += data["source_ids"]
        cited |= {i for fd in data["findings"] if fd["status"] == "passed" for i in fd["source_ids"]}
    assert sorted(chunk_sources_seen) == sorted(s["id"] for s in sources)  # every post went to the model
    oldest = min(sources, key=lambda s: s["published_at"])["id"]
    newest = max(sources, key=lambda s: s["published_at"])["id"]
    assert oldest in cited and newest in cited
    assert "Coverage: passed findings cite posts from" in result.output


def test_findings_saved_with_required_fields_and_bad_ones_flagged(fake_api, tmp_path):
    fake_api.llm.extra = [finding(["P9999"], "LinkedIn post number 1"),
                          finding(["P1"], "This sentence is not in any post")]
    result = runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    assert result.exit_code == 0, result.output
    data = json.loads((findings_dir(tmp_path) / "chunk_01.json").read_text())
    for fd in data["findings"]:
        assert {"category", "claim", "source_ids", "quote", "status", "chunk"} <= fd.keys()
    statuses = {(tuple(fd["source_ids"]), fd["quote"]): fd["status"] for fd in data["findings"]}
    assert statuses[(("P9999",), "LinkedIn post number 1")] == "failed"
    assert statuses[(("P1",), "This sentence is not in any post")] == "failed"
    assert data["passed"] == 150 and data["failed"] == 2
    assert "150 findings passed, 2 failed" in result.output
    assert "1 failed: cited ID doesn't exist" in result.output
    assert "1 failed: quote not in the cited source" in result.output
    runs = list((tmp_path / "data/people/example-founder/runs").glob("*/extraction.json"))
    assert len(runs) == 1 and json.loads(runs[0].read_text())["passed"] == 150


def test_failed_chunk_is_reported_and_others_kept(fake_api, tmp_path):
    fake_api.linkedin = [li_activity(i) for i in range(1, 101)]
    fake_api.llm.fail_chunks = {2}
    result = runner.invoke(app, ["run", "--linkedin", LI, "--chunk-tokens", "500", "--yes"])
    assert result.exit_code == 1
    assert "Chunk 2/" in result.output and "declined" in result.output
    assert "chunks failed (2)" in result.output
    chunk2 = json.loads((findings_dir(tmp_path) / "chunk_02.json").read_text())
    assert chunk2["error"] and chunk2["findings"] == []
    assert json.loads((findings_dir(tmp_path) / "chunk_01.json").read_text())["passed"] > 0


def test_rerun_replaces_old_chunk_files(fake_api, tmp_path):
    runner.invoke(app, ["run", "--linkedin", LI, "--chunk-tokens", "500", "--yes"])
    assert len(list(findings_dir(tmp_path).glob("chunk_*.json"))) > 1
    runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    assert [p.name for p in findings_dir(tmp_path).glob("chunk_*.json")] == ["chunk_01.json"]


def test_token_estimate_leans_high():
    assert estimate_tokens("a" * 350) == 100
