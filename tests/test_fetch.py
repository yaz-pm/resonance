"""YAS-6 acceptance criteria, against a fake Social Fetch API."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from resonance import pricing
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
    li_pages = -(-200 // pricing.SF_LINKEDIN_POSTS_PER_PAGE)
    x_pages = -(-300 // pricing.SF_X_TWEETS_PER_PAGE)
    assert est == {"linkedin": pricing.SF_LINKEDIN_RESOLVE + li_pages * pricing.SF_LINKEDIN_POSTS_PAGE,
                   "x": x_pages * pricing.SF_X_TWEETS_PAGE}
    assert estimate_credits(True, False, need_resolve=False, linkedin_cap=50, x_cap=300) == {
        "linkedin": pricing.SF_LINKEDIN_POSTS_PAGE}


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
    result = runner.invoke(app, ["run", "--linkedin", LI, "--x", X], input="y\ny\n")  # fetch, then extract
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
    assert sum(entry["credits"] for entry in log) == 3 + 3 + 3 + 1  # resolve + 2 LI pages + 1 X page
    assert "credits charged" in result.output


def test_cache_means_no_second_fetch(fake_api, tmp_path):
    runner.invoke(app, ["run", "--linkedin", LI, "--x", X, "--yes"])
    calls_after_first = len(fake_api.requests)
    # no --yes: must not ask about fetching (it still asks about the model; answer no)
    result = runner.invoke(app, ["run", "--linkedin", LI, "--x", X], input="n\n")
    assert result.exit_code == 0, result.output
    assert len(fake_api.requests) == calls_after_first
    assert "using 150 saved posts (no fetch)" in result.output
    assert "About to fetch" not in result.output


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
    result = runner.invoke(app, ["run", "--paste", str(job), "--name", "example-founder"], input="n\n")
    assert result.exit_code == 0, result.output
    assert fake_api.requests == []
    d = person_dir(tmp_path)
    pasted = load(d / "sources" / "pasted.json")
    assert [s["id"] for s in pasted] == ["S1"] and pasted[0]["url"] is None
    assert (d / "sources" / "pasted" / "S1.md").read_text() == "We are hiring a Future AI Founder."
    again = runner.invoke(app, ["run", "--paste", str(job), "--name", "example-founder"], input="n\n")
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



# --- spending guard (live run 2026-11-15 spent 36 credits against a 15-credit estimate) ---

def fetch_log(tmp_path: Path) -> list[dict]:
    lines = (person_dir(tmp_path) / "fetch_log.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def test_small_pages_stop_at_the_approved_credits(fake_api, tmp_path):
    fake_api.li_page_size = 10  # far fewer per page than the estimate assumes
    result = runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    assert result.exit_code == 0, result.output
    approved = estimate_credits(True, False, True, 200, 300)["linkedin"]
    spent = sum(c["credits"] for c in fetch_log(tmp_path))
    assert spent <= approved
    assert "over the approved" in result.output
    # the pages already paid for are kept
    assert len(load(person_dir(tmp_path) / "sources" / "linkedin.json")) == 10 * (spent - 3) // 3


def test_failure_part_way_keeps_posts_already_fetched(fake_api, tmp_path):
    fake_api.li_page_size = 50
    fake_api.li_fail_on_page = 2
    result = runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    assert result.exit_code == 0, result.output
    assert "kept 50 posts" in result.output
    # so are the name and headline they carry, which the current-role rule needs (YAS-25)
    person = json.loads((person_dir(tmp_path) / "person.json").read_text())
    assert person["name"] == "Example Founder" and person["headline"] == "Runs a claims startup" and person["headline_at"]
    assert len(load(person_dir(tmp_path) / "sources" / "linkedin.json")) == 50


def test_repeated_page_stops_paging(fake_api, tmp_path):
    fake_api.li_page_size = 20
    fake_api.li_repeat_first_page = True
    result = runner.invoke(app, ["run", "--linkedin", LI, "--yes"])
    assert result.exit_code == 0, result.output
    posts_calls = [c for c in fetch_log(tmp_path) if c["route"].endswith("/posts")]
    assert len(posts_calls) == 2  # the second page added nothing new, so it stopped
    assert len(load(person_dir(tmp_path) / "sources" / "linkedin.json")) == 20


def test_log_records_posts_per_page(fake_api, tmp_path):
    runner.invoke(app, ["run", "--linkedin", LI, "--x", X, "--yes"])
    log = fetch_log(tmp_path)
    assert log[0]["route"] == "/v2/linkedin/profiles" and log[0]["items"] is None
    assert [c["items"] for c in log if c["route"].endswith("/posts")] == [100, 50]
    assert all(isinstance(c["items"], int) for c in log if c["route"].endswith("/tweets"))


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
