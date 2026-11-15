"""Command line: `resonance run` and `resonance forget`."""

from __future__ import annotations

import math
import os
import re
from pathlib import Path
from typing import List, Optional

import httpx
import typer

from . import config, pricing
from .socialfetch import (BASE_URL, BudgetReached, FetchFailed, NotFound, OutOfCredits, SocialFetchClient,
                          SocialFetchError)
from .store import PersonStore, slugify

app = typer.Typer(add_completion=False, no_args_is_help=True,
                  help="Build a cited profile of one person and draft a message that resonates.")


def make_http() -> httpx.Client:
    """The HTTP client for Social Fetch. Tests replace this with a fake.
    SOCIALFETCH_BASE_URL overrides the address (only for local testing)."""
    return httpx.Client(base_url=os.environ.get("SOCIALFETCH_BASE_URL", BASE_URL), timeout=120)


# --- input parsing ------------------------------------------------------------------------

def parse_linkedin(value: str) -> str:
    """Accept a profile URL, `in/handle` or a bare handle, and return the handle."""
    m = re.search(r"linkedin\.com/in/([^/?#]+)", value)
    handle = m.group(1) if m else value.strip().removeprefix("in/")
    handle = handle.strip("/ @")
    if not handle or "/" in handle:
        raise typer.BadParameter(f"can't read a LinkedIn handle from {value!r}")
    return handle


def parse_x(value: str) -> str:
    """Accept an x.com / twitter.com URL, @handle or bare handle, and return the handle."""
    m = re.search(r"(?:x|twitter)\.com/([^/?#]+)", value)
    handle = (m.group(1) if m else value).strip().strip("/").lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle):
        raise typer.BadParameter(f"can't read an X handle from {value!r}")
    return handle


def estimate_credits(fetch_linkedin: bool, fetch_x: bool, need_resolve: bool,
                     linkedin_cap: int, x_cap: int) -> dict[str, int]:
    est: dict[str, int] = {}
    if fetch_linkedin:
        pages = math.ceil(linkedin_cap / pricing.SF_LINKEDIN_POSTS_PER_PAGE)
        est["linkedin"] = pages * pricing.SF_LINKEDIN_POSTS_PAGE + (
            pricing.SF_LINKEDIN_RESOLVE if need_resolve else 0)
    if fetch_x:
        pages = math.ceil(x_cap / pricing.SF_X_TWEETS_PER_PAGE)
        est["x"] = pages * pricing.SF_X_TWEETS_PAGE
    return est


# --- commands -----------------------------------------------------------------------------

@app.command()
def run(
    linkedin: Optional[str] = typer.Option(None, "--linkedin", help="LinkedIn profile URL or handle."),
    x: Optional[str] = typer.Option(None, "--x", help="X profile URL or @handle."),
    paste: Optional[List[Path]] = typer.Option(None, "--paste", exists=True, dir_okay=False,
                                               help="Text file to add as a source (repeatable)."),
    goal: Optional[str] = typer.Option(None, "--goal", help="One line: what you want from this person."),
    about: Path = typer.Option(Path("about_me.md"), "--about", help="Your reusable about-me file."),
    name: Optional[str] = typer.Option(None, "--name", help="Folder name for this person (default: their handle)."),
    linkedin_id: Optional[str] = typer.Option(None, "--linkedin-id", help="LinkedIn entity ID, to skip the lookup."),
    linkedin_cap: int = typer.Option(config.DEFAULT_LINKEDIN_CAP, "--linkedin-max", min=1,
                                     help="Most LinkedIn posts to fetch."),
    x_cap: int = typer.Option(config.DEFAULT_X_CAP, "--x-max", min=1, help="Most X posts to fetch."),
    refresh: bool = typer.Option(False, "--refresh", help="Fetch again even if posts are saved."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask before spending credits."),
) -> None:
    """Fetch and save one person's posts, then (in later versions) build the report."""
    config.load_env()
    li_handle = parse_linkedin(linkedin) if linkedin else None
    x_handle = parse_x(x) if x else None
    paste = paste or []
    if not (li_handle or x_handle or paste):
        raise typer.BadParameter("give at least one of --linkedin, --x or --paste")

    slug = slugify(name or li_handle or x_handle or paste[0].stem)
    store = PersonStore(config.data_dir(), slug)
    person = store.load_person()

    if li_handle and person.linkedin_handle != li_handle:
        person.linkedin_handle, person.linkedin_entity_id = li_handle, None
    if linkedin_id:
        person.linkedin_entity_id = linkedin_id
    if x_handle:
        person.x_handle = x_handle

    fetch_li = bool(li_handle) and (refresh or not store.has_sources("linkedin"))
    fetch_x = bool(x_handle) and (refresh or not store.has_sources("x"))
    if li_handle and not fetch_li:
        typer.echo(f"LinkedIn: using {len(store.load_sources('linkedin'))} saved posts (no fetch).")
    if x_handle and not fetch_x:
        typer.echo(f"X: using {len(store.load_sources('x'))} saved posts (no fetch).")

    client = None
    if fetch_li or fetch_x:
        key = config.socialfetch_key()
        if not key:
            typer.secho("SOCIALFETCH_API_KEY is not set. Add it to .env (see .env.example).",
                        fg="red", err=True)
            raise typer.Exit(1)
        est = estimate_credits(fetch_li, fetch_x, not person.linkedin_entity_id, linkedin_cap, x_cap)
        total = sum(est.values())
        typer.echo("About to fetch from Social Fetch:")
        if fetch_li:
            typer.echo(f"  LinkedIn @{li_handle}: up to {linkedin_cap} posts, at most {est['linkedin']} credits")
        if fetch_x:
            typer.echo(f"  X @{x_handle}: up to {x_cap} posts, at most {est['x']} credits")
        typer.echo(f"  Total: at most {total} credits (about ${total * pricing.SF_DOLLARS_PER_CREDIT:.2f} "
                   f"at the Starter rate). Failed calls are free.")
        if not yes and not typer.confirm("Go ahead?", default=False):
            typer.echo("Nothing fetched. No credits spent.")
            raise typer.Exit(0)
        client = SocialFetchClient(key, make_http(), on_call=store.log_call)

    for file in paste:
        source, is_new = store.add_pasted(person, file)
        typer.echo(f"Pasted: {file.name} saved as {source.id}" + ("" if is_new else " (already saved)"))

    if client:
        out_of_credits = False
        if fetch_li:
            client.budget = client.credits_used + est["linkedin"]
            def fetch_linkedin():
                if not person.linkedin_entity_id:
                    person.linkedin_entity_id, display = client.linkedin_entity_id(li_handle)
                    person.name = person.name or display
                return client.linkedin_posts(person.linkedin_entity_id, linkedin_cap)
            out_of_credits = _fetch_source("LinkedIn", li_handle, "linkedin", fetch_linkedin, store, person)
        if fetch_x and not out_of_credits:
            client.budget = client.credits_used + est["x"]
            _fetch_source("X", x_handle, "x", lambda: client.x_tweets(x_handle, x_cap), store, person)
        typer.echo(f"Social Fetch: {len(client.calls)} calls, {client.credits_used} credits charged.")

    store.save_person(person)
    sources = store.all_sources()
    kinds: dict[str, int] = {}
    for s in sources:
        kinds[s.kind] = kinds.get(s.kind, 0) + 1
    breakdown = ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())) or "none"
    typer.echo(f"\n{len(sources)} sources saved for '{store.slug}' ({breakdown}) in {store.dir}")
    if not sources:
        typer.secho("No sources to work with yet.", fg="yellow")
    if goal and not about.exists():
        typer.secho(f"Note: {about} not found. It's needed for the match and drafts step.", fg="yellow")
    typer.echo("Profile, match and drafts come in the next version (YAS-7, YAS-8).")


def _fetch_source(label: str, handle: str, platform: str, fetch, store: PersonStore, person) -> bool:
    """Fetch one platform and save what came back, even if it stopped part way.
    Returns True if the account is out of credits, so later fetches should be skipped."""
    try:
        raw = fetch()
    except FetchFailed as e:
        new, total_saved = store.merge_fetched(person, platform, e.partial)
        typer.secho(f"{label}: stopped part way, kept {len(e.partial)} posts already fetched "
                    f"({new} new, {total_saved} saved).", fg="yellow", err=True)
        return _report_error(label, handle, e.cause)
    except SocialFetchError as e:
        return _report_error(label, handle, e)
    new, total_saved = store.merge_fetched(person, platform, raw)
    typer.echo(f"{label}: fetched {len(raw)} posts, {new} new, {total_saved} saved.")
    return False


def _report_error(label: str, handle: str, e: SocialFetchError) -> bool:
    if isinstance(e, OutOfCredits):
        typer.secho(f"{label}: {e} Stopping fetches.", fg="red", err=True)
        return True
    if isinstance(e, BudgetReached):
        typer.secho(f"{label}: {e}", fg="yellow", err=True)
    elif isinstance(e, NotFound):
        typer.secho(f"{label}: couldn't fetch @{handle} (not found or not public). "
                    "Continuing with the other sources.", fg="yellow", err=True)
    else:
        typer.secho(f"{label}: couldn't fetch @{handle} ({e}). "
                    "Continuing with the other sources.", fg="yellow", err=True)
    return False


@app.command()
def forget(
    person: str = typer.Argument(..., help="The person's folder name, e.g. their handle."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask for confirmation."),
) -> None:
    """Delete everything saved for one person. This can't be undone."""
    store = PersonStore(config.data_dir(), person)
    if not store.dir.exists():
        typer.echo(f"Nothing saved for '{store.slug}'.")
        raise typer.Exit(0)
    if not yes and not typer.confirm(f"Delete {store.dir} and everything in it?", default=False):
        typer.echo("Kept.")
        raise typer.Exit(0)
    store.delete()
    typer.echo(f"Deleted {store.dir}.")


if __name__ == "__main__":
    app()
