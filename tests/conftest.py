"""Fakes for tests: Social Fetch and Claude. No real calls, no credits, no keys."""

from __future__ import annotations

import json
import re

import httpx
import pytest

from resonance import cli
from resonance.extract import ModelReply
from resonance.models import (Change, Citation, CloseItem, CloseRead, Critique, Draft, ExtractedFinding,
                              ExtractionResult, Flag, Gap, GutPass, GutRead, LeadAngle, MatchResult, Overlap, Profile,
                              ProfilePoint, WorldModel, WorldPoint)

FOUNDER_ID = "ACoAAAFOUNDER0000000000000000000000000000"[:39]


def li_activity(n: int, *, repost: bool = False, reshare: bool = False) -> dict:
    return {
        "entityId": f"li-{n}",
        "url": f"https://www.linkedin.com/feed/update/urn:li:activity:{n}",
        "text": f"LinkedIn post number {n}",
        "postedAt": {"timestamp": 1_700_000_000_000 + n * 86_400_000, "fullDate": "x", "relativeDay": "x"},
        "author": {"entityId": "ACoAAOTHER", "name": "Someone Else"} if repost else {"entityId": FOUNDER_ID, "name": "Example Founder"},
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
                             "profile": {"entityId": FOUNDER_ID}}, 3)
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
        self.fail_steps: set[str] = set()  # "profile" and/or "match" come back with an error
        self.profile_extra: list[tuple[str, ProfilePoint]] = []  # (section, point) added to the profile
        self.match_edit = None  # function(MatchResult) -> MatchResult, to inject problems
        self.critic_edit: dict = {}  # "world_model" / "gut_pass" / "critique" / "rewrite" -> function(result) -> result
        self.critic_calls: dict[str, int] = {}  # step -> calls so far; fail_steps may name "critique_2" etc.

    def call(self, *, model, system, user, max_tokens, effort, output_type):
        self.calls.append({"model": model, "system": system, "user": user, "max_tokens": max_tokens,
                           "output_type": output_type.__name__})
        if output_type is not ExtractionResult:
            return self.synthesize(model=model, user=user, output_type=output_type)
        number = int(re.search(r"This is batch (\d+) of", user).group(1))
        if number in self.fail_chunks:
            return ModelReply(None, 1000, 0, "refusal", "the model declined (category: None)")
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


SECTION_OF = {"background": "background", "value": "values", "hiring_signal": "hiring_signals", "pet_peeve": "pet_peeves",
              "recurring_story": "recurring_stories", "writing_style": "writing_style"}


def _between(text: str, tag: str) -> str:
    return text.split(f"<{tag}>\n", 1)[1].split(f"\n</{tag}>", 1)[0]


CRITIC_STEPS = {WorldModel: "world_model", GutPass: "gut_pass", Critique: "critique", Draft: "rewrite"}
CHANGE_RE = re.compile(r'Current: "(.*?)"\n.*?Suggested rewrite: "(.*?)"', re.S)


def _fake_rewrite(self, user):
    """The writer: apply each listed change by plain replacement. A cut prompt (YAS-15) keeps the first
    max_words words, unless critic_edit["cut"] says otherwise."""
    m = re.search(r'<message strategy="([^"]+)">\n(.*?)\n</message>', user, re.S)
    strategy, message = m.group(1), m.group(2)
    subject, body = message.split("\n\n", 1)
    if "<cut>" in user:
        self.critic_calls["cut"] = self.critic_calls.get("cut", 0) + 1
        limit = int(re.search(r"at most (\d+) words", _between(user, "cut")).group(1))
        result = Draft(strategy=strategy, subject=subject.removeprefix("Subject: "),
                       body=" ".join(body.split()[:limit - 5]))
        return self.critic_edit["cut"](result) if "cut" in self.critic_edit else result
    for current, rewrite in CHANGE_RE.findall(_between(user, "changes_to_apply")):
        body = body.replace(current, rewrite)
    result = Draft(strategy=strategy, subject=subject.removeprefix("Subject: "), body=body)
    return self.critic_edit["rewrite"](result) if "rewrite" in self.critic_edit else result


def _critic_reply(self, *, model, user, output_type):
    """Canned critic replies built from the profile in the prompt, so every citation is a real profile ID."""
    step = CRITIC_STEPS[output_type]
    self.critic_calls[step] = self.critic_calls.get(step, 0) + 1
    if step in self.fail_steps or f"{step}_{self.critic_calls[step]}" in self.fail_steps:
        return ModelReply(None, 500, 0, "refusal", "the model declined (category: general_harms)")
    if output_type is Draft:
        return ModelReply(_fake_rewrite(self, user), input_tokens=len(user) // 4, output_tokens=800,
                          stop_reason="end_turn", served_by=model)
    profile = Profile.model_validate_json(_between(user, "profile"))
    ids = [p.source_ids[0] for name in Profile.model_fields for p in getattr(profile, name)]
    if output_type is WorldModel:
        result = WorldModel(
            their_rules=[WorldPoint(text="Get to the point in the first sentence.", source_ids=ids[:1])],
            max_words=None,
            daily_reality=[WorldPoint(text="Runs a busy company.", source_ids=ids[:1])],
            psychology=[WorldPoint(text="Decides on proof.", source_ids=ids[1:2])],
            inbox_behavior=[WorldPoint(text="Skims stranger emails fast.", source_ids=[], inferred=True)])
    elif output_type is GutPass:
        names = re.findall(r'<message strategy="([^"]+)">', user)
        result = GutPass(reads=[GutRead(strategy=n, subject_reaction=f"Subject of {n} is fine.",
                                        opening_reaction="The opening is plain.", vibe="human",
                                        survives="yes" if i == 1 else "maybe", source_ids=ids[i:i + 1])
                                for i, n in enumerate(names)],
                         pick=names[1], pick_reason="It shows proof.")
    else:
        body = _between(user, "message").split("\n\n", 1)[1]
        current = " ".join(body.split()[:3])
        item = lambda t: CloseItem(text=t, source_ids=ids[:1])
        result = Critique(
            subject_reaction="I'd open it.", opening_reaction="Plain start.", vibe="human", red_flags=[],
            survived_gut=True,
            close_read=CloseRead(motivation_fit=item("Fits."), bridge=item("Thin."), credibility=item("Some proof."),
                                 ask_worth_it=item("Cheap ask.")),
            verdict="Maybe", verdict_reason="Close, but the bridge is thin.", likely_action="forward",
            flags=[Flag(kind="weak bridge", location="paragraph 1", severity="High", issue="No bridge.",
                        source_ids=ids[:1]),
                   Flag(kind="length", location="paragraph 2", severity="Low", issue="A bit long.", source_ids=ids[1:2])],
            changes=[Change(current=current, why="Too generic for me.",
                            rewrite=f"Version {self.critic_calls['critique']} says something much sharper here.",
                            source_ids=ids[:1])])
    if step in self.critic_edit:
        result = self.critic_edit[step](result)
    return ModelReply(result, input_tokens=len(user) // 4, output_tokens=2000, stop_reason="end_turn",
                      served_by=model)


def _synthesize(self, *, model, user, output_type):
    if output_type in CRITIC_STEPS:
        return _critic_reply(self, model=model, user=user, output_type=output_type)
    step = "profile" if output_type is Profile else "match"
    if step in self.fail_steps:
        return ModelReply(None, 500, 0, "refusal", "the model declined (category: general_harms)")
    if output_type is Profile:
        sections = {name: [] for name in Profile.model_fields}
        for line in _between(user, "findings").splitlines():
            f = json.loads(line)
            sections[SECTION_OF[f["category"]]].append(
                ProfilePoint(text=f["claim"], source_ids=[c["id"] for c in f["citations"]]))
        for name, point in self.profile_extra:
            sections[name].append(point)
        result = Profile(**sections)
    else:
        profile = Profile.model_validate_json(_between(user, "profile"))
        points = [p for name in Profile.model_fields for p in getattr(profile, name)]
        strategies = re.findall(r"^\d+\. ([^:]+):", _between(user, "draft_settings"), re.M)
        result = MatchResult(
            overlaps=[Overlap(their_side=p.text, your_side="Something true from the about-me file.",
                              source_ids=p.source_ids) for p in points[:3]],
            gap=Gap(gap="A gap.", how_to_handle="Name it plainly."),
            lead_angle=LeadAngle(angle="Lead with the shared belief.", source_ids=points[0].source_ids),
            drafts=[Draft(strategy=s, subject=f"Subject for {s}", body=f"A short body for {s}.") for s in strategies])
        if self.match_edit:
            result = self.match_edit(result)
    return ModelReply(result, input_tokens=len(user) // 4, output_tokens=3000, stop_reason="end_turn",
                      served_by=model)


FakeLLM.synthesize = _synthesize
