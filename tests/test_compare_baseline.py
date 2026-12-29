"""The baseline script's offline parts: the prompts, the cost math and reading the report back."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("compare_baseline", ROOT / "scripts" / "compare_baseline.py")
cb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cb)


def test_the_research_prompt_never_holds_the_writers_description():
    text = cb.prompt("research", name="A Person", about="a newsletter", goal="Ask for advice", today="2026-12-28", profiles="https://x.test/a")
    assert "A Person" in text and "Ask for advice" in text and "about_me" not in text
    assert "<about_me>\nI built it." in cb.prompt("brief", about_me="I built it.")


def test_cost_counts_cached_tokens_and_searches():
    usage = {"input_tokens": 1_000_000, "cache_read_input_tokens": 1_000_000, "cache_creation_input_tokens": 100_000,
             "output_tokens": 50_000, "server_tool_use": {"web_search_requests": 10}}
    assert round(cb.cost(usage), 2) == 4.0 + 0.2 + 0.5 + 1.0 + 0.1


def test_the_report_is_read_back_claim_by_claim():
    text = ("## Bridge\n- THEM: they like data | YOU: you have some [source: https://a.test/1, 2026-12-01; https://b.test/2, undated]\n"
            "## Values\n- No source here\nnot a bullet\n## Something else\n- ignored\n")
    assert cb.parse_report(text) == [
        {"section": "Bridge", "text": "THEM: they like data | YOU: you have some",
         "sources": [["https://a.test/1", "2026-12-01"], ["https://b.test/2", "undated"]]},
        {"section": "Values", "text": "No source here", "sources": []}]


def test_nothing_is_sent_without_confirm(monkeypatch, capsys, tmp_path):
    monkeypatch.setitem(sys.modules, "anthropic", None)  # importing it would fail
    monkeypatch.setattr(sys, "argv", ["x", "lenny-rachitsky", "--goal", "g", "--profiles", "p", "--out", str(tmp_path / "o")])
    cb.main()
    assert "Nothing sent" in capsys.readouterr().out and not (tmp_path / "o").exists()
