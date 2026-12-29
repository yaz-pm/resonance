"""Per-person storage on disk: data/people/<slug>/.

Layout:
  person.json              Person record (handles, entity ID, fetch dates, ID counters)
  sources/linkedin.json    list of Source (P#)
  sources/x.json           list of Source (P#)
  sources/pasted/S#.md     pasted text, one file per source
  sources/pasted.json      list of Source (S#) with the text included
  fetch_log.jsonl          one line per Social Fetch call: time, route, requestId, credits, items
  findings/chunk_NN.json   checked findings from the latest extraction, one file per chunk
  runs/<timestamp>/        one folder per run: settings, token counts, cost and check results
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .models import Person, Source
from .socialfetch import CallRecord, RawPost

SLUG_RE = re.compile(r"[^a-z0-9-]+")


def slugify(text: str) -> str:
    slug = SLUG_RE.sub("-", text.strip().lower()).strip("-")
    return slug or "person"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class PersonStore:
    def __init__(self, root: Path, slug: str):
        self.slug = slugify(slug)
        self.dir = root / "people" / self.slug
        self.sources_dir = self.dir / "sources"
        self.findings_dir = self.dir / "findings"

    # --- person -----------------------------------------------------------------------

    def exists(self) -> bool:
        return (self.dir / "person.json").exists()

    def load_person(self) -> Person:
        path = self.dir / "person.json"
        if path.exists():
            return Person.model_validate_json(path.read_text())
        return Person(slug=self.slug)

    def save_person(self, person: Person) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "person.json").write_text(person.model_dump_json(indent=2))

    # --- fetched sources ----------------------------------------------------------------

    def _platform_path(self, platform: str) -> Path:
        return self.sources_dir / f"{platform}.json"

    def load_sources(self, platform: str) -> list[Source]:
        path = self._platform_path(platform)
        if not path.exists():
            return []
        return [Source.model_validate(s) for s in json.loads(path.read_text())]

    def has_sources(self, platform: str) -> bool:
        return self._platform_path(platform).exists()

    def merge_fetched(self, person: Person, platform: str, raw: list[RawPost]) -> tuple[int, int]:
        """Add fetched posts. Existing posts keep their P-ID (their text and metrics are
        updated); new posts get the next P numbers, oldest first. Returns (new, total)."""
        existing = self.load_sources(platform)
        by_pid = {s.platform_id: s for s in existing}
        new_posts: list[RawPost] = []
        for r in raw:
            if r.platform_id in by_pid:
                s = by_pid[r.platform_id]
                s.text, s.metrics, s.kind = r.text or s.text, r.metrics or s.metrics, r.kind
            elif r.platform_id not in {n.platform_id for n in new_posts}:
                new_posts.append(r)
        new_posts.sort(key=lambda r: r.published_at or "")
        for r in new_posts:
            existing.append(Source(
                id=f"P{person.next_post_number}", platform=platform, platform_id=r.platform_id,
                kind=r.kind, url=r.url, published_at=r.published_at, text=r.text, metrics=r.metrics,
            ))
            person.next_post_number += 1
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        self._platform_path(platform).write_text(
            json.dumps([s.model_dump() for s in existing], indent=2, ensure_ascii=False))
        person.fetched_at[platform] = now_iso()
        return len(new_posts), len(existing)

    def save_fetched(self, person: Person, platform: str, raw: list[RawPost]) -> tuple[int, int]:
        """Save the posts, plus the name and headline they carry, whether or not the fetch finished."""
        person.name = person.name or next((p.author_name for p in raw if p.author_name), None)
        headline = next((p.author_headline for p in raw if p.author_headline), None)
        if headline:  # what they do now, which old posts can't show (YAS-24)
            person.headline, person.headline_at = headline, now_iso()
        return self.merge_fetched(person, platform, raw)

    # --- pasted sources -----------------------------------------------------------------

    def load_pasted(self) -> list[Source]:
        path = self.sources_dir / "pasted.json"
        if not path.exists():
            return []
        return [Source.model_validate(s) for s in json.loads(path.read_text())]

    def add_pasted(self, person: Person, file: Path) -> tuple[Source, bool]:
        """Save a pasted file as S#. The same content pasted again keeps its ID.
        Returns (source, is_new)."""
        text = file.read_text(encoding="utf-8")
        digest = hashlib.sha256(text.encode()).hexdigest()
        pasted = self.load_pasted()
        for s in pasted:
            if s.platform_id == digest:
                return s, False
        source = Source(id=f"S{person.next_pasted_number}", platform="pasted", platform_id=digest,
                        kind="pasted", text=text, title=file.name)
        person.next_pasted_number += 1
        pasted.append(source)
        folder = self.sources_dir / "pasted"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{source.id}.md").write_text(text, encoding="utf-8")
        (self.sources_dir / "pasted.json").write_text(
            json.dumps([s.model_dump() for s in pasted], indent=2, ensure_ascii=False))
        return source, True

    # --- everything ---------------------------------------------------------------------

    def all_sources(self) -> list[Source]:
        return self.load_sources("linkedin") + self.load_sources("x") + self.load_pasted()

    def log_call(self, record: CallRecord) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with (self.dir / "fetch_log.jsonl").open("a") as f:
            f.write(json.dumps({"time": now_iso(), "route": record.route,
                                "requestId": record.request_id, "credits": record.credits,
                                "items": record.items}) + "\n")

    def new_run_dir(self) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = self.dir / "runs" / stamp
        n = 1
        while True:  # two runs in the same second, even started side by side
            try:
                path.mkdir(parents=True)
                return path
            except FileExistsError:
                n += 1
                path = self.dir / "runs" / f"{stamp}-{n}"

    def world_model_path(self, profile_run: str) -> Path:
        """The shared world model built from the profile written by run `profile_run` (YAS-10)."""
        return self.dir / "world_models" / f"{profile_run}.json"

    def latest_profile_run(self) -> Path | None:
        """The newest run folder that holds a checked profile.json, or None."""
        runs = self.dir / "runs"
        if not runs.is_dir():
            return None
        found = [d for d in runs.iterdir() if (d / "profile.json").is_file()]
        def order(d: Path) -> tuple[str, int]:  # "<stamp>-2" is the second run in the same second
            stamp, _, n = d.name.partition("-")
            return stamp, int(n) if n.isdigit() else 1
        return max(found, key=order) if found else None

    def delete(self) -> bool:
        if self.dir.exists():
            shutil.rmtree(self.dir)
            return True
        return False
