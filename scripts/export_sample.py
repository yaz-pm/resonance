"""Turn one saved run into a public sample: examples/<id>/report.md and docs/samples/<id>.json.

    python scripts/export_sample.py <id> [--run <timestamp>]

Only people listed in examples/samples.json can be exported, so a private profile can't be
published by a mistyped name. A real person's sample shows their rules but no simulated reactions or
guesses about their day: those put invented words in that person's mouth (owner, 2026-12-28). Drafts in
runs saved before YAS-21 are never exported. Makes no network or model calls.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from resonance import config
from resonance.checker import ReportCheck, normalize
from resonance.critic import word_limit
from resonance.models import MatchResult, Profile, WorldModel
from resonance.report import ExtractionStats, render
from resonance.report import KIND_LABELS, PLATFORM_LABELS, SECTION_TITLES, WORLD_TITLES
from resonance.store import PersonStore

ROOT = Path(__file__).resolve().parent.parent


class ExportError(Exception):
    pass


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _ids_in(node) -> set[str]:
    """Every ID under a `source_ids` key, anywhere in the bundle."""
    if isinstance(node, dict):
        found = set(node.get("source_ids") or [])
        return found.union(*(_ids_in(v) for v in node.values()))
    if isinstance(node, list):
        return set().union(*(_ids_in(v) for v in node))
    return set()


def _citations(node) -> int:
    if isinstance(node, dict):
        return len(node.get("source_ids") or []) + sum(_citations(v) for v in node.values())
    return sum(_citations(v) for v in node) if isinstance(node, list) else 0


def _load(entry: dict, run_dir: Path) -> tuple[Profile, MatchResult, WorldModel]:
    """The run's profile, talking points and world model, with the hand corrections in samples.json applied.
    The page lists every one. Validating drops anything the current report doesn't show, such as old drafts."""
    texts = [cls.model_validate(_read(run_dir / f"{n}.json")).model_dump_json()
             for n, cls in (("profile", Profile), ("match", MatchResult))]
    quoted = lambda t: json.dumps(t, ensure_ascii=False)[1:-1]  # as it looks inside the JSON
    for fix in entry.get("corrections", []):
        if sum(t.count(quoted(fix["from"])) for t in texts) != 1:
            raise ExportError(f"correction doesn't match exactly one place: {fix['from']!r}")
        texts = [t.replace(quoted(fix["from"]), quoted(fix["to"])) for t in texts]

    world = WorldModel.model_validate(_read(run_dir / "world_model.json"))
    for fix in entry.get("rule_corrections", []):  # keep only these sources; none left means the rule goes
        rule = next((x for x in world.their_rules if x.text == fix["rule"]), None)
        if rule is None or not set(fix["keep"]) < set(rule.source_ids):
            raise ExportError(f"rule correction doesn't fit a saved rule: {fix['rule']!r}")
        rule.source_ids = fix["keep"]
    world.their_rules = [x for x in world.their_rules if x.source_ids]
    if not _fictional(entry):
        world.daily_reality, world.psychology, world.inbox_behavior = [], [], []
    return Profile.model_validate_json(texts[0]), MatchResult.model_validate_json(texts[1]), world


def _corrections(entry: dict) -> list[dict]:
    """Every hand correction as {what, why}, for the page and the report."""
    out = [{"what": f"\u201c{f['from']}\u201d became \u201c{f['to']}\u201d.", "why": f["why"]}
           for f in entry.get("corrections", [])]
    for f in entry.get("rule_corrections", []):
        what = (f"The rule \u201c{f['rule']}\u201d lost a source." if f["keep"]
                else f"The rule \u201c{f['rule']}\u201d was removed.")
        out.append({"what": what, "why": f["why"]})
    return out


def _titles(entry: dict) -> dict[str, str]:
    """Softer wording for a real person."""
    return SECTION_TITLES if _fictional(entry) else {**SECTION_TITLES, "pet_peeves": "What they push back on"}


def _fictional(entry: dict) -> bool:
    return entry["kind"] == "fictional"


def _message(entry: dict, store: PersonStore, run_dir: Path) -> dict | None:
    """The message the owner wrote and its critique, from the `resonance critique` run named in samples.json."""
    if not entry.get("critique_run"):
        return None
    if not _fictional(entry):
        raise ExportError("a real person's sample can't show a simulated critique")
    folder = store.dir / "runs" / entry["critique_run"]
    saved = _read(folder / "critique.json")
    if saved.get("world_model_from") != run_dir.name or "draft" not in saved:
        raise ExportError(f"{folder.name} isn't a critique of your own message against run {run_dir.name}")
    return {"draft": saved["draft"], "critique": saved["critique"],
            "cost_usd": _read(folder / "run.json")["total_cost_usd"]}


def build_bundle(entry: dict, store: PersonStore, run_dir: Path) -> dict:
    """Everything the page shows for one sample. Fails if a cited quote isn't in its source."""
    run = _read(run_dir / "run.json")
    if run.get("command"):
        raise ExportError(f"{run_dir.name} is a `{run['command']}` run; export a full `resonance run`")
    profile, match, world = _load(entry, run_dir)
    sections = [{"title": title, "points": [p.model_dump() for p in getattr(profile, key)]}
                for key, title in _titles(entry).items()]
    bundle = {
        "id": entry["id"], "name": entry["name"], "about": entry["about"], "kind": entry["kind"],
        "note": entry["note"], "corrections": _corrections(entry), "goal": run["goal"],
        "created": run["created"][:10], "models": run["models"], "cost_usd": run["total_cost_usd"],
        "seconds": run["seconds"], "included_drafting": "drafts" in run,  # runs from before YAS-21
        "profile": sections, "points": match.model_dump(),
        "rules": [p.model_dump() for p in world.their_rules], "word_limit": word_limit(world),
        "world": [{"title": title, "points": [p.model_dump() for p in getattr(world, key)]}
                  for key, title in WORLD_TITLES.items() if key != "their_rules" and getattr(world, key)],
    }
    in_report = _citations(bundle)
    bundle["message"] = _message(entry, store, run_dir)

    by_id = {s.id: s for s in store.all_sources()}
    findings = [f for p in sorted(store.findings_dir.glob("chunk_*.json")) for f in _read(p)["findings"]]
    quotes: dict[str, list[str]] = {}
    for f in findings:
        for c in f["citations"]:
            if normalize(c["quote"]) not in normalize(by_id[c["source_id"]].text):
                raise ExportError(f"{c['source_id']}: a quote isn't in its source")
            kept = quotes.setdefault(c["source_id"], [])
            if c["quote"] not in kept:
                kept.append(c["quote"])

    bundle["sources"] = {}
    for sid in sorted(_ids_in(bundle), key=lambda i: (i[0], int(i[1:]))):
        s = by_id[sid]
        if sid not in quotes:
            raise ExportError(f"{sid}: cited but has no checked quote (was extraction run again since?)")
        if s.platform == "pasted":
            stem = Path(s.title or "").stem  # sample posts are named <date>-<platform>.md
            date, platform = stem[:10], PLATFORM_LABELS.get(stem[11:], "Pasted text")
            label = f"{platform} post" if stem[11:] in PLATFORM_LABELS else platform
        else:
            date, label = (s.published_at or "")[:10], f"{PLATFORM_LABELS[s.platform]} {KIND_LABELS[s.kind]}"
        bundle["sources"][sid] = {"date": date, "label": label, "url": s.url, "quotes": quotes[sid],
                                  "text": s.text.strip() if entry.get("full_text") else None}
    ext = run["extraction"]
    bundle["check"] = {
        "sources_read": len([s for s in by_id.values() if s.text.strip()]),
        "quotes_matched": sum(len(f["citations"]) for f in findings),
        "quotes_dropped": ext["dropped_citations"],
        "citations_in_report": in_report,
    }
    return bundle


def build_report(entry: dict, store: PersonStore, run_dir: Path) -> str:
    run, (profile, match, world) = _read(run_dir / "run.json"), _load(entry, run_dir)
    ext = run["extraction"]
    count = _citations([m.model_dump() for m in (profile, match, world)])
    text = render(title=entry["name"], goal=run["goal"], created=run["created"][:10], models=run["models"],
                  profile=profile, match=match, match_skipped=None, sources={s.id: s for s in store.all_sources()},
                  quotes=_read(run_dir / "quotes.json"), world=world,
                  extraction=ExtractionStats(ext["passed"], ext["failed"], ext["dropped_citations"]),
                  check=ReportCheck(citations_kept=count))
    for key, title in _titles(entry).items():
        text = text.replace(f"### {SECTION_TITLES[key]}\n", f"### {title}\n")
    fixes = _corrections(entry)
    if fixes:
        text += "\n## Corrected by hand\n\n" + "".join(f"- {f['what']} {f['why']}\n" for f in fixes)
    return text


def export(sample_id: str, run_name: str | None = None, root: Path = ROOT) -> Path:
    entries = _read(root / "examples" / "samples.json")
    entry = next((e for e in entries if e["id"] == sample_id), None)
    if entry is None:
        raise ExportError(f"'{sample_id}' isn't in examples/samples.json, so it can't be published")
    store = PersonStore(config.data_dir(), entry["person"])
    run_name = run_name or entry.get("run")
    run_dir = store.dir / "runs" / run_name if run_name else store.latest_profile_run()
    if run_dir is None or not all((run_dir / f"{n}.json").is_file() for n in ("profile", "match", "world_model")):
        raise ExportError(f"no finished run for '{entry['person']}'")
    bundle = build_bundle(entry, store, run_dir)

    out = root / "docs" / "samples"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{sample_id}.json"
    path.write_text(json.dumps(bundle, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    ready = [{k: e[k] for k in ("id", "name", "kind")} for e in entries if (out / f"{e['id']}.json").is_file()]
    (out / "index.json").write_text(json.dumps(ready, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    folder = root / "examples" / sample_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.md").write_text(f"> {entry['note']}\n\n{build_report(entry, store, run_dir)}", encoding="utf-8")
    if bundle["message"]:
        text = (store.dir / "runs" / entry["critique_run"] / "critique.md").read_text(encoding="utf-8")
        (folder / "critique.md").write_text(f"> {entry['note']}\n\n{text}", encoding="utf-8")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sample_id")
    parser.add_argument("--run", help="run folder name (default: the one in samples.json, or the newest)")
    args = parser.parse_args()
    try:
        print(f"Wrote {export(args.sample_id, args.run)}")
    except ExportError as e:
        sys.exit(f"Not exported: {e}")
