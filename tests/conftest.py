"""Fakes for tests: Social Fetch and Claude. No real calls, no credits, no keys."""

from __future__ import annotations

import json
import re

import httpx
import pytest

from resonance import cli
from resonance.extract import ModelReply
from resonance.models import Citation, ExtractedFinding, ExtractionResult

FOUNDER_ID = "ACoAAAFOUNDER0000000000000000000000000000"[:39]


def li_activity(n: int, *, repost: bool = False, reshare: bool = False) -> dict:
    return {
        "entityId": f"li-{n}",
        "url": f"https://www.linkedin.com/feed/update/urn:li:activity:{n}",
        "text": f"LinkedIn post number {n}",
        "postedAt": {"timestamp": 1_700_000_000_000 + n * 86_400_000, "fullDate": "x", "relativeDay": "x"},
        "author": {"entityId": "ACoAAOTHER" if repost else FOUNDER_ID, "name": "X"},
        "engagements": {"totalReactions": n, "commentsCount": 1, "repostsCount": 0, "reactions": []},
        "repostedBy": {"name": "Founder"} if repost else None,
        "resharedPostContent": {"text": "original"} if reshare else None,
    }


def tweet(n: int, *, retweet: bool = False) -> dict:
    return {
        "id": f"tw-{n}", "url": f"https://x.com/founder/status/{n}", "text": f"Tweet {n}",
        "createdAt": f"2026-10-{(n % 28) + 1:02d}T12:00:00+00:00",
        "isRetweet": retweet, "isQuote": False, "metrics": {"favorites": n, "retweets": 0, "replies": 0},
    }


class FakeSocialFetch:
    """Serves LinkedIn activities in pages of 100 and tweets in pages of `limit`."""

    def __init__(self):
        self.linkedin = [li_activity(i) for i in range(1, 151)]
        self.tweets = [tweet(i) for i in range(1, 51)]
        self.requests: list[httpx.Request] = []
        self.fail: dict[str, int] = {}  # route prefix -> HTTP status to return
        self.li_page_size = 100
        self.li_fail_on_page: int | None = None  # 1-based LinkedIn posts page that returns 404
        self.li_repeat_first_page = False  # every cursor returns page 1 again
        self._li_pages = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        for prefix, status in self.fail.items():
            if path.startswith(prefix):
                return httpx.Response(status, json={"error": "fail"})
        if path == "/v2/linkedin/profiles":
            return self._ok({"lookupStatus": "found",
                             "profile": {"entityId": FOUNDER_ID, "displayName": "Example Founder"}}, 3)
        if path.startswith("/v2/linkedin/people/") and path.endswith("/posts"):
            self._li_pages += 1
            if self._li_pages == self.li_fail_on_page:
                return httpx.Response(404, json={"error": "fail"})
            size = self.li_page_size
            start = 0 if self.li_repeat_first_page else int(request.url.params.get("cursor") or 0)
            items = self.linkedin[start:start + size]
            more = self.li_repeat_first_page or start + size < len(self.linkedin)
            return self._ok({"lookupStatus": "found", "activities": items,
                             "page": {"kind": "cursor", "nextCursor": str(start + size) if more else None,
                                      "hasMore": more}}, 3)
        if path.startswith("/v1/twitter/profiles/") and path.endswith("/tweets"):
            start = int(request.url.params.get("cursor") or 0)
            limit = int(request.url.params.get("limit") or 40)
            items = self.tweets[start:start + limit]
            more = start + limit < len(self.tweets)
            return self._ok({"lookupStatus": "found", "tweets": items,
                             "page": {"nextCursor": str(start + limit) if more else None, "hasMore": more}}, 1)
        return httpx.Response(404, json={"error": "unknown route"})

    @staticmethod
    def _ok(data: dict, credits: int) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(
            {"data": data, "meta": {"requestId": "req_test", "creditsCharged": credits}}))


SOURCE_RE = re.compile(r'<source id="([^"]+)"[^>]*>\n(.*?)\n</source>', re.S)


class FakeLLM:
    """Stands in for Claude. For every source in the chunk it returns one finding that
    quotes the source exactly. Tests can add bad findings or make chunks fail."""

    def __init__(self):
        self.calls: list[dict] = []
        self.extra: list[ExtractedFinding] = []  # added to every chunk's reply
        self.fail_chunks: set[int] = set()  # chunk numbers that come back with an error
        self.fallback_chunks: set[int] = set()  # chunks the main model declines and the fallback finishes

    def extract(self, *, model, system, user, max_tokens, effort):
        self.calls.append({"model": model, "system": system, "user": user, "max_tokens": max_tokens})
        number = int(re.search(r"This is batch (\d+) of", user).group(1))
        if number in self.fail_chunks:
            return ModelReply(None, 1000, 0, "refusal", "the model declined this chunk (category: None)")
        findings = [ExtractedFinding(category="value", claim=f"Claim about {sid}",
                                     citations=[Citation(source_id=sid, quote=text.strip()[:60])])
                    for sid, text in SOURCE_RE.findall(user)]
        reply = ModelReply(ExtractionResult(findings=findings + self.extra),
                           input_tokens=len(user) // 4, output_tokens=200 * len(findings), stop_reason="end_turn",
                           served_by=model)
        if number in self.fallback_chunks:
            reply.served_by, reply.fell_back = "claude-sonnet-5", True
            reply.usage_by_model = {model: [reply.input_tokens, 50],
                                    "claude-sonnet-5": [reply.input_tokens, reply.output_tokens]}
        return reply


@pytest.fixture
def fake_api(monkeypatch, tmp_path):
    fake = FakeSocialFetch()
    fake.llm = FakeLLM()
    monkeypatch.setattr(cli, "make_http", lambda: httpx.Client(
        base_url="https://api.socialfetch.dev", transport=httpx.MockTransport(fake.handler)))
    monkeypatch.setattr(cli, "make_llm", lambda: fake.llm)
    monkeypatch.setenv("SOCIALFETCH_API_KEY", "sfk_test_not_real")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-real")
    monkeypatch.setenv("RESONANCE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)  # so no real .env is picked up
    return fake
