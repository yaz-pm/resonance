"""Turn one saved run into a public sample: examples/<id>/report.md and docs/samples/<id>.json.

    python scripts/export_sample.py <id> [--run <timestamp>]

Only people listed in examples/samples.json can be exported, so a private profile can't be
published by a mistyped name. For a real person the critique and rewrites are left out: they put invented
first-person words in that person's mouth (owner, 2026-12-28). Makes no network or model calls.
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


def _corrected(entry: dict, run_dir: Path) -> tuple[dict, dict]:
    """The profile and match with the hand corrections in samples.json applied. The page lists every one."""
    texts = [(run_dir / f"{n}.json").read_text(encoding="utf-8") for n in ("profile", "match")]
    fixes = entry.get("corrections", [])
    if fixes and _shows_critique(entry):
        raise ExportError("corrections aren't supported for a sample that shows its critique")
    quoted = lambda t: json.dumps(t, ensure_ascii=False)[1:-1]  # as it looks inside the JSON file
    for fix in fixes:
        if sum(t.count(quoted(fix["from"])) for t in texts) != 1:
            raise ExportError(f"correction doesn't match exactly one place: {fix['from']!r}")
        texts = [t.replace(quoted(fix["from"]), quoted(fix["to"])) for t in texts]
    return json.loads(texts[0]), json.loads(texts[1])


def _titles(entry: dict) -> dict[str, str]:
    """Softer wording for a real person."""
    return SECTION_TITLES if _shows_critique(entry) else {**SECTION_TITLES, "pet_peeves": "What they push back on"}


def _shows_critique(entry: dict) -> bool:
    return entry["kind"] == "fictional"


def build_bundle(entry: dict, store: PersonStore, run_dir: Path) -> dict:
    """Everything the page shows for one sample. Fails if a cited quote isn't in its source."""
    run = _read(run_dir / "run.json")
    if run.get("command"):
        raise ExportError(f"{run_dir.name} is a `{run['command']}` run; export a full `resonance run`")
    profile, match = _corrected(entry, run_dir)
    critique, world = _read(run_dir / "critique.json"), _read(run_dir / "world_model.json")
    versions = [{**v, "breaks_rules": r["breaks_rules"], "words": r["words"]}
                for v, r in zip(critique["versions"], run["critic"]["versions"], strict=True)]
    bundle = {
        "id": entry["id"], "name": entry["name"], "about": entry["about"], "kind": entry["kind"],
        "note": entry["note"], "corrections": entry.get("corrections", []), "goal": run["goal"], "created": run["created"][:10], "models": run["models"],
        "cost_usd": run["total_cost_usd"], "seconds": run["seconds"],
        "profile": [{"title": title, "points": profile[key]} for key, title in _titles(entry).items()],
        "match": {k: match[k] for k in ("overlaps", "gap", "lead_angle")},
        "drafts": match["drafts"],
        "word_limit": word_limit(WorldModel.model_validate(world)),
    }
    if _shows_critique(entry):
        bundle |= {"world": [{"title": title.split(" (")[0], "points": world[key]} for key, title in WORLD_TITLES.items()],
                   "gut": critique["gut_pass"], "picked": critique["picked"], "versions": versions,
                   "stop_reason": critique["stop_reason"]}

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
    ext, check = run["extraction"], run["check"]
    bundle["check"] = {
        "sources_read": len([s for s in by_id.values() if s.text.strip()]),
        "quotes_matched": sum(len(f["citations"]) for f in findings),
        "quotes_dropped": ext["dropped_citations"],
        "citations_in_report": check["citations_kept"] if _shows_critique(entry) else _citations([profile, match]),
        "claims_removed": len(check["removed"]),
    }
    return bundle


def report_without_critique(entry: dict, store: PersonStore, run_dir: Path) -> str:
    run, (profile, match) = _read(run_dir / "run.json"), _corrected(entry, run_dir)
    ext = run["extraction"]
    text = render(title=entry["name"], goal=run["goal"], created=run["created"][:10], models=run["models"],
                  profile=Profile.model_validate(profile), match=MatchResult.model_validate(match), match_skipped=None,
                  sources={s.id: s for s in store.all_sources()}, quotes=_read(run_dir / "quotes.json"),
                  extraction=ExtractionStats(ext["passed"], ext["failed"], ext["dropped_citations"]),
                  check=ReportCheck(citations_kept=_citations([profile, match])))
    for key, title in _titles(entry).items():
        text = text.replace(f"### {SECTION_TITLES[key]}\n", f"### {title}\n")
    fixes = entry.get("corrections", [])
    if fixes:
        text += "\n## Corrected by hand\n\n" + "".join(
            f"- \"{f['from']}\" became \"{f['to']}\". {f['why']}\n" for f in fixes)
    return text


def export(sample_id: str, run_name: str | None = None, root: Path = ROOT) -> Path:
    entries = _read(root / "examples" / "samples.json")
    entry = next((e for e in entries if e["id"] == sample_id), None)
    if entry is None:
        raise ExportError(f"'{sample_id}' isn't in examples/samples.json, so it can't be published")
    store = PersonStore(config.data_dir(), entry["person"])
    run_dir = store.dir / "runs" / run_name if run_name else store.latest_profile_run()
    if run_dir is None or not (run_dir / "critique.json").is_file():
        raise ExportError(f"no finished run with a critique for '{entry['person']}'")
    bundle = build_bundle(entry, store, run_dir)

    out = root / "docs" / "samples"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{sample_id}.json"
    path.write_text(json.dumps(bundle, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    ready = [{k: e[k] for k in ("id", "name", "kind")} for e in entries if (out / f"{e['id']}.json").is_file()]
    (out / "index.json").write_text(json.dumps(ready, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    folder = root / "examples" / sample_id
    folder.mkdir(parents=True, exist_ok=True)
    report = ((run_dir / "report.md").read_text(encoding="utf-8") if _shows_critique(entry)
              else report_without_critique(entry, store, run_dir))
    (folder / "report.md").write_text(f"> {entry['note']}\n\n{report}", encoding="utf-8")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sample_id")
    parser.add_argument("--run", help="run folder name (default: the newest full run)")
    args = parser.parse_args()
    try:
        print(f"Wrote {export(args.sample_id, args.run)}")
    except ExportError as e:
        sys.exit(f"Not exported: {e}")
