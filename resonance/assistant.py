"""What the Claude desktop extension can do (YAS-31): save the user's profile, fetch a person's posts after
a click, and read, search and check saved posts. Claude does the reading and reasoning in the user's own
chat, so nothing here calls a model.

Spending and deleting each need a click in a window on the user's computer. Claude can ask for the window
but can't click it, so an "always allow" setting in the app can't spend or delete anything by itself.
"""

from __future__ import annotations

import os
import re
import secrets
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

import httpx

from . import pricing
from .checker import _clean_quote, normalize
from .models import Person, Source
from .socialfetch import BASE_URL, CallRecord, FetchFailed, OutOfCredits, SocialFetchClient, SocialFetchError
from .store import PersonStore, slugify

# The most pages one fetch may read: (LinkedIn, X). With the profile lookup, a new person costs at most
# 19 credits and a refresh at most 11, at the listed prices.
NEW_PAGES = (3, 5)
REFRESH_PAGES = (2, 5)
ESTIMATE_SECONDS = 600
WINDOW_SECONDS = 120
OLD_DAYS = 365
MAX_IDS = 20
MAX_RESULTS = 25
SNIPPET = 500
MAX_CHARS = 80_000  # the Claude app cuts a reply at 100,000 characters
MAX_PROFILE_CHARS = 30_000
PART_CHARS = 40_000  # one part of catch_up. Claude Code puts replies over about 50,000 characters in a file instead of showing them
RECENT_DAYS = 90

WHOSE = {
    "post": "their own post (it can still quote or sum up someone else)",
    "reshare": "their comment on someone else's post",
    "repost": "SOMEONE ELSE'S WORDS, reposted by them. Not their own view",
    "pasted": "text the user pasted in",
}
# The Claude desktop app is reported not to pass a server's instructions to Claude, and in the first try there
# (2026-12-29) Claude ignored them. So the rules also travel in tool replies and descriptions.
RULES = (Path(__file__).parent / "prompts" / "assistant_rules.txt").read_text(encoding="utf-8")
# What to show once every post is read, based on the report's layout (YAS-35). It comes with the last part only.
OUTLINE = (Path(__file__).parent / "prompts" / "assistant_brief.txt").read_text(encoding="utf-8")
SHORT_RULES = ("How to answer with Resonance: use only the saved posts, not the web or what you already know about the person. "
               "Cite post IDs and dates. Write \"they\" unless one of their posts states their pronouns, and never answer as them. "
               "Name whose view it is if it isn't theirs. Don't write or offer a message unless the user asks, and "
               "only once they've agreed to a plan for it. Say when the posts don't cover something.")
REREAD = ("Before you use these: does each claim say no more than its post, say when if the post is old, and name "
          "whose view it is if it isn't theirs? " + SHORT_RULES)

LINKEDIN = re.compile(r"^(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/([^/?#\s]+)/?(?:[?#].*)?$", re.I)
X_HANDLE = re.compile(r"^(?:(?:https?://)?(?:www\.|mobile\.)?(?:x|twitter)\.com/|@)?([A-Za-z0-9_]{1,15})/?(?:\?.*)?$", re.I)


class Problem(Exception):
    """Something the user can fix. The message is shown to them as it is."""


# The reply is kept in a variable: AppleScript's own `result` is lost after the first `if` that reads it.
WINDOW_SCRIPT = f"""on run argv
set answer to display dialog (item 1 of argv) with title "Resonance" buttons {{"Cancel", (item 2 of argv)}} default button "Cancel" cancel button "Cancel" with icon caution giving up after {WINDOW_SECONDS}
if gave up of answer then return "no answer"
return button returned of answer
end run"""
CANCELLED = "(-128)"  # AppleScript's error number for the Cancel button


def ask_in_window(message: str, button: str) -> bool:
    """Show a window on this Mac and wait for a click. Only `button` counts as a yes. A window that breaks
    is reported as a problem, so it can't pass for a no."""
    try:
        done = subprocess.run(["/usr/bin/osascript", "-e", WINDOW_SCRIPT, message, button], capture_output=True, text=True,
                              timeout=WINDOW_SECONDS + 10)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Problem(f"The confirmation window couldn't open ({type(e).__name__}), so nothing was done.") from e
    if done.returncode != 0 and CANCELLED not in done.stderr:
        raise Problem(f"The confirmation window failed, so nothing was done. The error: {done.stderr.strip()[-200:]}")
    return done.returncode == 0 and done.stdout.strip() == button


@dataclass
class Estimate:
    slug: str
    linkedin: str
    x: str
    goal: str
    most: int
    refresh: bool
    expires: float


def _day(iso: str | None) -> str:
    """'3 Nov 2026', or 'no date'."""
    try:
        d = date.fromisoformat((iso or "")[:10])
    except ValueError:
        return "no date"
    return f"{d.day} {d:%b %Y}"


def _dollars(credits: int) -> str:
    return f"about ${credits * pricing.SF_DOLLARS_PER_CREDIT:.2f}"


def _number(post_id: str) -> int:
    return int(re.sub(r"\D", "", post_id) or 0)


class Assistant:
    def __init__(self, root: Path, key: str | None = None, ask: Callable[[str, str], bool] = ask_in_window,
                 http: httpx.Client | None = None, today: Callable[[], date] = date.today,
                 clock: Callable[[], float] = time.monotonic):
        self.root, self._key, self._ask, self._http = root, key, ask, http
        self._today, self._clock = today, clock
        self._estimates: dict[str, Estimate] = {}
        self._spending = threading.Lock()

    # --- the user's own profile -----------------------------------------------------------

    @property
    def _profile_path(self) -> Path:
        return self.root / "my_profile.md"

    def get_my_profile(self) -> str:
        if not self._profile_path.is_file():
            return "No profile saved yet. Ask the user a few questions about themselves, or offer to read a document they give you."
        return self._profile_path.read_text(encoding="utf-8")

    def set_my_profile(self, text: str) -> str:
        text = text.strip()
        if not text:
            raise Problem("The profile is empty, so nothing was saved.")
        if len(text) > MAX_PROFILE_CHARS:
            raise Problem(f"That's over {MAX_PROFILE_CHARS:,} characters. Shorten it, then save it again.")
        self.root.mkdir(parents=True, exist_ok=True)
        kept = ""
        if self._profile_path.is_file():
            self._profile_path.replace(self.root / "my_profile_previous.md")
            kept = " The version before it is in my_profile_previous.md."
        self._profile_path.write_text(text + "\n", encoding="utf-8")
        return f"Saved on this computer, in {self._profile_path}.{kept}"

    # --- finding people --------------------------------------------------------------------

    def _stores(self) -> list[PersonStore]:
        return [PersonStore(self.root, p.parent.name) for p in sorted((self.root / "people").glob("*/person.json"))]

    def _find(self, who: str) -> PersonStore:
        who = who.strip()
        m = LINKEDIN.match(who)
        want = (m.group(1) if m else who).lstrip("@").lower()
        by_name = []
        for s in self._stores():
            p = s.load_person()
            if want and want in (s.slug, (p.linkedin_handle or "").lower(), (p.x_handle or "").lower(), (p.name or "").lower()):
                return s
            if want and want in (p.name or "").lower():
                by_name.append(s)
        if len(by_name) == 1:
            return by_name[0]
        if by_name:
            raise Problem(f"More than one saved person matches '{who}': {', '.join(s.slug for s in by_name)}. Ask which one.")
        raise Problem(f"No one saved matches '{who}'. Use list_people to see who is.")

    def _goal(self, store: PersonStore) -> str:
        path = store.dir / "goal.txt"
        return path.read_text(encoding="utf-8").strip() if path.is_file() else ""

    def list_people(self) -> str:
        stores = self._stores()
        if not stores:
            return "No one is saved yet. To add someone, ask for their LinkedIn URL, their X handle and the user's goal."
        out = []
        for s in stores:
            p, posts = s.load_person(), s.all_sources()
            dated = sorted(x.published_at for x in posts if x.published_at)
            line = f"- {p.name or s.slug} (id: {s.slug}): {len(posts)} posts"
            if dated:
                line += f" from {_day(dated[0])} to {_day(dated[-1])}"
            if p.fetched_at:
                line += f"; last fetched {_day(max(p.fetched_at.values()))}"
            if p.headline:
                line += f"; headline on {_day(p.headline_at)}: {p.headline}"
            if goal := self._goal(s):
                line += f"; goal: {goal}"
            out.append(line)
        return "\n".join(out)

    # --- fetching, in two steps --------------------------------------------------------------

    def _client(self) -> SocialFetchClient:
        if not self._key:
            raise Problem("No Social Fetch key is set. Add it in the Claude app: Settings, Extensions, Resonance. "
                          "Never paste the key into the chat.")
        http = self._http or httpx.Client(base_url=BASE_URL, timeout=60)
        return SocialFetchClient(self._key, http)

    def _safe(self, e: Exception) -> str:
        """An error's text, without the key if a reply ever echoed it."""
        return str(e).replace(self._key, "[key]") if self._key else str(e)

    def estimate_fetch(self, linkedin_url: str, x_handle: str, goal: str = "") -> str:
        """The most a fetch could cost. Spends nothing: the only call it makes is the free balance check."""
        li, x = LINKEDIN.match(linkedin_url.strip()), X_HANDLE.match(x_handle.strip())
        if not li:
            raise Problem("That isn't a LinkedIn profile URL. It should look like https://www.linkedin.com/in/their-name.")
        if not x:
            raise Problem("That isn't an X handle. It should look like @theirname. Ask the user for it.")
        client = self._client()
        linkedin, handle = li.group(1), x.group(1)
        store = next((s for s in self._stores() if (s.load_person().linkedin_handle or "").lower() == linkedin.lower()),
                     PersonStore(self.root, linkedin))
        person = store.load_person()
        if person.linkedin_handle and person.linkedin_handle.lower() != linkedin.lower():
            raise Problem(f"A different LinkedIn account ({person.linkedin_handle}) is already saved under that name.")
        if person.x_handle and person.x_handle.lower() != handle.lower():
            raise Problem(f"This person is saved with the X account @{person.x_handle}, not @{handle}. Ask the user which is "
                          "right. To change it, forget the person first.")
        refresh = store.has_sources("linkedin") or store.has_sources("x")
        goal = " ".join(goal.split()) or self._goal(store)
        if not goal:
            raise Problem("Ask the user what they want from this person, in one line, then estimate again.")
        li_pages, x_pages = REFRESH_PAGES if refresh else NEW_PAGES
        most = (li_pages * pricing.SF_LINKEDIN_POSTS_PAGE + x_pages * pricing.SF_X_TWEETS_PAGE
                + (0 if person.linkedin_entity_id else pricing.SF_LINKEDIN_RESOLVE))
        try:
            left = client.balance()
        except SocialFetchError as e:
            raise Problem(f"Couldn't check the Social Fetch balance ({self._safe(e)}). Nothing was spent. "
                          "Check the key in the extension's settings.") from e
        if left < most:
            raise Problem(f"This could cost up to {most} credits, and the account has {left}. Nothing was spent. The user "
                          "can add credits on the Social Fetch site.")
        code = secrets.token_hex(4)
        self._estimates = {c: e for c, e in self._estimates.items() if e.expires > self._clock()}
        self._estimates[code] = Estimate(store.slug, linkedin, handle, goal, most, refresh, self._clock() + ESTIMATE_SECONDS)
        what = (f"Refresh {person.name or linkedin}: only posts newer than the saved ones are added"
                if refresh else f"Fetch the newest posts from linkedin.com/in/{linkedin} and @{handle} on X")
        return (f"Nothing has been spent. {what}.\nMost it can cost: {most} credits ({_dollars(most)}) at the listed prices. "
                "If a call costs more than listed, the fetch stops right after it, so that one call could go over. "
                f"Credits left: {left}.\nGoal: {goal}\nTell the user the cost and wait for a clear yes. "
                f"Then call confirm_fetch with estimate_id {code} (good for 10 minutes, once).")

    def confirm_fetch(self, estimate_id: str) -> str:
        """Ask in a window, then fetch and save. No call is made that would go past the credits in the estimate at its
        listed price, and the fetch stops right after any call that costs more than listed."""
        if not self._spending.acquire(blocking=False):
            raise Problem("Another fetch is waiting or running. Let it finish first.")
        try:
            est = self._estimates.pop(estimate_id.strip(), None)
            if est is None or est.expires <= self._clock():
                raise Problem("That estimate was already used, has expired or doesn't exist. Nothing was spent. Estimate again.")
            client = self._client()
            verb = "refresh" if est.refresh else "fetch"
            if not self._ask(f"Spend up to {est.most} Social Fetch credits ({_dollars(est.most)}) to {verb} public posts from:\n\n"
                             f"LinkedIn: {est.linkedin}\nX: @{est.x}\n\nIf a call costs more than its listed price, the "
                             "fetch stops right after it, so that one call could go over.", "Spend"):
                return "Not approved in the window, so nothing was spent. Don't try again unless the user asks."
            return self._fetch(client, est)
        finally:
            self._spending.release()

    def _fetch(self, client: SocialFetchClient, est: Estimate) -> str:
        store = PersonStore(self.root, est.slug)
        person = store.load_person()
        client.budget, client.stop_if_dearer = est.most, True
        # Someone new gets a folder only once there are posts to save, because list_people and forget_person
        # can't see a folder without a person in it. Until then the log waits here.
        waiting: list[CallRecord] = []
        client._on_call = store.log_call if store.exists() else waiting.append
        person.linkedin_handle, person.x_handle = person.linkedin_handle or est.linkedin, person.x_handle or est.x
        li_pages, x_pages = REFRESH_PAGES if est.refresh else NEW_PAGES
        lines: list[str] = []

        def linkedin() -> list:
            if not person.linkedin_entity_id:
                person.linkedin_entity_id, name = client.linkedin_entity_id(est.linkedin)
                person.name = person.name or name
            return client.linkedin_posts(person.linkedin_entity_id, 10_000, li_pages, saved("linkedin"))

        def saved(platform: str) -> set[str]:
            return {s.platform_id for s in store.load_sources(platform)}

        for label, platform, get in (("LinkedIn", "linkedin", linkedin),
                                     ("X", "x", lambda: client.x_tweets(est.x, 10_000, x_pages, saved("x")))):
            stop = None
            try:
                raw = get()
            except FetchFailed as e:
                raw, stop = e.partial, e.cause
            except SocialFetchError as e:
                raw, stop = [], e
            if raw or (stop is None and store.exists()):
                new, total = store.save_fetched(person, platform, raw)
                lines.append(f"{label}: {new} new posts, {total} saved.")
            elif stop is None:
                lines.append(f"{label}: no posts found.")
            if stop is not None:
                lines.append(f"{label} stopped early: {self._safe(stop)}")
            if store.has_sources("linkedin") or store.has_sources("x"):
                store.save_person(person)
                for record in waiting:
                    store.log_call(record)
                waiting.clear()
                client._on_call = store.log_call
                (store.dir / "goal.txt").write_text(est.goal + "\n", encoding="utf-8")
            if isinstance(stop, OutOfCredits):
                break
        lines.append(f"Spent {client.credits_used} credits ({_dollars(client.credits_used)}).")
        if not store.exists():
            lines.append("No posts were saved.")
            return "\n".join(lines)
        lines.append(f"Saved as: {store.slug}. Name: {person.name or 'not given'}. Headline: {person.headline or 'not given'}.")
        for platform, label in (("linkedin", "LinkedIn"), ("x", "X")):
            own = [s for s in store.load_sources(platform) if s.kind != "repost" and s.text.strip()]
            if own:
                newest = max(own, key=lambda s: s.published_at or "")
                lines.append(f"Newest on {label}: {newest.id}, {_day(newest.published_at)}: {_cut(newest.text, 160)}")
        lines.append("Ask the user to check that both accounts belong to the same person.")
        lines.append(f'Next, call catch_up("{store.slug}") straight away, without asking the user. Read every part, then show the '
                     "brief in the outline it gives you.")
        return "\n".join(lines)

    # --- reading posts -------------------------------------------------------------------------

    def _label(self, s: Source) -> str:
        where = {"linkedin": "LinkedIn", "x": "X", "pasted": "pasted"}[s.platform]
        age = ""
        try:
            if (self._today() - date.fromisoformat((s.published_at or "")[:10])).days > OLD_DAYS:
                age = " | OVER A YEAR OLD: say when"
        except ValueError:
            age = " | NO DATE: say so"
        return f"{s.id} | {_day(s.published_at)} | {where} | {WHOSE[s.kind]}{age}" + (f" | {s.url}" if s.url else "")

    def _block(self, s: Source) -> str:
        """One post in full, marked so its text can't pass for anything else."""
        text = s.text.strip() or "(no text: a picture, video or link)"
        text = re.sub(r"<(?=\s*/\s*post)", "(", text, flags=re.I)
        return f"{self._label(s)}\n<post>\n{text}\n</post>"

    def catch_up(self, person: str, part: int = 1) -> str:
        """Everything saved about someone, in parts: the user's profile and goal, then every post in full, newest
        first. The outline for the brief comes with the last part, so nothing is written before it's all read."""
        store = self._find(person)
        who, today = store.load_person(), self._today()
        posts = sorted(store.all_sources(), key=lambda s: (s.published_at or "", _number(s.id)), reverse=True)
        fetched = f" Last fetched {_day(max(who.fetched_at.values()))}." if who.fetched_at else ""
        headline = f"{who.headline} (saved {_day(who.headline_at)})" if who.headline else "not given"
        head = (f"Today is {_day(today.isoformat())}. The last {RECENT_DAYS} days means since "
                f"{_day((today - timedelta(days=RECENT_DAYS)).isoformat())}.{fetched}\n"
                f"Name: {who.name or store.slug}. Headline: {headline}.\n"
                f"The user's goal with them: {self._goal(store) or 'no goal saved'}\n\n"
                f"<user_profile>\n{self.get_my_profile().strip()}\n</user_profile>")
        parts, size = [[head]], len(head)
        for s in posts:
            block = self._block(s)
            if len(block) > PART_CHARS:
                block = block[:PART_CHARS] + "\n</post>\n(cut here: the text is too long to show whole)"
            if size + len(block) > PART_CHARS:
                parts.append([])
                size = 0
            parts[-1].append(block)
            size += len(block) + 2
        total = len(parts)
        if not 1 <= part <= total:
            raise Problem(f"There {'is 1 part' if total == 1 else f'are {total} parts'} for {store.slug}, so part {part} doesn't exist.")
        top = f"Part {part} of {total}. All {len(posts)} saved posts are in {'this part' if total == 1 else 'these parts'}, newest first."
        body = "\n\n".join([top, *parts[part - 1]])
        if part < total:
            return f"{body}\n\nDon't answer yet. Call catch_up with part={part + 1} now, without asking the user."
        return f"{body}\n\n---\nThat's every saved post. If you skipped a part, read it before going on.\n\n{OUTLINE}"

    def search_posts(self, person: str, words: str = "", since: str = "", until: str = "", include_reposts: bool = True,
                     limit: int = 10, skip: int = 0) -> str:
        """Saved posts that contain the words, newest first. With no words, the newest posts."""
        store = self._find(person)
        for name, value in (("since", since), ("until", until)):
            if value:
                try:
                    date.fromisoformat(value)
                except ValueError:
                    raise Problem(f"'{name}' has to be a date like 2026-11-03.") from None
        posts = [s for s in store.all_sources() if s.text.strip() and (include_reposts or s.kind != "repost")
                 and (not since or (s.published_at or "")[:10] >= since)
                 and (not until or (s.published_at and s.published_at[:10] <= until))]
        posts.sort(key=lambda s: (s.published_at or "", _number(s.id)), reverse=True)
        terms = normalize(words).lower().split()
        note = ""
        if terms:
            hits = {s.id: sum(t in normalize(s.text).lower() for t in terms) for s in posts}
            every = [s for s in posts if hits[s.id] == len(terms)]
            if not every and len(terms) > 1:
                every = sorted((s for s in posts if hits[s.id]), key=lambda s: -hits[s.id])
                note = "No post has all of those words. These have some of them, best match first.\n"
            posts = every
        skip, limit = max(0, skip), min(max(1, limit), MAX_RESULTS)
        page = posts[skip:skip + limit]
        fetched = store.load_person().fetched_at
        when = f" Last fetched {_day(max(fetched.values()))}." if fetched else ""
        if not page:
            return (f"No saved posts match.{when} Try other words the person might use. If nothing fits, say the saved posts "
                    "don't cover it.")
        more = f" Use skip={skip + len(page)} for more." if skip + len(page) < len(posts) else ""
        body = "\n\n".join(f"{self._label(s)}\n{_cut(s.text, SNIPPET)}" for s in page)
        return (f"{note}{len(posts)} posts match; showing {skip + 1} to {skip + len(page)}.{more}{when}\n\n{body}\n\n"
                "Long posts are cut here. Open the ones you'll cite with get_posts and reread them before answering. " + SHORT_RULES)

    def get_posts(self, person: str, ids: list[str]) -> str:
        """The full text of posts by ID."""
        store = self._find(person)
        wanted = list(dict.fromkeys(i.strip().upper() for i in ids if i.strip()))
        if not wanted:
            raise Problem("Give at least one post ID, like P12.")
        by_id = {s.id: s for s in store.all_sources()}
        out, size, later = [], 0, wanted[MAX_IDS:]
        for i in wanted[:MAX_IDS]:
            if i not in by_id:
                out.append(f"{i}: no such post is saved for {store.slug}. Don't cite it.")
                continue
            s = by_id[i]
            block = self._block(s)
            if size + len(block) > MAX_CHARS:
                if out:
                    later.append(i)
                    continue
                block = block[:MAX_CHARS] + "\n(cut here: the text is too long to show whole)"
            size += len(block)
            out.append(block)
        if later:
            out.append(f"Not shown, ask for these separately: {', '.join(later)}.")
        return "\n\n".join(out) + f"\n\n{REREAD}"

    def check_quote(self, person: str, post_id: str, quote: str) -> str:
        """Whether the quote is word for word in that post."""
        store = self._find(person)
        by_id = {s.id: s for s in store.all_sources()}
        post_id, q = post_id.strip().upper(), _clean_quote(quote)
        if not q:
            raise Problem("The quote is empty.")
        if post_id in by_id and q in normalize(by_id[post_id].text):
            s = by_id[post_id]
            note = " It's someone else's words, so don't credit it to them." if s.kind == "repost" else \
                " The words are in the post. Reread it to see whose view they are."
            return f"MATCH. {self._label(s)}.{note}"
        others = [s.id for s in by_id.values() if q in normalize(s.text)]
        missing = f"{post_id} isn't a saved post." if post_id not in by_id else f"Those words aren't in {post_id}."
        found = f" They are in {', '.join(others[:5])}." if others else " They aren't in any saved post."
        return f"NO MATCH. {missing}{found} Copy the exact words, or don't use it as a quote."

    # --- forgetting ------------------------------------------------------------------------------

    def forget_person(self, person: str) -> str:
        """Delete everything saved about someone, after a click."""
        store = self._find(person)
        who = store.load_person()
        if not self._ask(f"Delete everything saved about {who.name or store.slug}?\n\nThat's {len(store.all_sources())} posts, "
                         "their goal and any reports. This can't be undone.", "Delete"):
            return "Not approved in the window, so nothing was deleted. Don't try again unless the user asks."
        store.delete()
        self._estimates = {c: e for c, e in self._estimates.items() if e.slug != store.slug}
        return (f"Deleted everything saved about {who.name or store.slug} on this computer. Past Claude chats keep what was "
                "said in them, until the user deletes them.")


def with_rules(text: str) -> str:
    return f"{text}\n\n---\nResonance's rules, for every answer in this chat:\n{RULES}"


def _cut(text: str, size: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= size else text[:size].rstrip() + "..."


def default_root() -> Path:
    """Where the extension saves its data, unless the user picked a folder."""
    chosen = os.environ.get("RESONANCE_DATA_DIR", "").strip()
    if chosen and "${" not in chosen:  # the app leaves the placeholder in when a setting is empty
        return Path(chosen).expanduser()
    return Path.home() / "Library" / "Application Support" / "Resonance"
