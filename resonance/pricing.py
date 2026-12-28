"""Credit costs and model prices in one place, so they're easy to update.

Sources and the date checked are in plans/research_notes.md. Social Fetch says to trust
meta.creditsCharged on each response; these numbers are only used for estimates.
"""

LAST_CHECKED = "2026-12-28"  # Social Fetch from live calls. Claude prices were last checked 2026-11-15.

# Social Fetch credits per call.
SF_LINKEDIN_RESOLVE = 5  # GET /v2/linkedin/profiles (3 until about 2026-11-22; 5 on every call since)
SF_LINKEDIN_POSTS_PAGE = 3  # GET /v2/linkedin/people/{entityId}/posts (confirmed)
# 100 on the first page in the test call. The 2026-11-15 live run needed 8 pages without
# reaching 200, so later pages hold fewer. Unconfirmed until fetch_log.jsonl records `items`.
SF_LINKEDIN_POSTS_PER_PAGE = 100
SF_X_TWEETS_PAGE = 1  # GET /v1/twitter/profiles/{handle}/tweets (live run 2026-11-15: 1 per page)
# Live run 2026-11-15: `limit=100` was sent but pages held about 15 tweets (135 over 9 pages).
SF_X_TWEETS_PER_PAGE = 15

# Dollars per Social Fetch credit, used to show a rough dollar figure.
SF_DOLLARS_PER_CREDIT = 14 / 1000  # Starter pack, the most expensive rate

# Claude prices, dollars per million tokens (used by later steps).
MODELS = {
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0},
    "claude-sonnet-5": {"input": 2.0, "output": 10.0},  # Sonnet 5.5's refusal fallback
    "claude-opus-5-5": {"input": 4.0, "output": 20.0},
}


def model_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """Dollars for one call or a total. Thinking tokens are billed as output."""
    # A model missing from the table (say, a fallback Anthropic adds later) is priced at the
    # most expensive known rate, so the reported cost leans high rather than low.
    p = MODELS.get(model) or max(MODELS.values(), key=lambda m: m["output"])
    return (input_tokens * p["input"] + output_tokens * p["output"]) / 1_000_000
