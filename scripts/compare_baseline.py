"""Runs the baseline for plans/baseline_comparison.md: Claude with web search, asked for the same report Resonance makes.

    python scripts/compare_baseline.py <sample id> --goal "..." --out <folder>            # shows the plan and limits
    python scripts/compare_baseline.py <sample id> --goal "..." --out <folder> --confirm  # live, spends money

Two steps in one conversation: research with web search and page fetches, then the report. The writer's description is
only sent in the second step, where the tools are off, so nothing about the writer can end up in a search. The output
stays in <folder>, which should be under data/ (gitignored).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from resonance import config  # noqa: E402
from resonance.support import today  # noqa: E402

MODEL = config.SYNTH_MODEL
EFFORT = config.SYNTH_EFFORT
MAX_TOKENS = 32_000
MAX_SEARCHES, MAX_FETCHES, FETCH_TOKENS = 15, 12, 10_000
BUDGET = 2.50  # no new request starts once this much is spent
# Dollars per million tokens for Opus 5.5, checked 2026-12-28 on platform.claude.com/docs/en/about-claude/pricing
PRICE = {"input_tokens": 4.0, "cache_creation_input_tokens": 5.0, "cache_read_input_tokens": 0.20, "output_tokens": 20.0}
SEARCH_PRICE = 10 / 1000
TOOLS = [{"type": "web_search_20260318", "name": "web_search", "max_uses": MAX_SEARCHES},
         {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": MAX_FETCHES, "max_content_tokens": FETCH_TOKENS}]
HEADINGS = ("One thing", "Lead with", "Bridge", "Rules", "Reference", "Lately",
            "Background", "Values", "Look for", "Push back", "Themes", "Style")


def prompt(which: str, **values) -> str:
    return Template((ROOT / "scripts" / "baseline_prompts" / f"{which}.txt").read_text(encoding="utf-8")).substitute(values)


def cost(usage: dict) -> float:
    searches = (usage.get("server_tool_use") or {}).get("web_search_requests") or 0
    return sum((usage.get(k) or 0) * p for k, p in PRICE.items()) / 1_000_000 + searches * SEARCH_PRICE


def parse_report(text: str) -> list[dict]:
    """Every bullet as {section, text, sources: [[url, date]]}."""
    out, section = [], None
    for line in text.splitlines():
        if line.startswith("#"):
            section = next((h for h in HEADINGS if h.lower() == line.strip("# *").lower()), None)
        elif section and line.strip().startswith("- "):
            m = re.search(r"\[source:\s*(.*?)\]\s*$", line.strip())
            found = re.findall(r"(https?://[^\s,;\]]+)\s*,\s*([^;\]]+)", m[1]) if m else []
            body = line.strip()[2:] if not m else line.strip()[2:m.start()]
            out.append({"section": section, "text": body.strip(), "sources": [[u, d.strip()] for u, d in found]})
    return out


def ask(client, messages: list, record: list, tool_choice: dict) -> str:
    """One turn, continued if the API pauses it. Returns the text written after the last tool use."""
    while True:
        spent = sum(r["cost"] for r in record)
        if spent > BUDGET:
            raise SystemExit(f"Stopped at ${spent:.2f}, over the ${BUDGET:.2f} budget.")
        start = time.monotonic()
        with client.messages.stream(model=MODEL, max_tokens=MAX_TOKENS, messages=messages, tools=TOOLS, tool_choice=tool_choice,
                                    output_config={"effort": EFFORT}, cache_control={"type": "ephemeral"}) as stream:
            msg = stream.get_final_message()
        usage = msg.usage.model_dump()
        record.append({"stop": msg.stop_reason, "seconds": round(time.monotonic() - start, 1), "cost": round(cost(usage), 4), "usage": usage})
        content = [b.model_dump(exclude_none=True) for b in msg.content]
        messages.append({"role": "assistant", "content": msg.content})
        record[-1]["content"] = content
        if msg.stop_reason != "pause_turn":
            last = max((i for i, b in enumerate(content) if b["type"] != "text"), default=-1)
            return "".join(b["text"] for b in content[last + 1:])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("sample_id")
    p.add_argument("--goal", required=True)
    p.add_argument("--profiles", required=True, help="the person's public profile URLs")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--confirm", action="store_true", help="make the paid calls")
    a = p.parse_args()
    entry = next(e for e in json.loads((ROOT / "examples" / "samples.json").read_text()) if e["id"] == a.sample_id)
    first = prompt("research", name=entry["name"], about=entry["about"], goal=a.goal, today=today().isoformat(), profiles=a.profiles)
    print(f"{MODEL}, effort {EFFORT}: up to {MAX_SEARCHES} searches and {MAX_FETCHES} pages, no new request past ${BUDGET:.2f}.")
    if not a.confirm:
        print("Nothing sent. Add --confirm to run it.")
        return
    second = prompt("brief", about_me=(ROOT / "about_me.md").read_text(encoding="utf-8").strip())
    import anthropic
    config.load_env()
    client, record, messages = anthropic.Anthropic(), [], [{"role": "user", "content": first}]
    a.out.mkdir(parents=True, exist_ok=True)
    try:
        notes = ask(client, messages, record, {"type": "auto"})
        (a.out / "notes.md").write_text(notes, encoding="utf-8")
        messages.append({"role": "user", "content": second})
        report = ask(client, messages, record, {"type": "none"})
        (a.out / "report.md").write_text(report, encoding="utf-8")
        (a.out / "claims.json").write_text(json.dumps(parse_report(report), indent=1, ensure_ascii=False), encoding="utf-8")
    finally:
        (a.out / "calls.json").write_text(json.dumps(record, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        print(f"${sum(r['cost'] for r in record):.2f} in {sum(r['seconds'] for r in record):.0f}s, {len(record)} requests")


if __name__ == "__main__":
    main()
