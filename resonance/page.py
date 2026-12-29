"""Save a run as one web page (report.html or critique.html), in the same layout as the public sample (YAS-30).

The layout lives only in docs/index.html. A private page is that file with the run's data written into it, so it
opens straight from disk and nothing leaves the computer. Everything is read back from the run's own folder.
"""

from __future__ import annotations

import json
from pathlib import Path

from .critic import word_limit
from .models import Critique, MatchResult, Profile, WorldModel
from .report import ACTIONS, KIND_LABELS, PLATFORM_LABELS, SECTION_TITLES, WORLD_TITLES, is_dont
from .store import PersonStore
from .support import REMOVED

TEMPLATE = Path(__file__).resolve().parent.parent / "docs" / "index.html"
FOLLOWED = {"yes": "You followed it", "partly": "You partly followed it", "no": "You didn't follow it"}


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def critique_groups(c: Critique) -> list[dict]:
    """The critique as titled lists of points. The public sample uses this too, then drops points with no source."""
    close = c.close_read if c.survived_gut else None
    labels = (("motivation_fit", "What they want and what's offered"), ("bridge", "The connection"),
              ("credibility", "Credibility"), ("ask_worth_it", "Is the ask worth it"))
    order, b = {"High": 0, "Medium": 1, "Low": 2}, c.brief_check
    groups = [
        ("Would they reply?", [{"label": f"{c.verdict}, and most likely to {ACTIONS[c.likely_action]}",
                                "text": c.verdict_reason, "source_ids": c.verdict_source_ids}]),
        ("Compared with the brief", [{"label": FOLLOWED[b.followed] + (", and the critic disagrees with it" if b.disagrees else ""),
                                      "text": b.text, "source_ids": b.source_ids}] if b else []),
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
    return [{"title": title, "points": points} for title, points in groups if points]


def ids_in(node) -> set[str]:
    """Every ID under a `source_ids` key, anywhere in the data."""
    if isinstance(node, dict):
        return set(node.get("source_ids") or []).union(*(ids_in(v) for v in node.values()))
    return set().union(*(ids_in(v) for v in node)) if isinstance(node, list) else set()


def build(store: PersonStore, run_dir: Path) -> dict:
    """What the page shows for one run. A critique also shows the brief it was compared with."""
    run = _read(run_dir / "run.json")
    base = store.dir / "runs" / run["brief_from"] if run.get("command") == "critique" else run_dir
    base_run, person = _read(base / "run.json"), store.load_person()
    profile = Profile.model_validate(_read(base / "profile.json"))
    saved = _read(base / "match.json")
    match = MatchResult.model_validate(saved) if saved else None
    raw_world = _read(run_dir / "world_model.json")
    world = WorldModel.model_validate(raw_world) if raw_world else None
    c, check = _read(run_dir / "critique.json"), run.get("check", {})
    data = {
        "private": True, "id": "report", "name": person.name or store.slug, "about": "", "goal": base_run.get("goal"),
        "created": run["created"][:10], "tab": "critique" if c else "brief",
        "cost_usd": run["total_cost_usd"], "seconds": run["seconds"],
        "profile": [{"title": t, "points": [p.model_dump() for p in getattr(profile, k)]} for k, t in SECTION_TITLES.items()],
        "world": [{"title": t, "points": [p.model_dump() for p in getattr(world, k)]}
                  for k, t in WORLD_TITLES.items() if k != "their_rules"] if world else [],
        "points": match.model_dump() if match else None,
        "no_brief": "" if match else (base_run.get("match") or {}).get("skipped") or "that step failed",
        "rules": [{**p.model_dump(), "text": p.text + ("" if p.stated else " (inferred)"), "dont": is_dont(p.text)}
                  for p in world.their_rules] if world else [],
        "word_limit": word_limit(world), "rules_note": "", "message": None,
        "warnings": check.get("warnings", []),
        "corrections": [{"what": f"\u201c{x['before']}\u201d became \u201c{x['after']}\u201d.", "why": x["why"]} for x in check.get("softened", [])]
                       + [{"what": f"Left out: {x}", "why": ""} for x in check.get("removed", []) + check.get("dropped", [])],
    }
    if c:
        groups = critique_groups(Critique.model_validate(c["critique"]))
        for g in groups:
            g["points"] = [p for p in g["points"] if p["text"] != REMOVED["prediction"]]
        data["message"] = {"label": "How they'd likely read your message", "draft": c["draft"],
                           "groups": [g for g in groups if g["points"]]}
    by_id, quotes = {s.id: s for s in store.all_sources()}, _read(base / "quotes.json") or {}
    data["sources"] = {i: {"date": (s.published_at or "")[:10], "url": s.url, "text": s.text.strip(),
                           "label": f"{PLATFORM_LABELS.get(s.platform, 'Pasted text')} {KIND_LABELS.get(s.kind, s.kind)}"
                                    if s.platform != "pasted" else f"Pasted: {s.title or 'text'}",
                           "quotes": [quotes[i]] if quotes.get(i) else []}
                       for i in sorted(ids_in(data)) if (s := by_id.get(i))}
    data["check"] = {"sources_read": sum(1 for s in by_id.values() if s.text.strip()),
                     "citations_in_report": check.get("citations_kept", 0)}
    return data


def write_page(store: PersonStore, run_dir: Path) -> Path | None:
    """The page's path, or None if the layout file isn't there (it comes with the repo, not the package)."""
    if not TEMPLATE.is_file():
        return None
    data = build(store, run_dir)
    # "<" is escaped, so no text in a post can close the script tag
    script = f"<script>window.RESONANCE = {json.dumps(data, ensure_ascii=False).replace('<', chr(92) + 'u003c')};</script>\n"
    html = TEMPLATE.read_text(encoding="utf-8").replace("\n<script>\n", "\n" + script + "<script>\n", 1)
    path = run_dir / ("critique.html" if data["message"] else "report.html")
    path.write_text(html, encoding="utf-8")
    return path
