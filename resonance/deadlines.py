"""Flags a suggestion that points at something whose deadline has passed (YAS-22 follow-up).

The audit of a sample report found a suggested message offering an entry for a call that had closed two months
before. This reads the deadlines out of the cited posts. It flags a suggestion and never removes it, because a
date in a post can be read wrongly. No model calls.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta

from .models import Source

_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_CUE = (r"(?:until|till|by|before|through|due(?: on| by)?|deadline(?: is|:)?|ends?(?: on)?|clos(?:es?|ing)(?: on)?|"
        r"last (?:day|chance)(?: is|:)?)")
_EVENT = re.compile(r"\b(join (?:us|me)|register|rsvp|sign up|tickets?|submit|apply|enter)\b", re.I)
_WEEKDAY = r"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day)"
_DATE = (rf"(?:(?P<month>{'|'.join(_MONTHS)})[a-z]*\.? (?P<day>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,? (?P<year>20\d\d))?"
         r"|(?P<iso>20\d\d-\d\d-\d\d)|(?P<m>\d{1,2})/(?P<d>\d{1,2})(?:/(?P<y>(?:20)?\d\d))?(?![\d/]))")
_DATED = re.compile(rf"\b(?P<cue>{_CUE}|on)[\s(]+(?:the end of )?(?:{_WEEKDAY},? )?{_DATE}", re.I)
_DAY_ONLY = re.compile(rf"\b{_CUE} (?P<name>{_WEEKDAY}|today|tonight|tomorrow)\b(?!,? (?:{'|'.join(_MONTHS)}))", re.I)
_SPAN = re.compile(r"\b(?:next|only|last|final) (?P<n>\d{1,3}) (?P<unit>hour|day|week)s?\b", re.I)


def _dated(m: re.Match, posted: date) -> date | None:
    try:
        if m["iso"]:
            return date.fromisoformat(m["iso"])
        month = _MONTHS.index(m["month"].lower()[:3]) + 1 if m["month"] else int(m["m"])
        day, year = int(m["day"] or m["d"]), m["year"] or m["y"]
        if year:
            return date(int(year) if len(year) == 4 else 2000 + int(year), month, day)
        found = date(posted.year, month, day)  # no year given: the first such day from the post on
        return found if found >= posted else date(posted.year + 1, month, day)
    except ValueError:  # 13/45 and the like
        return None


def deadline(s: Source) -> date | None:
    """The last deadline the post gives, or None."""
    if not s.published_at:
        return None
    posted, text, found = date.fromisoformat(s.published_at[:10]), " ".join(s.text.split()), []
    for m in _DATED.finditer(text):
        if m["cue"].lower() != "on" or _EVENT.search(text):  # "on March 3" is a deadline only for something to join
            found.append(_dated(m, posted))
    for m in _DAY_ONLY.finditer(text):
        name = m["name"].lower()
        ahead = (_DAYS.index(name) - posted.weekday()) % 7 if name in _DAYS else int(name == "tomorrow")
        found.append(posted + timedelta(days=ahead))
    for m in _SPAN.finditer(text):
        if "next" in m[0].lower() or "left" in text[m.end():m.end() + 6].lower():
            n, unit = int(m["n"]), m["unit"].lower()
            found.append(posted + (timedelta(hours=n) if unit == "hour" else timedelta(days=n * (7 if unit == "week" else 1))))
    found = [d for d in found if d]
    return max(found) if found else None


def _names(text: str) -> set[str]:
    """Names in a text: capitalized words that don't start a sentence, plus words in quotation marks."""
    quoted = re.findall(r"[\"\u201c]([^\"\u201d]{3,40})[\"\u201d]", text)
    inside = re.findall(r"(?<=[a-z,;:(] )([A-Z][\w()'&-]{3,})", " ".join(text.split()))
    return {w.strip("()'").lower() for w in inside} | {q.strip().lower() for q in quoted}


def named_anywhere(text: str, sources: dict[str, Source], today: date | None = None) -> str:
    """The same note for a suggestion that names something from a post it doesn't cite (YAS-30). Only whole words, and
    only names that few posts use, so a common name doesn't set it off."""
    today, names = today or date.today(), {sid: _names(s.text) for sid, s in sources.items()}
    used = Counter(n for found in names.values() for n in found)
    late = [(d, sid) for sid, s in sources.items() if (d := deadline(s)) and d < today
            and any(used[n] <= 3 and re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, re.I) for n in names[sid])]
    return f"The deadline in {max(late)[1]} passed on {max(late)[0].isoformat()}." if late else ""


def passed(text: str, ids: list[str], sources: dict[str, Source], today: date | None = None) -> str:
    """A note for a suggestion that names something from a cited post whose deadline is over, else ""."""
    today, low = today or date.today(), text.lower()
    late = [(d, sid) for sid in ids if sid in sources and (d := deadline(sources[sid])) and d < today
            and any(n in low for n in _names(sources[sid].text))]
    if not late:
        return ""
    d, sid = max(late)
    return f"The deadline in {sid} passed on {d.isoformat()}."
