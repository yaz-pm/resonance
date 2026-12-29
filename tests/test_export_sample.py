"""Publishing a sample: only approved people, and only quotes that are really in their sources."""

import importlib.util
import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from resonance.cli import app
from resonance.models import Flag

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("export_sample", ROOT / "scripts" / "export_sample.py")
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)

ENTRY = {"id": "sample", "person": "made-up", "name": "Made Up", "about": "Founder", "critique_label": "Predicted reaction",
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
        {"id": "sample", "name": "Made Up"}]
    assert (site / "examples/sample/report.md").read_text().startswith("> Invented.")


def test_people_not_on_the_list_are_refused(site):
    with pytest.raises(exporter.ExportError, match="can't be published"):
        exporter.export("someone-private", root=site)
    assert not (site / "docs").exists()


def test_full_posts_stay_out_unless_allowed(site):
    (site / "examples" / "samples.json").write_text(json.dumps([{**ENTRY, "full_text": False}]))
    bundle = json.loads(exporter.export("sample", root=site).read_text())
    assert all(s["text"] is None and s["quotes"] for s in bundle["sources"].values())


def test_a_sample_shows_rules_but_no_guesses_about_their_day(site):
    (site / "examples" / "samples.json").write_text(json.dumps([{**ENTRY, "full_text": False}]))
    bundle = json.loads(exporter.export("sample", root=site).read_text())
    assert "world" not in bundle and bundle["message"] is None and bundle["rules"]
    assert exporter._ids_in(bundle) == set(bundle["sources"])
    report = (site / "examples/sample/report.md").read_text()
    assert "### Their rules" in report and "## Their world" not in report and "_(unknown" not in report
    assert f"{bundle['check']['citations_in_report']} citations, every one" in report


def test_old_drafts_are_never_exported(site, tmp_path):
    run = next((tmp_path / "data/people/made-up/runs").iterdir())
    saved = json.loads((run / "match.json").read_text())
    saved["drafts"] = [{"strategy": "Proof of work", "subject": "Secret subject", "body": "Secret body"}]
    (run / "match.json").write_text(json.dumps(saved))
    text = exporter.export("sample", root=site).read_text() + (site / "examples/sample/report.md").read_text()
    assert "Secret" not in text and "Proof of work" not in text


def critique_site(site, tmp_path, fake_api, edit):
    """Critique a message on the corrected copy, copy the run back, and point the sample at it."""
    copy = tmp_path / "copy"
    person = exporter.corrected_copy("sample", copy, root=site)
    (tmp_path / "mine.md").write_text("Subject: Hello\n\nI fixed a broken intake process. Could we talk?")
    fake_api.llm.critic_edit = {"critique": edit}
    result = CliRunner().invoke(app, ["critique", "made-up", "--draft", str(tmp_path / "mine.md"), "--yes"],
                                env={"RESONANCE_DATA_DIR": str(copy)})
    assert result.exit_code == 0, result.output
    run = next(d for d in (person / "runs").iterdir() if (d / "critique.json").is_file())
    shutil.copytree(run, tmp_path / "data/people/made-up/runs" / run.name)
    (site / "examples" / "samples.json").write_text(json.dumps([{**ENTRY, "critique_run": run.name}]))


def third_person(c):
    ids = c.changes[0].source_ids
    c.subject_reaction, c.opening_reaction = "They would likely open it.", 'The line "I fixed" is concrete.'
    c.first_look_source_ids, c.verdict_source_ids = ids, ids + ["P999"]
    c.verdict_reason, c.changes[0].why = "The bridge is thin for them.", "Too generic for them."
    c.flags.append(Flag(kind="unclear wording", location="subject", severity="Low", issue="Vague.", source_ids=[]))
    return c


def test_a_predicted_reaction_is_labelled_and_every_point_has_a_source(site, tmp_path, fake_api):
    critique_site(site, tmp_path, fake_api, third_person)
    bundle = json.loads(exporter.export("sample", root=site).read_text())
    m = bundle["message"]
    assert m["label"] == "Predicted reaction" and m["draft"]["subject"] == "Hello" and m["left_out"] == 1
    assert [g["title"] for g in m["groups"]] == ["Would they reply?", "First two seconds", "Closer read", "Problems",
                                                 "Suggested changes"]
    assert all(p["source_ids"] for g in m["groups"] for p in g["points"])
    assert exporter._ids_in(bundle) == set(bundle["sources"])
    report = (site / "examples/sample/report.md").read_text()
    assert "## Predicted reaction" in report and "Vague." not in report and "P999" not in report
    assert f"{bundle['check']['citations_in_report']} citations, every one" in report


def test_a_critique_correction_is_applied_listed_and_drops_its_source(site, tmp_path, fake_api):
    critique_site(site, tmp_path, fake_api, third_person)
    path = site / "examples" / "samples.json"
    entry = json.loads(path.read_text())[0]
    before = json.loads(exporter.export("sample", root=site).read_text())["message"]
    source = before["groups"][0]["points"][0]["source_ids"][0]
    fix = {"from": "The bridge is thin", "to": "The link is thin", "drop": [source], "why": "Clearer."}
    path.write_text(json.dumps([{**entry, "critique_corrections": [fix]}]))
    bundle = json.loads(exporter.export("sample", root=site).read_text())
    assert bundle["corrections"][0]["why"] == "Clearer." and "The bridge is thin" not in json.dumps(bundle["message"])
    assert bundle["message"]["left_out"] == before["left_out"] + 1  # its only source went, so the point went
    path.write_text(json.dumps([{**entry, "critique_corrections": [{**fix, "from": "Not there"}]}]))
    with pytest.raises(exporter.ExportError, match="exactly one place"):
        exporter.export("sample", root=site)


def test_a_correction_can_change_sources_and_remove_a_suggestion(site, tmp_path, fake_api):
    critique_site(site, tmp_path, fake_api, third_person)
    path = site / "examples" / "samples.json"
    entry = json.loads(path.read_text())[0]
    before = json.loads(exporter.export("sample", root=site).read_text())
    points = before["profile"][1]["points"]
    last, new = points[3], points[0]["source_ids"][0]  # the fake talking points repeat only the first three
    rewrite = next(g for g in before["message"]["groups"] if g["title"] == "Suggested changes")["points"][0]["try"]
    entry["corrections"] = [{"from": last["text"], "drop": last["source_ids"], "add": [new], "why": "Better source."}]
    entry["critique_corrections"] = [{"from": rewrite, "remove": True, "why": "Out of date."}]
    path.write_text(json.dumps([entry]))
    after = json.loads(exporter.export("sample", root=site).read_text())
    assert after["profile"][1]["points"][3] == {**last, "source_ids": [new]}
    assert all(g["title"] != "Suggested changes" for g in after["message"]["groups"])
    assert [c["what"].split()[-2:] for c in after["corrections"]] == [["were", "changed."], ["was", "removed."]]


def test_a_private_correction_is_listed_without_the_detail(site, tmp_path):
    before = json.loads(exporter.export("sample", root=site).read_text())
    secret = before["profile"][1]["points"][3]["text"]
    fix = {"from": secret, "to": "Something shorter.", "why": "Personal."}
    (tmp_path / "data/people/made-up/private_corrections.json").write_text(json.dumps([fix]))
    text = exporter.export("sample", root=site).read_text() + (site / "examples/sample/report.md").read_text()
    assert secret not in text and text.count("A detail about the writer was left out.") == 2


def test_a_reaction_in_the_first_person_is_refused(site, tmp_path, fake_api):
    def edit(c):
        c = third_person(c)
        c.verdict_reason = "I'd skip this one."
        return c
    critique_site(site, tmp_path, fake_api, edit)
    with pytest.raises(exporter.ExportError, match="speaks in the first person"):
        exporter.export("sample", root=site)


def test_a_rule_resting_on_someone_elses_view_can_be_removed(site):
    entry = {**ENTRY, "full_text": False}
    rule = json.loads(exporter.export("sample", root=site).read_text())["rules"][0]["text"]
    fix = {"rule": rule, "keep": [], "why": "A guest's view."}
    (site / "examples" / "samples.json").write_text(json.dumps([{**entry, "rule_corrections": [fix]}]))
    bundle = json.loads(exporter.export("sample", root=site).read_text())
    assert bundle["rules"] == [] and bundle["corrections"][0]["why"] == "A guest's view."
    (site / "examples" / "samples.json").write_text(json.dumps([{**entry, "rule_corrections": [{**fix, "rule": "No such"}]}]))
    with pytest.raises(exporter.ExportError, match="doesn't fit a saved rule"):
        exporter.export("sample", root=site)


def test_hand_corrections_are_applied_and_listed(site):
    entry = {**ENTRY, "full_text": False}
    (site / "examples" / "samples.json").write_text(json.dumps([entry]))
    first = json.loads(exporter.export("sample", root=site).read_text())
    old = first["points"]["lead_angle"]["angle"]
    fix = {"from": old, "to": "A clearer \"lead\".", "why": "Unclear."}
    (site / "examples" / "samples.json").write_text(json.dumps([{**entry, "corrections": [fix]}]))
    bundle = json.loads(exporter.export("sample", root=site).read_text())
    assert bundle["points"]["lead_angle"]["angle"] == fix["to"] and bundle["corrections"][0]["why"] == "Unclear."
    report = (site / "examples/sample/report.md").read_text()
    assert "## Corrected by hand" in report and "### What they push back on" in report and "Pet peeves" not in report
    (site / "examples" / "samples.json").write_text(json.dumps([{**entry, "corrections": [{**fix, "from": "Not there"}]}]))
    with pytest.raises(exporter.ExportError, match="exactly one place"):
        exporter.export("sample", root=site)


def test_rules_the_person_never_stated_are_labelled(site):
    (site / "examples" / "samples.json").write_text(json.dumps([{**ENTRY, "rules_note": "Inferred from their posts.", "intro": "What this is."}]))
    bundle = json.loads(exporter.export("sample", root=site).read_text())
    assert bundle["rules_note"] == "Inferred from their posts."
    assert bundle["intro"] == "What this is."
    assert "### Their rules\n\n_Inferred from their posts._" in (site / "examples/sample/report.md").read_text()


def test_the_writers_biggest_gap_is_never_exported(site, tmp_path):
    run = next((tmp_path / "data/people/made-up/runs").iterdir())
    gap = json.loads((run / "match.json").read_text())["gap"]
    page = exporter.export("sample", root=site).read_text()
    report = (site / "examples/sample/report.md").read_text()
    assert "gap" not in json.loads(page)["points"] and "Biggest gap" in (run / "report.md").read_text()
    assert "Biggest gap" not in report and gap["how_to_handle"] not in page + report and "## Sources" in report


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
