"""Turn one saved run into a public sample: examples/<id>/report.md and docs/samples/<id>.json.

    python scripts/export_sample.py <id> [--run <timestamp>]

Only people listed in examples/samples.json can be exported, so a private profile can't be published by a
mistyped name. The writer's biggest gap is never exported. The page shows the person's rules but no guesses about their day. A critique of the owner's
own message is shown as a prediction in the third person, and only its points with a source are published
(owner, 2026-12-28). Drafts in runs saved before YAS-21 are never exported. No network or model calls.

    python scripts/export_sample.py <id> --corrected-copy <folder>

copies the sample's data with the hand corrections applied, so `resonance critique` (with RESONANCE_DATA_DIR
set to that folder) reads the same profile the page shows. Copy the critique's run folder back afterwards.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

from resonance import config
from resonance.checker import OTHERS_VIEW, ReportCheck, normalize
from resonance.critic import word_limit
from resonance.models import Critique, MatchResult, Profile, WorldModel
from resonance.report import is_dont, ExtractionStats, render
from resonance.report import ACTIONS, KIND_LABELS, PLATFORM_LABELS, SECTION_TITLES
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
    parts = [cls.model_validate(_read(run_dir / f"{n}.json")).model_dump()
             for n, cls in (("profile", Profile), ("match", MatchResult))]
    for fix in entry.get("corrections", []):
        if _fix(parts, fix) != 1:
            raise ExportError(f"correction doesn't match exactly one place: {fix['from']!r}")

    world = WorldModel.model_validate(_read(run_dir / "world_model.json"))
    for fix in entry.get("rule_corrections", []):  # keep only these sources; none left means the rule goes
        rule = next((x for x in world.their_rules if x.text == fix["rule"]), None)
        if rule is None or not set(fix["keep"]) < set(rule.source_ids):
            raise ExportError(f"rule correction doesn't fit a saved rule: {fix['rule']!r}")
        rule.source_ids = fix["keep"]
    world.their_rules = [x for x in world.their_rules if x.source_ids]
    world.daily_reality, world.psychology, world.inbox_behavior = [], [], []  # guesses about their day stay private
    return Profile.model_validate(parts[0]), MatchResult.model_validate(parts[1]), world


def _fix(node, fix: dict) -> int:
    """Apply one hand correction wherever its text appears, and to that point's sources: `drop` and `add` list IDs.
    Returns how many places matched."""
    if isinstance(node, list):
        return sum(_fix(v, fix) for v in node)
    if not isinstance(node, dict):
        return 0
    found = sum(_fix(v, fix) for v in node.values())
    for key, text in node.items():
        if isinstance(text, str) and fix["from"] in text:
            found += text.count(fix["from"])
            node[key] = text.replace(fix["from"], fix.get("to", fix["from"]))
            if "source_ids" in node:
                node["source_ids"] = [i for i in node["source_ids"] if i not in fix.get("drop", [])] + fix.get("add", [])
    return found


def _what(f: dict) -> str:
    if f.get("private"):  # listed, but without repeating the detail it takes out
        return "A detail about the writer was left out."
    if f.get("remove"):
        return f"The suggested wording \u201c{f['from']}\u201d was removed."
    if "to" in f:
        return f"\u201c{f['from']}\u201d became \u201c{f['to']}\u201d" + ("" if f['to'].endswith(".") else ".")
    return f"The sources for \u201c{f['from']}\u201d were changed."


def _corrections(entry: dict) -> list[dict]:
    """Every hand correction as {what, why}, for the page and the report."""
    out = [{"what": _what(f), "why": f["why"]}
           for f in entry.get("corrections", []) + (entry.get("critique_corrections", []) if entry.get("critique_run") else [])]
    for f in entry.get("rule_corrections", []):
        what = (f"The rule \u201c{f['rule']}\u201d lost a source." if f["keep"]
                else f"The rule \u201c{f['rule']}\u201d was removed.")
        out.append({"what": what, "why": f["why"]})
    return out


TITLES = {**SECTION_TITLES, "pet_peeves": "What they push back on"}  # softer wording for a public page
QUOTED = re.compile(r"[\"\u201c][^\"\u201d]*[\"\u201d]|(?<!\w)['\u2018][^'\u2019]*(?:['\u2019](?=\w)[^'\u2019]*)*['\u2019](?!\w)")
FIRST_PERSON = re.compile(r"\b(I|me|my|mine|myself|we|us|our|ours)\b(?!\.)")


def _fix_critique(node, fix: dict) -> int:
    """Apply one hand correction to a saved critique, and drop the sources it says don't back the point.
    Returns how many places matched."""
    if isinstance(node, list):
        return sum(_fix_critique(v, fix) for v in node)
    if not isinstance(node, dict):
        return 0
    found = sum(_fix_critique(v, fix) for v in node.values())
    for key in ("text", "issue", "why", "verdict_reason", "subject_reaction", "opening_reaction"):  # never the message
        if isinstance(node.get(key), str) and fix["from"] in node[key]:
            found += node[key].count(fix["from"])
            node[key] = node[key].replace(fix["from"], fix["to"])
            ids = {"verdict_reason": "verdict_source_ids", "subject_reaction": "first_look_source_ids",
                   "opening_reaction": "first_look_source_ids"}.get(key, "source_ids")
            node[ids] = [i for i in node[ids] if i not in fix.get("drop", [])]
    return found


def _message(entry: dict, store: PersonStore, run_dir: Path) -> dict | None:
    """The message the owner wrote and the predicted reaction to it, from the `resonance critique` run named in
    samples.json. Keeps only points with a source, and refuses one written as if by the person."""
    if not entry.get("critique_run"):
        return None
    folder = store.dir / "runs" / entry["critique_run"]
    saved = _read(folder / "critique.json")
    if saved.get("world_model_from") != run_dir.name or "draft" not in saved:
        raise ExportError(f"{folder.name} isn't a critique of your own message against run {run_dir.name}")
    for fix in [f for f in entry.get("critique_corrections", []) if f.get("remove")]:
        changes = saved["critique"]["changes"]
        kept = [c for c in changes if fix["from"] not in c["rewrite"]]
        if len(kept) != len(changes) - 1:
            raise ExportError(f"critique correction doesn't match exactly one suggestion: {fix['from']!r}")
        saved["critique"]["changes"] = kept
    for fix in [f for f in entry.get("critique_corrections", []) if not f.get("remove")]:
        if _fix_critique(saved["critique"], fix) != 1:
            raise ExportError(f"critique correction doesn't match exactly one place: {fix['from']!r}")
    c, left_out = Critique.model_validate(saved["critique"]), 0

    def keep(points: list[dict]) -> list[dict]:
        nonlocal left_out
        for p in points:
            if FIRST_PERSON.search(QUOTED.sub("", p["text"])):
                raise ExportError(f"the critique speaks in the first person: {p['text']!r}")
        kept = [p for p in points if p["source_ids"]]
        left_out += len(points) - len(kept)
        return kept

    close = c.close_read if c.survived_gut else None
    labels = (("motivation_fit", "What they want and what's offered"), ("bridge", "The connection"),
              ("credibility", "Credibility"), ("ask_worth_it", "Is the ask worth it"))
    order = {"High": 0, "Medium": 1, "Low": 2}
    groups = [
        ("Would they reply?", [{"label": f"{c.verdict}, and most likely to {ACTIONS[c.likely_action]}",
                                "text": c.verdict_reason, "source_ids": c.verdict_source_ids}]),
        ("First two seconds", [{"text": f"{c.subject_reaction} {c.opening_reaction}",
                                "source_ids": c.first_look_source_ids}]),
        ("Closer read", [{"label": label, "text": getattr(close, key).text, "source_ids": getattr(close, key).source_ids}
                         for key, label in labels] if close else []),
        ("Problems", [{"severity": f.severity, "label": f.kind[0].upper() + f.kind[1:], "text": f.issue, "source_ids": f.source_ids}
                      for f in sorted(c.flags, key=lambda f: order[f.severity])]),
        ("Suggested changes", [{"now": ch.current, "try": ch.rewrite, "question": ch.needs_confirmation,
                                "text": ch.why + (f" Check first: {ch.deadline_passed}" if ch.deadline_passed else ""),
                                "source_ids": ch.source_ids} for ch in c.changes]),
    ]
    shown = [{"title": title, "points": points} for title, raw in groups if (points := keep(raw))]
    return {"label": entry["critique_label"], "note": entry.get("critique_note", ""), "draft": saved["draft"], "groups": shown, "left_out": left_out,
            "cost_usd": _read(folder / "run.json")["total_cost_usd"]}


def _message_report(m: dict) -> str:
    out = [f"## {m['label']}", "", "_A simulation by Claude to improve a message, not what the person thinks._", "",
           *([m["note"], ""] if m["note"] else []), "### The message", "", f"**Subject:** {m['draft']['subject'] or '_(none)_'}", "", m["draft"]["body"].strip(), ""]
    for g in m["groups"]:
        out += [f"### {g['title']}", ""]
        for p in g["points"]:
            if "now" in p:
                fix = f"**Question for the writer:** {p['try']}" if p["question"] else f"**Try:** \"{p['try']}\""
                out += [f"- **Now:** \"{' '.join(p['now'].split())}\"  ", f"  {' '.join(fix.split())}  "]
            head = " · ".join(x for x in (p.get("severity"), p.get("label")) if x)
            out.append(("  " if "now" in p else "- ") + (f"**{head}.** " if head else "")
                       + f"{p['text']} [{', '.join(p['source_ids'])}]")
        out.append("")
    if m["left_out"]:
        out += [f"_Points left out because they had no source: {m['left_out']}._", ""]
    return "\n".join(out) + "\n"


def build_bundle(entry: dict, store: PersonStore, run_dir: Path) -> dict:
    """Everything the page shows for one sample. Fails if a cited quote isn't in its source."""
    run = _read(run_dir / "run.json")
    if run.get("command"):
        raise ExportError(f"{run_dir.name} is a `{run['command']}` run; export a full `resonance run`")
    profile, match, world = _load(entry, run_dir)
    sections = [{"title": title, "points": [p.model_dump() for p in getattr(profile, key)]}
                for key, title in TITLES.items()]
    bundle = {
        "id": entry["id"], "name": entry["name"], "about": entry["about"],
        "intro": entry.get("intro", ""), "note": entry["note"], "corrections": _corrections(entry), "goal": run["goal"],
        "created": run["created"][:10], "models": run["models"], "cost_usd": run["total_cost_usd"],
        "seconds": run["seconds"], "included_drafting": "drafts" in run,  # runs from before YAS-21
        "profile": sections, "points": match.model_dump(exclude={"gap"}),  # the writer's gap stays private (owner, 2026-12-28)
        "rules": [{**p.model_dump(), "dont": is_dont(p.text)} for p in world.their_rules], "word_limit": word_limit(world),
        "rules_note": entry.get("rules_note", ""),
    }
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
    others = ext["drop_reasons"].get(OTHERS_VIEW, 0)  # real quotes, but not the person's own view (YAS-22)
    bundle["check"] = {
        "sources_read": len([s for s in by_id.values() if s.text.strip()]),
        "quotes_matched": sum(len(f["citations"]) for f in findings),
        "quotes_dropped": ext["dropped_citations"] - others, "others_views_dropped": others,
        "citations_in_report": _citations([bundle["profile"], bundle["points"], bundle["rules"], bundle["message"]]),
    }
    return bundle


def build_report(entry: dict, store: PersonStore, run_dir: Path, message: dict | None) -> str:
    run, (profile, match, world) = _read(run_dir / "run.json"), _load(entry, run_dir)
    ext = run["extraction"]
    count = _citations([m.model_dump() for m in (profile, match, world)] + [message])
    text = render(title=entry["name"], goal=run["goal"], created=run["created"][:10], models=run["models"],
                  profile=profile, match=match, match_skipped=None, sources={s.id: s for s in store.all_sources()},
                  quotes=_read(run_dir / "quotes.json"), world=world, also_cited=_ids_in(message),
                  extraction=ExtractionStats(ext["passed"], ext["failed"], ext["dropped_citations"]),
                  check=ReportCheck(citations_kept=count))
    text = re.sub(r"## Biggest gap .*?(?=## Profile\n)", "", text, count=1, flags=re.S)
    for key, title in TITLES.items():
        text = text.replace(f"### {SECTION_TITLES[key]}\n", f"### {title}\n")
    if entry.get("rules_note"):
        text = text.replace("### Their rules\n", f"### Their rules\n\n_{entry['rules_note']}_\n", 1).replace(
            " _(inferred from their posts)_", "")  # the note above says it once
    if message:
        text = text.replace("\n## Sources\n", f"\n{_message_report(message)}\n## Sources\n", 1)
    fixes = _corrections(entry)
    if fixes:
        text += "\n## Corrected by hand\n\n" + "".join(f"- {f['what']} {f['why']}\n" for f in fixes)
    return text


def _find(sample_id: str, run_name: str | None, root: Path) -> tuple[list[dict], dict, PersonStore, Path]:
    entries = _read(root / "examples" / "samples.json")
    entry = next((e for e in entries if e["id"] == sample_id), None)
    if entry is None:
        raise ExportError(f"'{sample_id}' isn't in examples/samples.json, so it can't be published")
    store = PersonStore(config.data_dir(), entry["person"])
    private = store.dir / "private_corrections.json"  # in data/, because samples.json is public too
    if private.is_file():
        entry["corrections"] = entry.get("corrections", []) + [{**f, "private": True} for f in _read(private)]
    run_name = run_name or entry.get("run")
    run_dir = store.dir / "runs" / run_name if run_name else store.latest_profile_run()
    if run_dir is None or not all((run_dir / f"{n}.json").is_file() for n in ("profile", "match", "world_model")):
        raise ExportError(f"no finished run for '{entry['person']}'")
    return entries, entry, store, run_dir


def corrected_copy(sample_id: str, target: Path, root: Path = ROOT) -> Path:
    """The sample's sources and run in a new data folder, with the hand corrections applied."""
    _, entry, store, run_dir = _find(sample_id, None, root)
    profile, _, world = _load(entry, run_dir)
    copy = PersonStore(target, entry["person"])
    if copy.dir.exists():
        raise ExportError(f"{copy.dir} already exists")
    shutil.copytree(store.dir, copy.dir, ignore=shutil.ignore_patterns("runs", "world_models"))
    new_run = copy.dir / "runs" / run_dir.name
    new_run.mkdir(parents=True)
    for name in ("run.json", "quotes.json"):
        shutil.copyfile(run_dir / name, new_run / name)
    (new_run / "profile.json").write_text(profile.model_dump_json(indent=2), encoding="utf-8")
    path = copy.world_model_path(run_dir.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(world.model_dump_json(indent=2), encoding="utf-8")
    return copy.dir


def export(sample_id: str, run_name: str | None = None, root: Path = ROOT) -> Path:
    entries, entry, store, run_dir = _find(sample_id, run_name, root)
    bundle = build_bundle(entry, store, run_dir)

    out = root / "docs" / "samples"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{sample_id}.json"
    path.write_text(json.dumps(bundle, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    ready = [{k: e[k] for k in ("id", "name")} for e in entries if (out / f"{e['id']}.json").is_file()]
    (out / "index.json").write_text(json.dumps(ready, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    folder = root / "examples" / sample_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.md").write_text(f"> {entry['note']}\n\n{build_report(entry, store, run_dir, bundle['message'])}", encoding="utf-8")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sample_id")
    parser.add_argument("--run", help="run folder name (default: the one in samples.json, or the newest)")
    parser.add_argument("--corrected-copy", type=Path, metavar="FOLDER", help="only copy the corrected data there")
    args = parser.parse_args()
    try:
        if args.corrected_copy:
            print(f"Wrote {corrected_copy(args.sample_id, args.corrected_copy)}")
            sys.exit(0)
        print(f"Wrote {export(args.sample_id, args.run)}")
    except ExportError as e:
        sys.exit(f"Not exported: {e}")
