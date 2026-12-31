"""Thin Social Fetch client: the three calls Resonance needs, with credit tracking.

Field names come from the test call recorded in plans/research_notes.md (section 2a).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

import httpx

from . import pricing

BASE_URL = "https://api.socialfetch.dev"
# A key with anything else in it, such as a line break from a bad paste, is never sent: the HTTP library's error
# would show an escaped copy of it, which a search for the key itself can't find and hide (YAS-31).
KEY = re.compile(r"[A-Za-z0-9._~+/=:-]+")


class SocialFetchError(Exception):
    """A call failed. Failed calls are not charged by Social Fetch."""


class OutOfCredits(SocialFetchError):
    """HTTP 402: the account has no credits left."""


class NotFound(SocialFetchError):
    """The profile was not found or is not public."""


class BudgetReached(SocialFetchError):
    """The next call would spend more credits than the owner approved."""


class PriceRose(BudgetReached):
    """A call cost more than its listed price, so no more calls are made."""


class FetchFailed(SocialFetchError):
    """A paged fetch stopped part way. `partial` holds the posts already paid for,
    and `cause` is the error that stopped it."""

    def __init__(self, cause: SocialFetchError, partial: list["RawPost"]):
        super().__init__(str(cause))
        self.cause, self.partial = cause, partial


@dataclass
class CallRecord:
    route: str
    request_id: str | None
    credits: int
    items: int | None = None  # posts on this page, for paged routes


@dataclass
class RawPost:
    platform_id: str
    kind: str
    url: str | None
    published_at: str | None
    text: str
    metrics: dict = field(default_factory=dict)
    author_name: str | None = None  # the post author's display name, when the API gives one
    author_headline: str | None = None  # as it is on the day of the fetch


class SocialFetchClient:
    def __init__(self, api_key: str, http: httpx.Client | None = None,
                 on_call: Callable[[CallRecord], None] | None = None):
        self._http = http or httpx.Client(base_url=BASE_URL, timeout=120)
        self._key = api_key
        self._headers = {"x-api-key": api_key}
        self._on_call = on_call
        self.calls: list[CallRecord] = []
        # Most credits this client may spend in total. None means no limit.
        self.budget: int | None = None
        # Make no more calls once one costs more than its listed price. The price is only known after the call,
        # so that one call may go over the budget (owner, 2026-12-30). The CLI leaves this off.
        self.stop_if_dearer = False
        self.price_rose: str | None = None  # what the dearer call cost, once there is one

    @property
    def credits_used(self) -> int:
        return sum(c.credits for c in self.calls)

    def _get(self, route: str, params: dict | None = None, cost: int = 0) -> dict:
        """One call. `cost` is the expected credits, used to refuse a call that would
        go over the budget before it is made."""
        if not KEY.fullmatch(self._key):
            raise SocialFetchError("the saved key has a space, line break or other character a key can't have, "
                                   "so it wasn't used")
        if self.stop_if_dearer and self.price_rose:
            raise PriceRose(f"{self.price_rose}, so no more calls were made.")
        if self.budget is not None and self.credits_used + cost > self.budget:
            raise BudgetReached(f"stopped at {self.credits_used} credits: the next call would go "
                                f"over the approved {self.budget}.")
        try:
            resp = self._http.get(route, params=params, headers=self._headers)
        except httpx.HTTPError as e:
            # Only the kind of error: its text can hold a copy of the key.
            raise SocialFetchError(f"network error on {route}: {type(e).__name__}") from None
        if resp.status_code == 402:
            raise OutOfCredits("Social Fetch says the account is out of credits (HTTP 402).")
        if resp.status_code == 404:
            raise NotFound(f"not found ({route})")
        if resp.status_code >= 400:
            raise SocialFetchError(f"HTTP {resp.status_code} on {route}: "
                                   f"{resp.text.replace(self._key, '[key]')[:200]}")  # before cutting, or half a key could stay
        body = resp.json()
        meta = body.get("meta") or {}
        data = body.get("data") or {}
        items = next((len(data[k]) for k in ("activities", "tweets") if isinstance(data.get(k), list)), None)
        record = CallRecord(route=route, request_id=meta.get("requestId"),
                            credits=int(meta.get("creditsCharged") or 0), items=items)
        self.calls.append(record)
        if record.credits > cost:
            self.price_rose = f"a call cost {record.credits} credits, not the listed {cost}"
        if self._on_call:
            self._on_call(record)
        if data.get("lookupStatus") == "not_found":
            raise NotFound(f"not found or not public ({route})")
        return data

    # --- LinkedIn -------------------------------------------------------------------

    def linkedin_entity_id(self, handle: str) -> tuple[str, str | None]:
        """Return (entityId, display name) for a LinkedIn handle."""
        data = self._get("/v2/linkedin/profiles", {"handle": handle}, pricing.SF_LINKEDIN_RESOLVE)
        profile = data.get("profile") or {}
        entity_id = profile.get("entityId")
        if not entity_id:
            raise SocialFetchError("LinkedIn profile response had no entityId")
        return entity_id, profile.get("displayName") or profile.get("name")

    def balance(self) -> int:
        """Credits left on the account. This call is free."""
        return int(self._get("/v1/balance").get("balance") or 0)

    def linkedin_posts(self, entity_id: str, cap: int, max_pages: int | None = None,
                       known: set[str] = frozenset()) -> list[RawPost]:
        def fetch_page(cursor: str | None, remaining: int) -> dict:
            return self._get(f"/v2/linkedin/people/{entity_id}/posts",
                             {"cursor": cursor} if cursor else None, pricing.SF_LINKEDIN_POSTS_PAGE)
        return _paged(fetch_page, "activities", lambda a: _linkedin_post(a, entity_id), cap, max_pages, known)

    # --- X --------------------------------------------------------------------------

    def x_tweets(self, handle: str, cap: int, max_pages: int | None = None,
                 known: set[str] = frozenset()) -> list[RawPost]:
        def fetch_page(cursor: str | None, remaining: int) -> dict:
            params: dict = {"limit": min(100, remaining)}
            if cursor:
                params["cursor"] = cursor
            return self._get(f"/v1/twitter/profiles/{handle}/tweets", params, pricing.SF_X_TWEETS_PAGE)
        return _paged(fetch_page, "tweets", _x_post, cap, max_pages, known)


def _paged(fetch_page: Callable[[str | None, int], dict], key: str,
           to_post: Callable[[dict], RawPost], cap: int, max_pages: int | None = None,
           known: set[str] = frozenset()) -> list[RawPost]:
    """Follow cursors until the cap, the last page, `max_pages`, or a page with nothing new.
    `known` holds posts already saved: a page made up only of those ends a refresh.
    If a call fails part way, raise FetchFailed carrying the posts already paid for."""
    posts: list[RawPost] = []
    seen: set[str] = set()
    cursor: str | None = None
    pages = 0
    while len(posts) < cap and (max_pages is None or pages < max_pages):
        try:
            data = fetch_page(cursor, cap - len(posts))
        except SocialFetchError as e:
            if posts:
                raise FetchFailed(e, posts[:cap]) from e
            raise
        pages += 1
        new = unsaved = 0
        for item in data.get(key) or []:
            post = to_post(item)
            if post.platform_id not in seen:
                seen.add(post.platform_id)
                posts.append(post)
                new += 1
                unsaved += post.platform_id not in known
        page = data.get("page") or {}
        cursor = page.get("nextCursor")
        if not new or not unsaved or not page.get("hasMore") or not cursor:
            break  # an empty or repeated page means paging isn't moving forward
    return posts[:cap]


def _ms_to_iso(ms) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


def _linkedin_post(a: dict, founder_entity_id: str) -> RawPost:
    author_id = (a.get("author") or {}).get("entityId")
    if a.get("repostedBy") or (author_id and author_id != founder_entity_id):
        kind = "repost"  # someone else's words that the founder amplified
    elif a.get("resharedPostContent"):
        kind = "reshare"  # the founder's commentary is in `text`
    else:
        kind = "post"
    eng = a.get("engagements") or {}
    author_name = (a.get("author") or {}).get("name") if kind != "repost" else None
    return RawPost(
        platform_id=str(a.get("entityId")),
        kind=kind,
        url=a.get("url"),
        published_at=_ms_to_iso((a.get("postedAt") or {}).get("timestamp")),
        text=a.get("text") or "",
        metrics={k: eng.get(k) for k in ("totalReactions", "commentsCount", "repostsCount") if k in eng},
        author_name=author_name,
        author_headline=(a.get("author") or {}).get("headline") if kind != "repost" else None,
    )


def _x_post(t: dict) -> RawPost:
    if t.get("isRetweet"):
        kind = "repost"
    elif t.get("isQuote"):
        kind = "reshare"
    else:
        kind = "post"
    m = t.get("metrics") or {}
    return RawPost(
        platform_id=str(t.get("id")),
        kind=kind,
        url=t.get("url"),
        published_at=t.get("createdAt"),
        text=t.get("text") or "",
        metrics={k: m.get(k) for k in ("favorites", "retweets", "replies", "views") if k in m},
    )
