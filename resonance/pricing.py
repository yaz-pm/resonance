"""Credit costs and model prices in one place, so they're easy to update.

Sources and the date checked are in plans/research_notes.md. Social Fetch says to trust
meta.creditsCharged on each response; these numbers are only used for estimates.
"""

LAST_CHECKED = "2026-11-14"

# Social Fetch credits per call.
SF_LINKEDIN_RESOLVE = 3  # GET /v2/linkedin/profiles (confirmed by test call)
SF_LINKEDIN_POSTS_PAGE = 3  # GET /v2/linkedin/people/{entityId}/posts (confirmed)
SF_LINKEDIN_POSTS_PER_PAGE = 100  # confirmed by test call
SF_X_TWEETS_PAGE = 2  # GET /v1/twitter/profiles/{handle}/tweets (docs say 1 or 2; budget 2)
SF_X_TWEETS_PER_PAGE = 100  # documented max `limit`

# Dollars per Social Fetch credit, used to show a rough dollar figure.
SF_DOLLARS_PER_CREDIT = 14 / 1000  # Starter pack, the most expensive rate

# Claude prices, dollars per million tokens (used by later steps).
MODELS = {
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0},
    "claude-opus-5-5": {"input": 4.0, "output": 20.0},
}
