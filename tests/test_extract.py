"""YAS-7 acceptance criteria: chunking, the citation checker, the cost prompt and saved findings.
Uses the fake Claude in conftest.py, so no model calls are made."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance import pricing
from resonance.checker import check_finding, passed
from resonance.chunking import chunk_sources, estimate_tokens, format_source
from resonance.cli import app
from resonance.extract import build_user_prompt, estimate, load_prompt
from resonance.models import Citation, ExtractedFinding, ExtractionResult, Source
from tests.conftest import li_activity

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"


def src(n: int, text: str | None = None, **kw) -> Source:
    return Source(id=f"P{n}", platform="linkedin", text=text if text is not None else f"Post {n} says something.",
                  published_at=f"2026-01-{(n % 28) + 1:02d}T00:00:00+00:00", **kw)


def finding(*cites, category="value", basis="own", view="own", whose="") -> ExtractedFinding:
    """finding(("P1", "a quote"), ("P2", "another")): one citation per pair."""
    return ExtractedFinding(category=category, claim="A claim.", basis=basis,
                            citations=[Citation(source_id=s, quote=q, view=view, whose=whose) for s, q in cites])


SOURCES = {s.id: s for s in [
    src(1, "We hire for curiosity. Credentials matter less than what you’ve shipped."),
    src(2, "Slow   meetings\nare the worst."),
]}
CHUNK = {"P1", "P2"}


# --- checker -----------------------------------------------------------------------------

def test_checker_flags_nonexistent_id_and_missing_quote():
    bad_id = check_finding(finding(("P99", "We hire for curiosity.")), 1, SOURCES, CHUNK)
    bad_quote = check_finding(finding(("P1", "We only hire from top schools.")), 1, SOURCES, CHUNK)
    assert bad_id.status == "failed" and "P99: no such source" in bad_id.problems
    assert bad_quote.status == "failed" and "P1: quote not found in this source" in bad_quote.problems
    assert passed([bad_id, bad_quote]) == []


def test_checker_passes_correct_id_and_quote():
    good = check_finding(finding(("P1", "We hire for curiosity.")), 1, SOURCES, CHUNK)
    assert good.status == "passed" and good.problems == [] and good.source_ids == ["P1"]
    assert all(c.ok for c in good.citations)
    assert passed([good]) == [good]


def test_a_bad_citation_is_dropped_and_the_finding_keeps_the_good_ones():
    # the gap the live run found: a second ID whose post doesn't contain the quote
    f = check_finding(finding(("P1", "We hire for curiosity."), ("P2", "We hire for curiosity.")),
                      1, SOURCES, CHUNK)
    assert f.status == "passed"
    assert f.source_ids == ["P1"] and [c.source_id for c in f.citations] == ["P1"]
    assert [c.source_id for c in f.dropped_citations] == ["P2"] and not f.dropped_citations[0].ok
    assert f.problems == ["P2: quote not found in this source"]
    both = check_finding(finding(("P1", "We hire for curiosity."), ("P2", "Slow meetings are the worst.")),
                         1, SOURCES, CHUNK)
    assert both.status == "passed" and both.source_ids == ["P1", "P2"] and both.dropped_citations == []


def test_finding_fails_only_when_no_citation_holds_up():
    f = check_finding(finding(("P99", "x"), ("P1", "Not in the post.")), 1, SOURCES, CHUNK)
    assert f.status == "failed" and f.source_ids == [] and len(f.dropped_citations) == 2
    assert passed([f]) == []


def test_checker_ignores_typography_and_whitespace_only():
    # straight apostrophe vs the post's curly one, and collapsed whitespace
    assert check_finding(finding(("P1", "what you've shipped")), 1, SOURCES, CHUNK).status == "passed"
    assert check_finding(finding(("P2", "Slow meetings are the worst.")), 1, SOURCES, CHUNK).status == "passed"
    assert check_finding(finding(("P1", '"We hire for curiosity."')), 1, SOURCES, CHUNK).status == "passed"


def test_checker_rejects_changed_wording():
    for quote in ["we hire for curiosity.", "We hire for ... shipped.", "We hire for curiosity!", "  "]:
        assert check_finding(finding(("P1", quote)), 1, SOURCES, CHUNK).status == "failed", quote


def test_checker_rejects_ids_outside_the_chunk_and_missing_citations():
    outside = check_finding(finding(("P2", "Slow")), 1, SOURCES, {"P1"})
    assert outside.status == "failed" and "P2: not in the chunk the model read" in outside.problems
    none = check_finding(finding(), 1, SOURCES, CHUNK)
    assert none.status == "failed" and none.problems == ["no source cited"]


def test_nonexistent_id_never_reaches_later_steps():
    f = check_finding(finding(("P1", "We hire for curiosity."), ("P99", "anything")), 1, SOURCES, CHUNK)
    assert f.status == "passed" and "P99" not in f.source_ids
    assert "P99: no such source" in f.problems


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
        for word in ("founder", "job", "outreach", "interview"):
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
    extraction_calls = [c for c in fake_api.llm.calls if c["output_type"] == "ExtractionResult"]
    assert len(files) == len(extraction_calls) > 10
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
    fake_api.llm.extra = [finding(("P9999", "LinkedIn post number 1")),
                          finding(("P1", "This sentence is not in any post"))]
    result = runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    assert result.exit_code == 0, result.output
    data = json.loads((findings_dir(tmp_path) / "chunk_01.json").read_text())
    for fd in data["findings"]:
        assert {"category", "claim", "source_ids", "citations", "status", "chunk"} <= fd.keys()
        assert all({"source_id", "quote", "ok"} <= c.keys() for c in fd["citations"])
    statuses = {(c["source_id"], c["quote"]): fd["status"]
                for fd in data["findings"] for c in fd["citations"] + fd["dropped_citations"]}
    assert statuses[("P9999", "LinkedIn post number 1")] == "failed"
    assert statuses[("P1", "This sentence is not in any post")] == "failed"
    assert data["passed"] == 150 and data["failed"] == 2
    assert "150 findings passed, 2 failed" in result.output
    assert "1 dropped: cited ID doesn't exist" in result.output
    assert "1 dropped: quote not in the cited source" in result.output
    runs = list((tmp_path / "data/people/example-founder/runs").glob("*/run.json"))
    assert len(runs) == 1 and json.loads(runs[0].read_text())["extraction"]["passed"] == 150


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


# --- refusal fallback (Anthropic's recommended setup for Sonnet 5.5) ---------------------

class _Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _StubStream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.msg


class _StubClient:
    """Shaped like anthropic.Anthropic for the one call AnthropicLLM makes."""

    def __init__(self, msg):
        self.kwargs = None
        outer = self

        class _Messages:
            def stream(self, **kwargs):
                outer.kwargs = kwargs
                return _StubStream(msg)

        self.beta = _Obj(messages=_Messages())


def _msg(stop_reason="end_turn", model="claude-sonnet-5-5", iterations=None, content=(), category=None):
    usage = _Obj(input_tokens=1000, output_tokens=500, iterations=iterations)
    return _Obj(stop_reason=stop_reason, model=model, usage=usage, content=list(content),
                stop_details=_Obj(category=category) if category else None,
                parsed_output=ExtractionResult(findings=[]) if stop_reason == "end_turn" else None)


def test_requests_use_server_side_fallback():
    from resonance.extract import FALLBACK_BETA, AnthropicLLM
    client = _StubClient(_msg())
    reply = AnthropicLLM(client).call(model="claude-sonnet-5-5", system="s", user="u", max_tokens=100,
                                      effort="high", output_type=ExtractionResult)
    assert client.kwargs["fallbacks"] == "default" and client.kwargs["betas"] == [FALLBACK_BETA]
    assert client.kwargs["model"] == "claude-sonnet-5-5"
    assert reply.error is None and not reply.fell_back
    assert reply.cost("claude-sonnet-5-5") == pricing.model_cost("claude-sonnet-5-5", 1000, 500)


def test_fallback_reply_is_priced_per_model_and_flagged():
    from resonance.extract import AnthropicLLM
    iterations = [_Obj(type="message", model="claude-sonnet-5-5", input_tokens=1000, output_tokens=40),
                  _Obj(type="fallback_message", model="claude-sonnet-5", input_tokens=1000, output_tokens=500)]
    msg = _msg(model="claude-sonnet-5", iterations=iterations, content=[_Obj(type="fallback")])
    reply = AnthropicLLM(_StubClient(msg)).call(model="claude-sonnet-5-5", system="s", user="u",
                                                max_tokens=100, effort="high", output_type=ExtractionResult)
    assert reply.fell_back and reply.served_by == "claude-sonnet-5" and reply.error is None
    assert (reply.input_tokens, reply.output_tokens) == (2000, 540)
    assert reply.cost("claude-sonnet-5-5") == pytest.approx(
        pricing.model_cost("claude-sonnet-5-5", 1000, 40) + pricing.model_cost("claude-sonnet-5", 1000, 500))


def test_refusal_not_covered_by_fallback_is_an_error():
    from resonance.extract import AnthropicLLM
    reply = AnthropicLLM(_StubClient(_msg(stop_reason="refusal", category="general_harms"))).call(
        model="claude-sonnet-5-5", system="s", user="u", max_tokens=100, effort="high", output_type=ExtractionResult)
    assert reply.result is None and "declined" in reply.error and "general_harms" in reply.error


def test_unknown_model_is_priced_at_the_highest_known_rate():
    assert pricing.model_cost("claude-new-thing", 1_000_000, 1_000_000) == pricing.model_cost(
        "claude-opus-5-5", 1_000_000, 1_000_000)


def test_fallback_chunk_is_reported_and_saved(fake_api, tmp_path):
    fake_api.linkedin = [li_activity(i) for i in range(1, 101)]
    fake_api.llm.fallback_chunks = {2}
    result = runner.invoke(app, ["run", "--linkedin", LI, "--chunk-tokens", "500", "--yes"])
    assert result.exit_code == 0, result.output
    assert "Chunk 2/" in result.output and "claude-sonnet-5 finished it" in result.output
    assert "Fallback model used for chunk(s) 2." in result.output
    chunk2 = json.loads((findings_dir(tmp_path) / "chunk_02.json").read_text())
    assert chunk2["fell_back"] is True and chunk2["served_by"] == "claude-sonnet-5" and chunk2["passed"] > 0


def test_partly_cited_finding_survives_through_the_cli(fake_api, tmp_path):
    fake_api.llm.extra = [finding(("P1", "LinkedIn post number 1"), ("P2", "LinkedIn post number 1"))]
    result = runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    assert result.exit_code == 0, result.output
    assert "151 findings passed, 0 failed" in result.output
    assert "1 citations dropped; 1 passed findings kept only the citations that held up." in result.output
    data = json.loads((findings_dir(tmp_path) / "chunk_01.json").read_text())
    trimmed = [fd for fd in data["findings"] if fd["dropped_citations"]]
    assert len(trimmed) == 1 and trimmed[0]["source_ids"] == ["P1"]
    assert trimmed[0]["dropped_citations"][0]["problem"] == "P2: quote not found in this source"
    run = json.loads(next((tmp_path / "data/people/example-founder/runs").glob("*/run.json")).read_text())
    assert run["extraction"]["dropped_citations"] == 1 and run["extraction"]["findings_with_dropped_citations"] == 1


class _FlakyClient:
    """Fails mid-stream (status 200) `fails` times, then answers."""

    def __init__(self, msg, fails, status=200):
        import anthropic
        import httpx
        self.calls = 0
        outer = self

        class _Messages:
            def stream(self, **kwargs):
                outer.calls += 1
                if outer.calls <= fails:
                    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
                    raise anthropic.APIStatusError("overloaded", response=httpx.Response(status, request=req),
                                                   body=None)
                return _StubStream(msg)

        self.beta = _Obj(messages=_Messages())


def test_a_mid_stream_error_is_retried_once(monkeypatch):
    from resonance import extract
    monkeypatch.setattr(extract, "STREAM_RETRY_SECONDS", 0)
    client = _FlakyClient(_msg(), fails=1)
    reply = extract.AnthropicLLM(client).call(model="claude-sonnet-5-5", system="s", user="u", max_tokens=100,
                                              effort="high", output_type=ExtractionResult)
    assert client.calls == 2 and reply.error is None

    client = _FlakyClient(_msg(), fails=2)
    reply = extract.AnthropicLLM(client).call(model="claude-sonnet-5-5", system="s", user="u", max_tokens=100,
                                              effort="high", output_type=ExtractionResult)
    assert client.calls == 2 and reply.error == "API error 200"

    client = _FlakyClient(_msg(), fails=1, status=400)  # a real rejection isn't retried
    extract.AnthropicLLM(client).call(model="claude-sonnet-5-5", system="s", user="u", max_tokens=100,
                                      effort="high", output_type=ExtractionResult)
    assert client.calls == 1
