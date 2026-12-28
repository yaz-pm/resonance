"""Publishing a sample: only approved people, and only quotes that are really in their sources."""

import importlib.util
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance.cli import app

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("export_sample", ROOT / "scripts" / "export_sample.py")
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)

ENTRY = {"id": "sample", "person": "made-up", "name": "Made Up", "about": "Founder", "kind": "fictional",
         "note": "Invented.", "full_text": True}


@pytest.fixture
def site(fake_api, tmp_path):
    (tmp_path / "about_me.md").write_text("I fixed a broken intake process.")
    args = []
    for n in range(1, 5):
        post = tmp_path / f"2026-01-0{n}-linkedin.md"
        post.write_text(f"Post number {n} is about fixing things.")
        args += ["--paste", str(post)]
    result = CliRunner().invoke(app, ["run", *args, "--name", "made-up", "--goal", "A call", "--yes"])
    assert result.exit_code == 0, result.output
    root = tmp_path / "site"
    (root / "examples").mkdir(parents=True)
    (root / "examples" / "samples.json").write_text(json.dumps([ENTRY]))
    return root


def test_export_writes_the_page_data_and_the_report(site):
    bundle = json.loads(exporter.export("sample", root=site).read_text())
    assert bundle["check"]["quotes_matched"] == 4 and bundle["check"]["quotes_dropped"] == 0
    assert exporter._ids_in(bundle) == set(bundle["sources"])  # every number on the page opens a source
    assert bundle["sources"]["S1"]["label"] == "LinkedIn post" and bundle["sources"]["S1"]["date"] == "2026-01-01"
    assert json.loads((site / "docs/samples/index.json").read_text()) == [
        {"id": "sample", "name": "Made Up", "kind": "fictional"}]
    assert (site / "examples/sample/report.md").read_text().startswith("> Invented.")


def test_people_not_on_the_list_are_refused(site):
    with pytest.raises(exporter.ExportError, match="can't be published"):
        exporter.export("someone-private", root=site)
    assert not (site / "docs").exists()


def test_full_posts_stay_out_unless_allowed(site):
    (site / "examples" / "samples.json").write_text(json.dumps([{**ENTRY, "full_text": False}]))
    bundle = json.loads(exporter.export("sample", root=site).read_text())
    assert all(s["text"] is None and s["quotes"] for s in bundle["sources"].values())


def test_a_real_persons_sample_has_no_simulated_reactions(site):
    (site / "examples" / "samples.json").write_text(json.dumps([{**ENTRY, "kind": "public", "full_text": False}]))
    bundle = json.loads(exporter.export("sample", root=site).read_text())
    assert not {"world", "gut", "picked", "versions", "stop_reason"} & bundle.keys()
    assert exporter._ids_in(bundle) == set(bundle["sources"]) and len(bundle["drafts"]) == 3
    report = (site / "examples/sample/report.md").read_text()
    assert "## Drafts" in report and "## Critique" not in report and "Critique:" not in report
    assert f"{bundle['check']['citations_in_report']} citations, every one" in report


def test_hand_corrections_are_applied_and_listed(site):
    entry = {**ENTRY, "kind": "public", "full_text": False}
    (site / "examples" / "samples.json").write_text(json.dumps([entry]))
    first = json.loads(exporter.export("sample", root=site).read_text())
    old = first["match"]["gap"]["gap"]
    fix = {"from": old, "to": "A clearer \"gap\".", "why": "Unclear."}
    (site / "examples" / "samples.json").write_text(json.dumps([{**entry, "corrections": [fix]}]))
    bundle = json.loads(exporter.export("sample", root=site).read_text())
    assert bundle["match"]["gap"]["gap"] == fix["to"] and bundle["corrections"] == [fix]
    report = (site / "examples/sample/report.md").read_text()
    assert "## Corrected by hand" in report and "### What they push back on" in report and "Pet peeves" not in report
    (site / "examples" / "samples.json").write_text(json.dumps([{**entry, "corrections": [{**fix, "from": "Not there"}]}]))
    with pytest.raises(exporter.ExportError, match="exactly one place"):
        exporter.export("sample", root=site)


def test_a_quote_that_isnt_in_its_source_stops_the_export(site, tmp_path):
    path = next((tmp_path / "data/people/made-up/findings").glob("*.json"))
    data = json.loads(path.read_text())
    data["findings"][0]["citations"][0]["quote"] = "Never said this."
    path.write_text(json.dumps(data))
    with pytest.raises(exporter.ExportError, match="isn't in its source"):
        exporter.export("sample", root=site)


def test_the_published_page_lists_only_approved_samples():
    approved = {e["id"] for e in json.loads((ROOT / "examples" / "samples.json").read_text())}
    published = {p.stem for p in (ROOT / "docs" / "samples").glob("*.json")} - {"index"}
    assert published <= approved
