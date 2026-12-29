"""Command line: `resonance run`, `resonance match`, `resonance critique` and `resonance forget`."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import time
from pathlib import Path
from typing import List, Optional

import httpx
import typer

from . import config, pricing, ui
from .chunking import chunk_sources
from .checker import OTHERS_VIEW, Evidence, ReportCheck, check_match, check_profile
from .extract import AnthropicLLM, CappedLLM, ChunkResult, LLM, clear_findings, estimate, run_extraction, save_chunk
from .critic import (CriticResult, build_world, critique_own, estimate_own_critique, estimate_world, parse_own_draft,
                     rules_block, word_limit)
from .chunking import estimate_tokens
from .models import Person, Profile, Source, WorldModel
from .report import ExtractionStats, first_quotes, render, render_own_critique
from .store import now_iso
from .support import estimate_checks, final_check, now_block
from .synth import StepResult, estimate_match, estimate_synthesis, write_match, write_profile
from .socialfetch import (BASE_URL, BudgetReached, FetchFailed, NotFound, OutOfCredits, SocialFetchClient,
                          SocialFetchError)
from .store import PersonStore, slugify

app = typer.Typer(add_completion=False, no_args_is_help=True,
                  help="Build a cited profile of one person and find what to say to them.")


def make_http() -> httpx.Client:
    """The HTTP client for Social Fetch. Tests replace this with a fake.
    SOCIALFETCH_BASE_URL overrides the address (only for local testing)."""
    return httpx.Client(base_url=os.environ.get("SOCIALFETCH_BASE_URL", BASE_URL), timeout=120)


def make_llm() -> LLM:
    """The Claude client for extraction. Tests replace this with a fake."""
    return AnthropicLLM()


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
    person_name: Optional[str] = typer.Option(None, "--person-name",
                                              help="Their name, for the report title "
                                                   "(default: taken from their LinkedIn posts)."),
    linkedin_id: Optional[str] = typer.Option(None, "--linkedin-id", help="LinkedIn entity ID, to skip the lookup."),
    linkedin_cap: int = typer.Option(config.DEFAULT_LINKEDIN_CAP, "--linkedin-max", min=1,
                                     help="Most LinkedIn posts to fetch."),
    x_cap: int = typer.Option(config.DEFAULT_X_CAP, "--x-max", min=1, help="Most X posts to fetch."),
    refresh: bool = typer.Option(False, "--refresh", help="Fetch again even if posts are saved."),
    chunk_tokens: int = typer.Option(config.DEFAULT_CHUNK_TOKENS, "--chunk-tokens", min=500,
                                     help="Token budget per chunk for extraction."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask before spending credits or model calls."),
    max_cost: float = typer.Option(config.MAX_RUN_COST, "--max-cost", min=0.01,
                                   help="Most this run may spend on Claude, in dollars."),
) -> None:
    """Fetch one person's posts, then build a cited profile and talking points in report.md."""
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
    if person_name and person_name.strip():
        person.name = person_name.strip()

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
        dollars = total * pricing.SF_DOLLARS_PER_CREDIT
        if ui.fancy():
            rows = [[f"LinkedIn @{li_handle}", str(linkedin_cap), str(est["linkedin"])]] if fetch_li else []
            rows += [[f"X @{x_handle}", str(x_cap), str(est["x"])]] if fetch_x else []
            ui.table("About to fetch from Social Fetch", ["Source", "Most posts", "Most credits"], rows,
                     ["Total", "", str(total)])
            typer.echo(f"At most about ${dollars:.2f} at the Starter rate. Failed calls are free.")
        else:
            typer.echo("About to fetch from Social Fetch:")
            if fetch_li:
                typer.echo(f"  LinkedIn @{li_handle}: up to {linkedin_cap} posts, at most {est['linkedin']} credits")
            if fetch_x:
                typer.echo(f"  X @{x_handle}: up to {x_cap} posts, at most {est['x']} credits")
            typer.echo(f"  Total: at most {total} credits (about ${dollars:.2f} "
                       f"at the Starter rate). Failed calls are free.")
        if not yes and not typer.confirm("Go ahead?", default=False):
            typer.echo("Nothing fetched. No credits spent.")
            raise typer.Exit(0)
        client = SocialFetchClient(key, make_http(), on_call=store.log_call)

    pasted = [(file, *store.add_pasted(person, file)) for file in paste]
    if ui.fancy() and len(pasted) > 5:  # one line, so a long list doesn't push everything else off the screen
        typer.echo(f"Pasted: {len(pasted)} files saved as {pasted[0][1].id} to {pasted[-1][1].id}")
    else:
        for file, source, is_new in pasted:
            typer.echo(f"Pasted: {file.name} saved as {source.id}" + ("" if is_new else " (already saved)"))

    if client:
        out_of_credits = False
        if fetch_li:
            client.budget = client.credits_used + est["linkedin"]
            def fetch_linkedin():
                if not person.linkedin_entity_id:
                    person.linkedin_entity_id, display = client.linkedin_entity_id(li_handle)
                    person.name = person.name or display
                posts = client.linkedin_posts(person.linkedin_entity_id, linkedin_cap)
                return posts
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
        raise typer.Exit(0)

    if not _run_models(store, person, sources, goal, about, chunk_tokens, yes, max_cost):
        raise typer.Exit(1)


# --- models: extraction, then synthesis -----------------------------------------------------

def _match_skip_reason(goal: str | None, about: Path) -> str | None:
    if not goal or not goal.strip():
        return "no --goal was given"
    if not about.exists():
        return f"{about} was not found (copy about_me.example.md to start one)"
    if not about.read_text(encoding="utf-8").strip():
        return f"{about} is empty"
    return None


def _run_models(store: PersonStore, person: Person, sources: list[Source], goal: str | None, about: Path,
                chunk_tokens: int, yes: bool,
                max_cost: float = config.MAX_RUN_COST) -> bool:
    """Estimate, confirm, then extract, write the profile, world model and talking points, check and report.
    Returns False if a step failed."""
    chunks = chunk_sources(sources, chunk_tokens)
    if not chunks:
        typer.secho("Every saved source is empty; nothing to extract.", fg="yellow")
        return True
    skip = _match_skip_reason(goal, about)
    about_me = None if skip else about.read_text(encoding="utf-8")
    ext_est = estimate(chunks, goal)
    syn_est = estimate_synthesis(len(chunks), about_me, goal)
    # a new profile, so its world model is always built
    world_cost = 0 if skip else estimate_world(config.SYNTH_TYPICAL_OUTPUT_TOKENS // 2).typical_cost
    parts = ["profile"] if skip else ["profile", "world_model", "talking_points"]
    check_cost = estimate_checks(sum(c.tokens for c in chunks), parts).typical_cost
    syn_cost = syn_est.typical_cost + world_cost + check_cost
    typical = ext_est.typical_cost + syn_cost
    steps = ("profile, their rules and talking points" if not skip else "profile") + ", each claim checked against its posts by " + config.SUPPORT_MODEL

    n_sources = sum(len(c.sources) for c in chunks)
    if ui.fancy():
        rows = [["Extraction", f"{n_sources} sources in {len(chunks)} chunks, read by {ext_est.model}",
                 f"${ext_est.typical_cost:.2f}"],
                ["Synthesis", f"{steps}, by {syn_est.model}", f"${syn_cost:.2f}"]]
        ui.table("About to run the models", ["Step", "What", "About"], rows,
                 ["Estimated cost", "", f"${typical:.2f}"])
        typer.echo(_limit_note(max_cost))
    else:
        typer.echo("\nAbout to run the models:")
        typer.echo(f"  Extraction ({ext_est.model}): {n_sources} sources in {len(chunks)} "
                   f"chunks of up to {chunk_tokens:,} tokens. About ${ext_est.typical_cost:.2f}.")
        typer.echo(f"  Synthesis ({syn_est.model}): {steps}. About ${syn_cost:.2f}.")
        typer.echo(f"  Estimated cost: about ${typical:.2f}, at most ${max_cost:.2f}.")
        typer.echo("  " + _limit_note(max_cost))
    if skip:
        typer.secho(f"  Talking points will be skipped: {skip}.", fg="yellow")
    if not config.anthropic_key_set():
        typer.secho("ANTHROPIC_API_KEY is not set. Add it to .env (see .env.example).", fg="red", err=True)
        return False
    if not yes and not typer.confirm("Go ahead?", default=False):
        typer.echo("No model calls made. Nothing charged.")
        return True

    llm = CappedLLM(make_llm(), max_cost)
    run_dir = store.new_run_dir()
    started = time.monotonic()
    record: dict = {
        "goal": goal, "created": now_iso(), "chunk_tokens": chunk_tokens,
        "models": {"extraction": config.EXTRACT_MODEL, "synthesis": config.SYNTH_MODEL, "final_check": config.SUPPORT_MODEL},
        "effort": {"extraction": config.EXTRACT_EFFORT, "synthesis": config.SYNTH_EFFORT},
        "about_me_snapshot": None, "estimate_usd": {"about": round(typical, 4), "at_most": max_cost},
        "prices_checked": pricing.LAST_CHECKED,
    }
    if about_me is not None:
        (run_dir / "about_me.md").write_text(about_me, encoding="utf-8")
        record["about_me_snapshot"] = "about_me.md"

    def finish(ok: bool) -> bool:
        steps_done = [record.get(k) for k in ("extraction", "profile", "world_model", "match", "final_check")]
        steps_done = [s for s in steps_done if isinstance(s, dict) and "cost_usd" in s]
        record["total_input_tokens"] = sum(s["input_tokens"] for s in steps_done)
        record["total_output_tokens"] = sum(s["output_tokens"] for s in steps_done)
        record["total_cost_usd"] = round(sum(s["cost_usd"] for s in steps_done), 4)
        record["seconds"] = round(time.monotonic() - started, 1)
        (run_dir / "run.json").write_text(json.dumps(record, indent=2, ensure_ascii=False))
        costs = [(k, f"${record[k]['cost_usd']:.2f}") for k in ("extraction", "profile", "world_model", "match", "final_check")
                 if isinstance(record.get(k), dict) and "cost_usd" in record[k]]
        if ui.fancy():
            ui.table("Actual cost", ["Step", "Cost"], [[k.replace("_", " ").capitalize(), c] for k, c in costs],
                     ["Total", f"${record['total_cost_usd']:.2f}"])
            typer.echo(f"Took {record['seconds']:.0f}s.")
        else:
            parts = ", ".join(f"{k.replace('_', ' ')} {c}" for k, c in costs)
            typer.echo(f"Actual cost: ${record['total_cost_usd']:.2f} ({parts}). Took {record['seconds']:.0f}s.")
        typer.echo(f"Run saved in {run_dir}")
        return ok

    # 1. Extraction
    model = ext_est.model
    clear_findings(store.findings_dir)

    def on_done(r: ChunkResult) -> None:
        save_chunk(store.findings_dir, r, model)
        label = f"Chunk {r.chunk.number}/{len(chunks)}"
        if r.error:
            typer.secho(f"{label}: failed: {r.error}", fg="red", err=True)
        else:
            typer.echo(f"{label}: {len(r.findings)} findings, {len(r.passed)} passed, {len(r.failed)} failed.")
        if r.fell_back and not r.error:
            typer.secho(f"{label}: {model} declined it, so {r.served_by} finished it (Anthropic's fallback).",
                        fg="yellow")

    t0 = time.monotonic()
    with ui.chunk_progress(len(chunks)) as advance:
        results = run_extraction(llm, chunks, goal, sources, on_done=lambda r: (on_done(r), advance()))
    record["extraction"] = _summarize(store, results, sources, time.monotonic() - t0)
    if any(r.error for r in results):
        typer.secho("Stopping before the profile: it would miss the failed chunks. Run again to retry.",
                    fg="red", err=True)
        return finish(False)
    passed = [f for r in results for f in r.passed]
    if not passed:
        typer.secho("No findings passed the citation check, so there's nothing to build a profile from.",
                    fg="yellow")
        return finish(False)

    # 2. Profile
    by_id = {s.id: s for s in sources}
    verified = {i for f in passed for i in f.source_ids}
    check, now, checks = ReportCheck(evidence=Evidence.from_findings(passed)), now_block(person), []
    profile_step = _step(f"Writing the profile with {config.SYNTH_MODEL}...",
                         lambda: write_profile(llm, passed, by_id, goal, now=now))
    record["profile"] = profile_step.record()
    if profile_step.error:
        typer.secho(f"Profile: failed: {profile_step.error}", fg="red", err=True)
        return finish(False)
    result, checked = final_check(llm, profile_step.result, verified, by_id, now, check, _critic_print, "profile")
    checks.append(checked)
    record["final_check"] = _checks_record(checks)
    profile = check_profile(result, verified, by_id, check)
    check.evidence = Evidence.from_profile(profile)  # what the profile says each post backs, for the later steps
    (run_dir / "profile.json").write_text(profile.model_dump_json(indent=2))
    quotes = first_quotes(passed)
    (run_dir / "quotes.json").write_text(json.dumps(quotes, indent=2, ensure_ascii=False))

    # 3. Their world model and rules, before the talking points (YAS-15)
    match, ok, critic = None, True, None
    profile_ids = {i for name in Profile.model_fields for p in getattr(profile, name) for i in p.source_ids}
    if not skip:
        critic = _world_step(store, llm, run_dir, run_dir.name, profile, person, profile_ids, by_id, check)
        record["world_model"] = critic.record()
        ok = not critic.error
    world = critic.world if critic else None

    # 4. Talking points, fitting their rules
    if skip:
        record["match"] = {"skipped": skip}
    else:
        match_step = _step(f"Writing the talking points with {config.SYNTH_MODEL}...",
                           lambda: write_match(llm, profile, about_me, goal, person.name,
                                               rules_block=rules_block(world), now=now, sources=by_id))
        record["match"] = match_step.record()
        if match_step.error:
            typer.secho(f"Talking points: failed: {match_step.error}", fg="red", err=True)
            skip, ok = f"the model call failed ({match_step.error})", False
        else:
            result, checked = final_check(llm, match_step.result, profile_ids, by_id, now, check, _critic_print,
                                          "talking_points")
            checks.append(checked)
            record["final_check"] = _checks_record(checks)
            match = check_match(result, profile_ids, by_id, check)
            (run_dir / "match.json").write_text(match.model_dump_json(indent=2))

    # 5. Report
    record["check"] = {"citations_kept": check.citations_kept, "failures": 0, "dropped": check.dropped,
                       "removed": check.removed, "softened": check.softened, "inline_ids_removed": check.inline_ids_removed,
                       "warnings": check.warnings}
    ext = record["extraction"]
    report = render(
        title=person.name or store.slug, goal=goal, created=record["created"][:10],
        models={"extraction": config.EXTRACT_MODEL, "synthesis": config.SYNTH_MODEL},
        profile=profile, match=match, match_skipped=skip, sources=by_id, quotes=quotes,
        extraction=ExtractionStats(ext["passed"], ext["failed"], ext["dropped_citations"]), check=check,
        world=world, world_error=critic.error if critic else None)
    report_path = run_dir / "report.md"
    report_path.write_text(report, encoding="utf-8")
    typer.echo(f"\nReport: {report_path}")
    extra = []
    if check.dropped:
        extra.append(f"{len(check.dropped)} dropped before writing")
    if check.removed:
        extra.append(f"{len(check.removed)} claims removed with no checked citation")
    typer.echo(f"Citation check: {check.citations_kept} citations in the report, 0 failures"
               + (f" ({'; '.join(extra)})." if extra else "."))
    for w in check.warnings:
        typer.secho(f"  Warning: {w}", fg="yellow")
    return finish(ok)


# --- persona critic (YAS-10) ----------------------------------------------------------------

def _profile_origin(run_dir: Path) -> str:
    """The run that wrote this profile: the run itself, or the run a match copied it from."""
    try:
        return json.loads((run_dir / "run.json").read_text(encoding="utf-8")).get("profile_from") or run_dir.name
    except (OSError, ValueError):
        return run_dir.name


def _use_profile_views(profile: Profile, check: ReportCheck) -> None:
    """Later steps may use a post only the way the saved profile did (YAS-22)."""
    check.evidence = Evidence.from_profile(profile)
    if any(p.basis is None for name in Profile.model_fields for p in getattr(profile, name)):
        check.warnings.append("This profile was saved before views were tagged, so someone else's view may be "
                              "credited to them. Run `resonance run` again to fix that.")


def _checks_record(checks: list[StepResult | None]) -> dict:
    """The final checks' records, added up, for run.json."""
    done = [c for c in checks if c is not None]
    return {"model": config.SUPPORT_MODEL, "errors": [f"{c.name}: {c.error}" for c in done if c.error],
            "input_tokens": sum(c.input_tokens for c in done), "output_tokens": sum(c.output_tokens for c in done),
            "cost_usd": round(sum(c.cost for c in done), 4), "seconds": round(sum(c.seconds for c in done), 1)}


def _limit_note(limit: float) -> str:
    return f"A run stops before any call that could take it past ${limit:.2f}."


def _critic_print(what: str, call, model: str = config.CRITIC_MODEL) -> StepResult:
    return _step(f"{what} with {model}...", call)


def _world_reusable(path: Path) -> bool:
    """True if a saved world model exists and has the person's rules (YAS-15)."""
    try:
        return "their_rules" in json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False


def _load_world(path: Path) -> WorldModel | None:
    """The profile's saved world model, or None if there's none, it can't be read, or it predates
    the person's rules (YAS-15), in which case it is rebuilt."""
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if "their_rules" not in raw:
            typer.echo("  The saved world model has no rules section yet; building a new one.")
            return None
        return WorldModel.model_validate(raw)
    except ValueError:
        typer.secho(f"  The saved world model in {path} can't be read; building a new one.", fg="yellow")
        return None


def _world_step(store: PersonStore, llm: LLM, run_dir: Path, origin: str, profile: Profile, person: Person,
                verified: set[str], by_id: dict[str, Source], check: ReportCheck) -> CriticResult:
    """Build or reuse the world model before the talking points, so they fit the person's rules, and save it."""
    world_path = store.world_model_path(origin)
    critic = build_world(llm, profile, person.name, _load_world(world_path), verified, by_id, check, _critic_print,
                         now_block(person))
    if critic.world is not None:
        if not critic.world_reused:
            world_path.parent.mkdir(parents=True, exist_ok=True)
            world_path.write_text(critic.world.model_dump_json(indent=2))
        (run_dir / "world_model.json").write_text(critic.world.model_dump_json(indent=2))
        n = len(critic.world.their_rules)
        typer.echo(f"Their rules: {n} found; word limit {word_limit(critic.world)}.")
    if critic.error:
        typer.secho(f"Their rules: failed: {critic.error}. Talking points are written without them.",
                    fg="red", err=True)
    return critic


def _step(message: str, call) -> StepResult:
    t0 = time.monotonic()
    with ui.working(message) as work:
        try:
            step = call()
        except Exception as e:  # a bug or unexpected SDK error: record it, don't lose the run folder
            step = StepResult("step", error=f"unexpected error: {type(e).__name__}: {e}")
        work.failed = bool(step.error)
    step.seconds = time.monotonic() - t0
    if step.fell_back and not step.error:
        typer.secho(f"  Declined by {config.SYNTH_MODEL}; {step.served_by} finished it (Anthropic's fallback).",
                    fg="yellow")
    return step


def _problem_kind(problem: str) -> str:
    for marker, kind in (("no such source", "cited ID doesn't exist"),
                         ("not in the chunk", "cited ID outside the chunk"),
                         ("quote not found", "quote not in the cited source"),
                         (OTHERS_VIEW, OTHERS_VIEW), ("empty quote", "empty quote"), ("no source cited", "no source cited")):
        if marker in problem:
            return kind
    return problem


def _summarize(store: PersonStore, results: list[ChunkResult], sources: list[Source], seconds: float) -> dict:
    """Print the extraction summary and return it for run.json."""
    passed = [f for r in results for f in r.passed]
    failed = [f for r in results for f in r.failed]
    errors = [r for r in results if r.error]
    fallbacks = [r.chunk.number for r in results if r.fell_back]

    reasons: dict[str, int] = {}
    for f in passed + failed:
        for p in f.problems:
            kind = _problem_kind(p)
            reasons[kind] = reasons.get(kind, 0) + 1
    dropped = sum(len(f.dropped_citations) for f in passed + failed)
    trimmed = [f for f in passed if f.dropped_citations]
    typer.echo(f"\nExtraction check: {len(passed)} findings passed, {len(failed)} failed and set aside "
               f"(no citation held up).")
    if dropped:
        typer.echo(f"  {dropped} citations dropped; {len(trimmed)} passed findings kept only the citations "
                   "that held up.")
    for kind, n in sorted(reasons.items(), key=lambda kv: -kv[1]):
        typer.echo(f"  {n} dropped: {kind}")

    by_id = {s.id: s for s in sources}
    dated = sorted((s.published_at[:10], s.id) for s in sources if s.published_at and s.text.strip())
    cited = sorted({(by_id[i].published_at[:10], i) for f in passed for i in f.source_ids
                    if by_id[i].published_at})
    if dated and cited:
        typer.echo(f"Coverage: passed findings cite posts from {cited[0][0]} ({cited[0][1]}) to "
                   f"{cited[-1][0]} ({cited[-1][1]}); saved posts run from {dated[0][0]} to {dated[-1][0]}.")
    if errors:
        typer.secho(f"{len(errors)} of {len(results)} chunks failed ({', '.join(str(r.chunk.number) for r in errors)}). "
                    "Their findings are missing; run again to retry.", fg="red", err=True)
    if fallbacks:
        typer.echo(f"Fallback model used for chunk(s) {', '.join(map(str, fallbacks))}.")
    typer.echo(f"Findings saved in {store.findings_dir}")
    return {
        "model": config.EXTRACT_MODEL, "chunks": len(results),
        "chunk_errors": {r.chunk.number: r.error for r in errors},
        "input_tokens": sum(r.input_tokens for r in results), "output_tokens": sum(r.output_tokens for r in results),
        "cost_usd": round(sum(r.cost for r in results), 4), "fallback_chunks": fallbacks,
        "seconds": round(seconds, 1), "passed": len(passed), "failed": len(failed), "dropped_citations": dropped,
        "findings_with_dropped_citations": len(trimmed), "drop_reasons": reasons,
    }


def _save_fetched(store: PersonStore, person: Person, platform: str, raw: list) -> tuple[int, int]:
    """Save the posts, plus the name and headline they carry, whether or not the fetch finished."""
    person.name = person.name or next((p.author_name for p in raw if p.author_name), None)
    headline = next((p.author_headline for p in raw if p.author_headline), None)
    if headline:  # what they do now, which old posts can't show (YAS-24)
        person.headline, person.headline_at = headline, now_iso()
    return store.merge_fetched(person, platform, raw)


def _fetch_source(label: str, handle: str, platform: str, fetch, store: PersonStore, person) -> bool:
    """Fetch one platform and save what came back, even if it stopped part way.
    Returns True if the account is out of credits, so later fetches should be skipped."""
    try:
        raw = fetch()
    except FetchFailed as e:
        new, total_saved = _save_fetched(store, person, platform, e.partial)
        typer.secho(f"{label}: stopped part way, kept {len(e.partial)} posts already fetched "
                    f"({new} new, {total_saved} saved).", fg="yellow", err=True)
        return _report_error(label, handle, e.cause)
    except SocialFetchError as e:
        return _report_error(label, handle, e)
    new, total_saved = _save_fetched(store, person, platform, raw)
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
def match(
    person: str = typer.Argument(..., help="The person's folder name, e.g. their handle."),
    goal: str = typer.Option(..., "--goal", help="One line: what you want from this person."),
    about: Path = typer.Option(Path("about_me.md"), "--about", help="Your reusable about-me file."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask before spending model calls."),
    max_cost: float = typer.Option(config.MAX_RUN_COST, "--max-cost", min=0.01,
                                   help="Most this run may spend on Claude, in dollars."),
) -> None:
    """Get new talking points for a new goal from the person's latest saved profile. No fetching, no re-reading."""
    config.load_env()
    store = PersonStore(config.data_dir(), person)
    source_run = store.latest_profile_run() if store.dir.exists() else None
    if source_run is None:
        typer.secho(f"No saved profile for '{store.slug}'. Run `resonance run` for them first.", fg="red", err=True)
        raise typer.Exit(1)
    if not goal.strip():
        raise typer.BadParameter("--goal can't be empty")
    skip = _match_skip_reason(goal, about)
    if skip:
        typer.secho(f"Can't write talking points: {skip}.", fg="red", err=True)
        raise typer.Exit(1)

    who = store.load_person()
    by_id = {s.id: s for s in store.all_sources()}
    profile = Profile.model_validate_json((source_run / "profile.json").read_text(encoding="utf-8"))
    # Only the posts the saved profile cites count as checked: they passed the citation check when
    # that run wrote the profile. findings/ is not read, since a later run may have rewritten it.
    verified = {i for name in Profile.model_fields for p in getattr(profile, name) for i in p.source_ids}
    missing = sorted(verified - by_id.keys())
    if missing:
        typer.secho(f"The saved profile cites posts that are no longer saved ({', '.join(missing)}). "
                    "Run `resonance run` again.", fg="red", err=True)
        raise typer.Exit(1)
    about_me = about.read_text(encoding="utf-8")
    # A match run holds a copy of its profile; the run that wrote it is the profile's origin.
    origin = _profile_origin(source_run)
    world_path = store.world_model_path(origin)

    est = estimate_match(profile, about_me, goal)
    reused = _world_reusable(world_path)
    world_cost = 0 if reused else estimate_world(estimate_tokens(profile.model_dump_json(indent=1))).typical_cost
    cited_tokens = sum(estimate_tokens(by_id[i].text) + 40 for i in verified)
    check_cost = estimate_checks(cited_tokens, ["talking_points"] + ([] if reused else ["world_model"])).typical_cost
    typical = est.typical_cost + world_cost + check_cost
    typer.echo(f"Using the profile from run {origin} ({len(verified)} cited posts). No fetching or extraction.")
    if ui.fancy():
        rows = [["Talking points", f"by {est.model}", f"${est.typical_cost:.2f}"]]
        if not reused:
            rows.insert(0, ["Their rules", f"a new world model, by {est.model}", f"${world_cost:.2f}"])
        rows.append(["Final check", "each claim against its posts", f"${check_cost:.2f}"])
        ui.table("About to run the model", ["Step", "What", "About"], rows, ["Estimated cost", "", f"${typical:.2f}"])
        typer.echo(_limit_note(max_cost))
    else:
        typer.echo("\nAbout to run the model:")
        if not reused:
            typer.echo(f"  Their rules, in a new world model ({est.model}): about ${world_cost:.2f}.")
        typer.echo(f"  Talking points ({est.model}): about ${est.typical_cost:.2f}.")
        typer.echo(f"  Final check of each claim against its posts ({config.SUPPORT_MODEL}): about ${check_cost:.2f}.")
        typer.echo(f"  Estimated cost: about ${typical:.2f}, at most ${max_cost:.2f}.")
        typer.echo("  " + _limit_note(max_cost))
    if not config.anthropic_key_set():
        typer.secho("ANTHROPIC_API_KEY is not set. Add it to .env (see .env.example).", fg="red", err=True)
        raise typer.Exit(1)
    if not yes and not typer.confirm("Go ahead?", default=False):
        typer.echo("No model calls made. Nothing charged.")
        raise typer.Exit(0)

    llm = CappedLLM(make_llm(), max_cost)
    run_dir = store.new_run_dir()
    started = time.monotonic()
    shutil.copyfile(source_run / "profile.json", run_dir / "profile.json")
    (run_dir / "about_me.md").write_text(about_me, encoding="utf-8")
    record: dict = {
        "command": "match", "goal": goal, "created": now_iso(), "profile_from": origin,
        "models": {"synthesis": config.SYNTH_MODEL, "final_check": config.SUPPORT_MODEL}, "effort": {"synthesis": config.SYNTH_EFFORT},
        "about_me_snapshot": "about_me.md",
        "estimate_usd": {"about": round(typical, 4), "at_most": max_cost},
        "prices_checked": pricing.LAST_CHECKED,
    }
    quotes = None
    if (source_run / "quotes.json").is_file():
        shutil.copyfile(source_run / "quotes.json", run_dir / "quotes.json")
        quotes = json.loads((source_run / "quotes.json").read_text(encoding="utf-8"))

    check = ReportCheck()
    profile = check_profile(profile, verified, by_id, check)  # keeps everything; counts its citations
    _use_profile_views(profile, check)
    critic = _world_step(store, llm, run_dir, origin, profile, who, verified, by_id, check)
    record["world_model"] = critic.record()
    step = _step(f"Writing the talking points with {config.SYNTH_MODEL}...",
                 lambda: write_match(llm, profile, about_me, goal, who.name, rules_block=rules_block(critic.world),
                                     now=now_block(who), sources=by_id))
    record["match"] = step.record()
    ok = not step.error and not critic.error
    if step.error:
        typer.secho(f"Talking points: failed: {step.error}. No report written.", fg="red", err=True)
    else:
        result, checked = final_check(llm, step.result, verified, by_id, now_block(who), check, _critic_print,
                                      "talking_points")
        record["final_check"] = _checks_record([checked])
        result = check_match(result, verified, by_id, check)
        (run_dir / "match.json").write_text(result.model_dump_json(indent=2))
        report = render(
            title=who.name or store.slug, goal=goal, created=record["created"][:10],
            models={"synthesis": config.SYNTH_MODEL}, profile=profile, match=result, match_skipped=None,
            sources=by_id, quotes=quotes, extraction=None, check=check, profile_from=origin,
            world=critic.world, world_error=critic.error)
        report_path = run_dir / "report.md"
        report_path.write_text(report, encoding="utf-8")
        typer.echo(f"\nReport: {report_path}")
        typer.echo(f"Citation check: {check.citations_kept} citations in the report, 0 failures"
                   + (f" ({len(check.dropped)} dropped before writing)." if check.dropped else "."))
        for w in check.warnings:
            typer.secho(f"  Warning: {w}", fg="yellow")

    record["check"] = {"citations_kept": check.citations_kept, "failures": 0, "dropped": check.dropped,
                       "removed": check.removed, "softened": check.softened, "inline_ids_removed": check.inline_ids_removed,
                       "warnings": check.warnings}
    world_rec = record["world_model"]
    final = record.setdefault("final_check", _checks_record([]))
    record["total_input_tokens"] = step.input_tokens + world_rec["input_tokens"] + final["input_tokens"]
    record["total_output_tokens"] = step.output_tokens + world_rec["output_tokens"] + final["output_tokens"]
    record["total_cost_usd"] = round(step.cost + world_rec["cost_usd"] + final["cost_usd"], 4)
    record["seconds"] = round(time.monotonic() - started, 1)
    (run_dir / "run.json").write_text(json.dumps(record, indent=2, ensure_ascii=False))
    parts = f"world model ${world_rec['cost_usd']:.2f}, match ${step.cost:.2f}, final check ${final['cost_usd']:.2f}"
    typer.echo(f"Actual cost: ${record['total_cost_usd']:.2f} ({parts}). Took {record['seconds']:.0f}s.")
    typer.echo(f"Run saved in {run_dir}")
    if not ok:
        raise typer.Exit(1)


@app.command()
def critique(
    person: str = typer.Argument(..., help="The person's folder name, e.g. their handle."),
    draft_file: Path = typer.Option(..., "--draft", help="Your message: an optional 'Subject: ...' line, then the body."),
    about: Path = typer.Option(Path("about_me.md"), "--about", help="Your about-me, so the critic can mark claims "
                                                                    "it doesn't support."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask before spending the model call."),
) -> None:
    """Critique your own message against the person's saved world model. One call, no rewrites."""
    config.load_env()
    # The draft first: a missing or empty file is an error before anything else happens.
    if not draft_file.is_file():
        typer.secho(f"Draft file not found: {draft_file}", fg="red", err=True)
        raise typer.Exit(1)
    own = parse_own_draft(draft_file.read_text(encoding="utf-8"))
    if not own.body:
        typer.secho(f"The draft file {draft_file} has no message body.", fg="red", err=True)
        raise typer.Exit(1)
    if not about.is_file() or not about.read_text(encoding="utf-8").strip():
        typer.secho(f"About-me file not found or empty: {about}. Pass one with --about.", fg="red", err=True)
        raise typer.Exit(1)

    store = PersonStore(config.data_dir(), person)
    source_run = store.latest_profile_run() if store.dir.exists() else None
    if source_run is None:
        typer.secho(f"No saved profile for '{store.slug}'. Run `resonance run` for them first.", fg="red", err=True)
        raise typer.Exit(1)
    origin = _profile_origin(source_run)
    world_path = store.world_model_path(origin)
    world = _load_world(world_path) if _world_reusable(world_path) else None
    if world is None:
        typer.secho(f"No world model for the latest profile of '{store.slug}' yet. Run "
                    f"`resonance match {store.slug} --goal \"...\"` first; it builds one.", fg="red", err=True)
        raise typer.Exit(1)

    who = store.load_person()
    by_id = {s.id: s for s in store.all_sources()}
    profile = Profile.model_validate_json((source_run / "profile.json").read_text(encoding="utf-8"))
    verified = {i for name in Profile.model_fields for p in getattr(profile, name) for i in p.source_ids}
    missing = sorted(verified - by_id.keys())
    if missing:
        typer.secho(f"The saved profile cites posts that are no longer saved ({', '.join(missing)}). "
                    "Run `resonance run` again.", fg="red", err=True)
        raise typer.Exit(1)
    about_me = about.read_text(encoding="utf-8")
    est = estimate_own_critique(estimate_tokens(profile.model_dump_json(indent=1)), about_me, own)
    cited_tokens = sum(estimate_tokens(by_id[i].text) + 40 for i in verified)
    typical = est.typical_cost + estimate_checks(cited_tokens, ["critique"]).typical_cost
    limit = word_limit(world)
    typer.echo(f"Your draft: {len(own.body.split())} words in the body (their limit is {limit})"
               + ("" if own.subject else "; no subject line found") + ".")
    typer.echo(f"Using the profile and world model from run {origin}. No fetching, extraction or rewrites.")
    typer.echo("\nAbout to run the model:")
    typer.echo(f"  One full read ({est.model}) and a check of its claims ({config.SUPPORT_MODEL}): about ${typical:.2f}, at most ${config.MAX_RUN_COST:.2f}.")
    typer.echo("  " + _limit_note(config.MAX_RUN_COST))
    if not config.anthropic_key_set():
        typer.secho("ANTHROPIC_API_KEY is not set. Add it to .env (see .env.example).", fg="red", err=True)
        raise typer.Exit(1)
    if not yes and not typer.confirm("Go ahead?", default=False):
        typer.echo("No model calls made. Nothing charged.")
        raise typer.Exit(0)

    llm = CappedLLM(make_llm(), config.MAX_RUN_COST)
    run_dir = store.new_run_dir()
    started = time.monotonic()
    shutil.copyfile(draft_file, run_dir / "draft.md")
    (run_dir / "about_me.md").write_text(about_me, encoding="utf-8")
    quotes = None
    if (source_run / "quotes.json").is_file():
        quotes = json.loads((source_run / "quotes.json").read_text(encoding="utf-8"))
    check = ReportCheck()
    _use_profile_views(profile, check)
    critic = build_world(llm, profile, who.name, world, verified, by_id, check, _critic_print)  # reused, no call
    (run_dir / "world_model.json").write_text(critic.world.model_dump_json(indent=2))
    critic = critique_own(llm, critic, profile=profile, draft=own, about_me=about_me, person_name=who.name,
                          verified=verified, sources=by_id, check=check, step=_critic_print, now=now_block(who))
    created = now_iso()
    if critic.critique is not None:
        (run_dir / "critique.json").write_text(json.dumps(
            {"world_model_from": origin, "draft": own.model_dump(), "critique": critic.critique.model_dump()},
            indent=2, ensure_ascii=False))
        md = render_own_critique(title=who.name or store.slug, created=created[:10], draft_file=str(draft_file),
                                 draft=own, critic=critic, sources=by_id, quotes=quotes, check=check,
                                 profile_from=origin)
        (run_dir / "critique.md").write_text(md, encoding="utf-8")
        c = critic.critique
        highs = sum(f.severity == "High" for f in c.flags)
        typer.echo(f"Critique: {c.verdict} (likely: {c.likely_action.replace('_', ' ')}), {len(c.flags)} flags "
                   f"({highs} High), {len(c.changes)} changes.")
        typer.echo(f"\nCritique: {run_dir / 'critique.md'}")
        typer.echo(f"Citation check: {check.citations_kept} citations, 0 failures"
                   + (f" ({len(check.dropped)} dropped before writing)." if check.dropped else "."))
        for w in check.warnings:
            typer.secho(f"  Warning: {w}", fg="yellow")
    else:
        typer.secho(f"Critique failed: {critic.error}. Nothing written but the run record.", fg="red", err=True)
    rec = critic.record()
    record = {"command": "critique", "created": created, "profile_from": origin, "draft_file": str(draft_file),
              "draft_snapshot": "draft.md", "about_me_snapshot": "about_me.md",
              "estimate_usd": {"about": round(typical, 4), "at_most": config.MAX_RUN_COST},
              "prices_checked": pricing.LAST_CHECKED, "critic": rec,
              "check": {"citations_kept": check.citations_kept, "failures": 0, "dropped": check.dropped,
                        "removed": check.removed, "softened": check.softened, "inline_ids_removed": check.inline_ids_removed,
                        "warnings": check.warnings},
              "total_input_tokens": rec["input_tokens"], "total_output_tokens": rec["output_tokens"],
              "total_cost_usd": rec["cost_usd"], "seconds": round(time.monotonic() - started, 1)}
    (run_dir / "run.json").write_text(json.dumps(record, indent=2, ensure_ascii=False))
    typer.echo(f"Actual cost: ${rec['cost_usd']:.2f}. Took {record['seconds']:.0f}s.")
    typer.echo(f"Run saved in {run_dir}")
    if critic.error:
        raise typer.Exit(1)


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
