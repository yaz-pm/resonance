"""YAS-6 acceptance criteria, against a fake Social Fetch API."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from resonance.cli import app, estimate_credits, parse_linkedin, parse_x
from tests.conftest import FOUNDER_ID, li_activity

runner = CliRunner()
LI = "https://www.linkedin.com/in/example-founder/"
X = "https://x.com/founder"


def person_dir(tmp_path: Path, slug: str = "example-founder") -> Path:
    return tmp_path / "data" / "people" / slug


def load(path: Path):
    return json.loads(path.read_text())


# --- input parsing and estimates ---------------------------------------------------------

@pytest.mark.parametrize("value", ["https://www.linkedin.com/in/example-founder/", "linkedin.com/in/example-founder",
                                   "example-founder/", "in/example-founder", "example-founder"])
def test_parse_linkedin(value):
    assert parse_linkedin(value) == "example-founder"


@pytest.mark.parametrize("value", ["https://x.com/founder", "https://twitter.com/founder/", "@founder", "founder"])
def test_parse_x(value):
    assert parse_x(value) == "founder"


def test_parse_x_rejects_garbage():
    with pytest.raises(typer.BadParameter):
        parse_x("not a handle!")


def test_estimate_credits_uses_caps():
    est = estimate_credits(True, True, need_resolve=True, linkedin_cap=200, x_cap=300)
    assert est == {"linkedin": 3 + 2 * 3, "x": 3 * 2}
    assert estimate_credits(True, False, need_resolve=False, linkedin_cap=50, x_cap=300) == {"linkedin": 3}


# --- confirmation ------------------------------------------------------------------------

def test_saying_no_spends_nothing(fake_api, tmp_path):
    result = runner.invoke(app, ["run", "--linkedin", LI, "--x", X], input="n\n")
    assert result.exit_code == 0, result.output
    assert "at most" in result.output and "credits" in result.output
    assert "No credits spent" in result.output
    assert fake_api.requests == []
    assert not person_dir(tmp_path).exists()


def test_missing_key_stops_before_any_call(fake_api, monkeypatch):
    monkeypatch.delenv("SOCIALFETCH_API_KEY")
    result = runner.invoke(app, ["run", "--linkedin", LI])
    assert result.exit_code == 1
    assert "SOCIALFETCH_API_KEY" in result.output
    assert fake_api.requests == []


# --- fetch, IDs, cache, refresh ----------------------------------------------------------

def test_fetch_saves_posts_with_stable_ids(fake_api, tmp_path):
    result = runner.invoke(app, ["run", "--linkedin", LI, "--x", X], input="y\n")
    assert result.exit_code == 0, result.output
    d = person_dir(tmp_path)
    li, x = load(d / "sources" / "linkedin.json"), load(d / "sources" / "x.json")
    assert len(li) == 150 and len(x) == 50
    ids = [s["id"] for s in li + x]
    assert ids == [f"P{i}" for i in range(1, 201)]  # unique, sequential across platforms
    for s in li + x:
        assert s["url"] and s["published_at"] and s["text"]
    assert li[0]["published_at"] < li[-1]["published_at"]  # oldest gets the lowest number
    person = load(d / "person.json")
    assert person["linkedin_entity_id"] == FOUNDER_ID and person["name"] == "Example Founder"
    log = [json.loads(line) for line in (d / "fetch_log.jsonl").read_text().splitlines()]
    assert sum(entry["credits"] for entry in log) == 3 + 3 + 3 + 2  # resolve + 2 LI pages + 1 X page
    assert "credits charged" in result.output


def test_cache_means_no_second_fetch(fake_api, tmp_path):
    runner.invoke(app, ["run", "--linkedin", LI, "--x", X, "--yes"])
    calls_after_first = len(fake_api.requests)
    result = runner.invoke(app, ["run", "--linkedin", LI, "--x", X])  # no --yes: must not even ask
    assert result.exit_code == 0, result.output
    assert len(fake_api.requests) == calls_after_first
    assert "using 150 saved posts (no fetch)" in result.output
    assert "Go ahead?" not in result.output


def test_refresh_keeps_ids_and_adds_new(fake_api, tmp_path):
    runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    before = {s["platform_id"]: s["id"] for s in load(person_dir(tmp_path) / "sources" / "linkedin.json")}
    fake_api.linkedin = [li_activity(i) for i in (151, 152)] + fake_api.linkedin  # two newer posts
    calls_before = len(fake_api.requests)
    result = runner.invoke(app, ["run", "--linkedin", LI, "--refresh", "--yes"])
    assert result.exit_code == 0, result.output
    after = {s["platform_id"]: s["id"] for s in load(person_dir(tmp_path) / "sources" / "linkedin.json")}
    assert all(after[pid] == sid for pid, sid in before.items())
    assert after["li-151"] == "P151" and after["li-152"] == "P152"
    # entity ID is cached, so a refresh doesn't pay for the lookup again
    assert not any(r.url.path == "/v2/linkedin/profiles" for r in fake_api.requests[calls_before:])


def test_caps_limit_posts(fake_api, tmp_path):
    runner.invoke(app, ["run", "--linkedin", LI, "--linkedin-max", "30", "--yes"])
    assert len(load(person_dir(tmp_path) / "sources" / "linkedin.json")) == 30


def test_reposts_and_reshares_are_tagged(fake_api, tmp_path):
    fake_api.linkedin = [li_activity(1), li_activity(2, repost=True), li_activity(3, reshare=True)]
    runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    kinds = {s["platform_id"]: s["kind"] for s in load(person_dir(tmp_path) / "sources" / "linkedin.json")}
    assert kinds == {"li-1": "post", "li-2": "repost", "li-3": "reshare"}


def test_linkedin_id_flag_skips_lookup(fake_api, tmp_path):
    runner.invoke(app, ["run", "--linkedin", LI, "--linkedin-id", FOUNDER_ID, "--yes"])
    assert not any(r.url.path == "/v2/linkedin/profiles" for r in fake_api.requests)


# --- pasted sources ----------------------------------------------------------------------

def test_paste_only_run(fake_api, tmp_path):
    job = tmp_path / "job_post.md"
    job.write_text("We are hiring a Future AI Founder.")
    result = runner.invoke(app, ["run", "--paste", str(job), "--name", "example-founder"])
    assert result.exit_code == 0, result.output
    assert fake_api.requests == []
    d = person_dir(tmp_path)
    pasted = load(d / "sources" / "pasted.json")
    assert [s["id"] for s in pasted] == ["S1"] and pasted[0]["url"] is None
    assert (d / "sources" / "pasted" / "S1.md").read_text() == "We are hiring a Future AI Founder."
    again = runner.invoke(app, ["run", "--paste", str(job), "--name", "example-founder"])
    assert "already saved" in again.output
    assert len(load(d / "sources" / "pasted.json")) == 1


# --- failures ----------------------------------------------------------------------------

def test_failed_source_does_not_stop_the_run(fake_api, tmp_path):
    fake_api.fail = {"/v1/twitter": 404}
    result = runner.invoke(app, ["run", "--linkedin", LI, "--x", "https://x.com/privateperson", "--yes"])
    assert result.exit_code == 0, result.output
    assert "couldn't fetch @privateperson" in result.output
    assert len(load(person_dir(tmp_path) / "sources" / "linkedin.json")) == 150


def test_out_of_credits_stops_cleanly(fake_api, tmp_path):
    fake_api.fail = {"/v2/linkedin/people": 402}
    result = runner.invoke(app, ["run", "--linkedin", LI, "--x", X, "--yes"])
    assert result.exit_code == 0, result.output
    assert "out of credits" in result.output
    assert not any(r.url.path.startswith("/v1/twitter") for r in fake_api.requests)


# --- forget ------------------------------------------------------------------------------

def test_forget_deletes_the_folder(fake_api, tmp_path):
    runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    assert person_dir(tmp_path).exists()
    kept = runner.invoke(app, ["forget", "example-founder"], input="n\n")
    assert "Kept" in kept.output and person_dir(tmp_path).exists()
    result = runner.invoke(app, ["forget", "example-founder", "--yes"])
    assert result.exit_code == 0 and not person_dir(tmp_path).exists()


# --- no secrets in the repo --------------------------------------------------------------

def test_no_secrets_committed():
    root = Path(__file__).resolve().parent.parent
    tracked = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True).stdout.split()
    assert ".env" not in tracked
    example = (root / ".env.example").read_text()
    assert "SOCIALFETCH_API_KEY=" in example and "ANTHROPIC_API_KEY=" in example
    key_pattern = re.compile(r"(sfk_live_[A-Za-z0-9]{8,}|sk-ant-[A-Za-z0-9-]{20,})")
    for name in tracked:
        path = root / name
        if path.suffix in {".py", ".md", ".toml", ".txt", ".json", ".example"} and path.exists():
            assert not key_pattern.search(path.read_text(errors="ignore")), name
