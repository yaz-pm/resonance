"""The fancy terminal output changes only the look: same figures, same questions, same files."""

import json

from rich.console import Console
from typer.testing import CliRunner

from resonance import ui
from resonance.cli import app

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"
GOAL = "I want a call"


def fancy(monkeypatch):
    monkeypatch.setattr(ui, "console", lambda: Console(force_terminal=True, width=140, highlight=False))


def setup_about(tmp_path):
    (tmp_path / "about_me.md").write_text("I fixed a broken intake process.")


def test_estimate_table_has_the_same_figures_and_still_asks(fake_api, tmp_path, monkeypatch):
    setup_about(tmp_path)
    runner.invoke(app, ["run", "--linkedin", LI], input="y\nn\n")
    args = ["run", "--linkedin", LI, "--goal", GOAL]
    plain = runner.invoke(app, args, input="n\n").output
    fancy(monkeypatch)
    pretty = runner.invoke(app, args, input="n\n").output
    total = plain.split("Estimated cost: about $")[1].split(",")[0]
    worst = plain.split("Estimated cost: about ")[1].split("at most $")[1].split(" ")[0]
    row = next(line for line in pretty.splitlines() if "Estimated cost" in line)
    assert f"${total}" in row and f"${worst}" in row
    assert pretty.count("Go ahead?") == 1 and "Nothing charged" in pretty
    assert fake_api.llm.calls == []


def test_fancy_run_finishes_and_writes_the_same_files(fake_api, tmp_path, monkeypatch):
    setup_about(tmp_path)
    fancy(monkeypatch)
    result = runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL], input="y\ny\n")
    assert result.exit_code == 0, result.output
    assert result.output.count("Go ahead?") == 2 and "Most credits" in result.output
    run = next((tmp_path / "data/people/example-founder/runs").iterdir())
    assert {"report.md", "run.json", "critique.json", "quotes.json"} <= {p.name for p in run.iterdir()}
    assert f"${json.loads((run / 'run.json').read_text())['total_cost_usd']:.2f}" in result.output
    drafted = runner.invoke(app, ["draft", "example-founder", "--goal", GOAL], input="n\n")
    assert "Match and drafts" in drafted.output and drafted.output.count("Go ahead?") == 1


def test_a_failed_step_gets_a_cross_not_a_tick(fake_api, tmp_path, monkeypatch):
    setup_about(tmp_path)
    fake_api.llm.fail_steps = {"profile"}
    fancy(monkeypatch)
    result = runner.invoke(app, ["run", "--linkedin", LI, "--goal", GOAL, "--yes"])
    assert result.exit_code == 1
    assert "✗" in result.output and "✓" not in result.output


def test_demo_trim_keeps_every_word_and_shortens_the_wait():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parent.parent / "scripts" / "record_demo.py"
    spec = importlib.util.spec_from_file_location("record_demo", path)
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    events = [[0.0, "o", "$ cmd"], [0.4, "o", "Go ahead?"], [30.0, "o", "y"], [200.0, "o", "working"], [330.0, "o", "Run saved"]]
    out = demo.trim(events)
    assert "".join(e[2] for e in out) == "".join(e[2] for e in events)
    assert [e[0] for e in out] == sorted(e[0] for e in out) and out[-1][0] < 30
