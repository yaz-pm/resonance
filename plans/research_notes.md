# Research notes: Social Fetch and model pricing (YAS-5)

**Checked:** 2026-11-14 · **Issue:** YAS-5 · **Spec:** [project_spec.md](project_spec.md)

Everything below comes from public docs and pricing pages. No live API calls were made, and no credits were spent. Social Fetch says to trust `meta.creditsCharged` on each response over any published number, and its own pages disagree in places, so Resonance should log the real charge on every call.

---

## 1. Social Fetch basics

- **Base URL:** `https://api.socialfetch.dev`
- **Auth:** `x-api-key: sfk_...` header on every request.
- **Response envelope:** `{ data, meta }`. `data.lookupStatus` is `found` or `not_found`. `meta.requestId` and `meta.creditsCharged` come back on every call.
- **Billing:** a fixed credit cost per route, deducted when a lookup completes. **Failed requests are free.** At zero balance, metered routes return **HTTP 402**.
- **Free tier:** 100 credits on signup, no card needed.
- **Rate limits:** none per minute, according to the vendor.

Sources: [Twitter API reference](https://www.socialfetch.dev/docs/api/v1/twitter), [API credits glossary](https://www.socialfetch.dev/glossary/api-credits), [LinkedIn hub](https://www.socialfetch.dev/platforms/linkedin)

## 2. LinkedIn: a person's posts

There are two routes.

### A. `GET /v1/linkedin/profiles/posts` (by profile URL)
- **Params:** `url` (required), plus `limit`, `startDate`, `endDate`, `onlyAuthoredPosts` (optional).
- **Pagination:** none. One request returns up to **200** posts. The default `limit` is 10.
- **Cost:** **2 credits per attempt + 2 per returned post.** 200 posts = **402 credits**.
- **Response:** `data.lookupStatus`. The exact post fields aren't in the public matrix, so we need to check them with one call.

### B. `GET /v2/linkedin/people/{entityId}/posts` (by entity ID)
- First resolve the person: `GET /v2/linkedin/profiles?handle=...` (3 credits, gives `data.profile.entityId`) or `GET /v2/linkedin/people/resolve` (3 credits).
- **Pagination:** cursor-based. Use `cursor` or `start`, not both. Rows are in `data.activities`. Continue while `data.page.hasMore` is true, passing `data.page.nextCursor`.
- **Cost:** about **3 credits per page**, a flat price per page.
- **Confirmed by the test call (see §2a):** 100 posts per page for 3 credits. The ID starts with `ACoAA` and is 39 characters long.

**Getting the entity ID (decided 2026-11-14):** get it from Social Fetch (`GET /v2/linkedin/profiles?handle=...`, 3 credits). Do this once per person and cache `entityId` in `person.json`. Add an optional `--linkedin-id` flag to skip the lookup when the ID is already known. The free routes were considered and rejected:
- Copying the ID by hand from LinkedIn's page source works, but it's a manual step.
- Free web finders often hit LinkedIn's login wall.
- Social Fetch doesn't document which ID format it expects, so an ID copied by hand could be the wrong kind.

The test call will confirm the format.

**Comparison:** v2 wins by a wide margin. 200 posts = 3 (resolve) + 2 pages × 3 = **9 credits**, versus **402** on v1. v1 stays only as a fallback.

**How far back the history goes:** not documented. v2 pages back until `hasMore` is false. example-founder still had `hasMore: true` after 100 posts. Measure the real depth on the first full fetch.

## 2a. Test call results (2026-11-14, `example-founder`, 6 free credits used)

| Check | Result |
|---|---|
| `GET /v2/linkedin/profiles?handle=…` | 3 credits; `data.profile.entityId` = `ACoAA…` (39 chars) |
| `GET /v2/linkedin/people/{entityId}/posts` (first page, no params) | 3 credits; `lookupStatus: found`; **100 posts** |
| Paging | `data.page` = `{kind: "cursor", nextCursor, hasMore: true, returnedCount: 100, …}` |
| Fields on each activity | `author`, `edited`, `engagements`, `entityId`, `header`, `mediaContent`, `postedAt`, `repostedAt`, `repostedBy`, `resharedPostContent`, `text`, `textAttributes`, `url` |
| `postedAt` | `{timestamp (ms epoch), fullDate, relativeDay}`. Use `timestamp`. |
| `author` | `{entityId, headline, id, name, profilePictureUrl, type, url}` |
| `engagements` | `{commentsCount, reactions, repostsCount, totalReactions}` |
| Reposts | 11 of 100 had `repostedBy` set, and 2 had `resharedPostContent` |

**How to map this into a Source record:**
- Post ID: `entityId`.
- Link: `url`.
- Date: `postedAt.timestamp`, converted to ISO.
- Text: `text`.
- Store `engagements` as metadata.

**How to handle reposts:**
- When `repostedBy` is set, the post is someone else's content that the founder reposted. Keep it, but tag it `kind: "repost"`. The profile prompt should treat it as "they amplified this", not as their own words. Citations should label it as a repost.
- When `resharedPostContent` is set, the founder added their own commentary. Their words are in `text`, and the original post is nested. Tag it `kind: "reshare"`. Their `text` counts as their own words.
- For an authored post, also check that `author.entityId` matches the founder's ID.

Sources: [LinkedIn profile posts](https://www.socialfetch.dev/platforms/linkedin/profiles-posts), [capability matrix](https://www.socialfetch.dev/docs/capability-matrix)

## 3. X (Twitter): a person's tweets

- **Route:** `GET /v1/twitter/profiles/{handle}/tweets`
- **Params:** `limit` (default 40, max 100), `cursor`, `includeReplies` (default false), `includePinned` (default false).
- **Pagination:** cursor-based, through `data.page.nextCursor` and `data.page.hasMore`.
- **Cost:** **1–2 credits per page.** The docs disagree: the capability matrix and the API reference say 2, and the platform page says 1. Budget 2.
- **Tweet fields** (from the single-tweet schema, which shares the tweet object): `id`, `url`, `createdAt` (ISO-8601), `text` (full text, including long-form), `isReply`, `isRetweet`, `isQuote`, `quotedTweet`, `metrics`, `language`.
- **For Resonance:** keep `includeReplies=false` by default. Count retweets as signal, but cite them as the person's repost, not their own words. Quote-tweets are useful because the person's comment is in `text`.

Sources: [X hub](https://www.socialfetch.dev/platforms/twitter), [single tweet schema](https://www.socialfetch.dev/docs/api/v1/twitter/tweets/get)

## 4. Social Fetch pricing (pay-as-you-go packs; credits never expire)

| Pack | Price | Credits | $ per credit |
|---|---|---|---|
| Starter | $14 | 1,000 | $0.0140 |
| Growth | $59 | 25,000 | ~$0.0024 |
| Scale | $379 | 230,000 | ~$0.0016 |

Monthly plans also exist, from $29/month for 18,000 credits, but they don't make sense at personal volume.

Sources: [API credits glossary](https://www.socialfetch.dev/glossary/api-credits), [pricing](https://www.socialfetch.dev/pricing)

### Cost to fetch one founder (assumes up to 200 LinkedIn posts and 300 tweets)

| Part | Credits |
|---|---|
| LinkedIn via v2 (resolve + 2 pages of 100), **confirmed** | 9 |
| (LinkedIn via v1, fallback only) | (402) |
| X (profile + 3 pages of 100) | ~7 |
| **Total** | **~16** |

| Total | Starter rate | Growth rate |
|---|---|---|
| ~16 credits | ~$0.22 | ~$0.04 |

**Takeaway:** fetching is cheap. The Starter pack ($14) covers about 60 founders, and the 100 free credits cover about 5. Model calls (~$1–2 per run) are the main cost.

## 5. Claude models and pricing

| Model | API ID | Input / MTok | Output / MTok | Cache read | Batch (in/out) | Context | Max output |
|---|---|---|---|---|---|---|---|
| Sonnet 5.5 (chunks) | `claude-sonnet-5-5` | $2 | $10 | $0.10 | $1 / $5 | 1M | 128K |
| Opus 5.5 (synthesis) | `claude-opus-5-5` | $4 | $20 | $0.20 | $2 / $10 | 1M | 128K |

- Thinking tokens are billed as output.
- Five-minute cache writes cost 1.25× input.
- **Caveat:** I couldn't reach Anthropic's official pricing page from this environment. These numbers agree across several independent pricing write-ups checked 9–14 November 2026. Re-check [docs.claude.com pricing](https://docs.claude.com/en/docs/about-claude/pricing) before putting them into the cost guard, and keep the prices in one config file so they're easy to update.

Sources: [respan.ai](https://www.respan.ai/articles/claude-opus-vs-sonnet), [reflektlab.ai](https://reflektlab.ai/blog/claude-api-pricing/), [teamorouter.com](https://teamorouter.com/blogs/claude-code-pricing-guide)

### Estimated model cost per run (~200 LinkedIn posts + 300 tweets ≈ 125k tokens of source text)

| Step | Input | Output (incl. thinking) | Cost |
|---|---|---|---|
| Sonnet: 7 chunks × ~20k | ~140k | ~40k | ~$0.68 |
| Opus: merge findings → profile | ~35k | ~16k | ~$0.46 |
| Opus: match + drafts | ~15k | ~10k | ~$0.26 |
| **Total** | | | **≈ $1.40** |

So a full run costs **about $1–2 in model calls**, plus the fetch cost on the first run for a person. Later runs on the same person cost only the model calls.

## 6. Chunk size

**Recommendation: start at about 20,000 tokens per chunk.** That's roughly 50–60 LinkedIn posts or 300+ tweets.

Why:
- **Context size isn't the limit.** Both models take 1M tokens. The limit is attention. Your original problem was that one big prompt skimmed over details, and smaller chunks make the model treat each post properly.
- **20k is big enough** for patterns within a chunk, like recurring stories, to show up. It also keeps the number of calls low: about 7 for a typical founder.
- **Never split a post across chunks.** Fill each chunk with whole posts up to the token budget. Keep each post's ID and date in its header, so citations and time order survive.
- **Tune it against the example-founder benchmark.** If findings feel thin or generic, drop to 10–12k. If the merge step sees lots of near-duplicates, raise it.

---

## Decisions for you

1. ~~**One test call.**~~ Done. See §2a.
2. **Spec tweak: the pre-fetch estimate.** The spec says to show "how many posts it found" before spending. For LinkedIn, the post count isn't known until you pay to fetch. I suggest the estimate shows a **maximum** based on post caps (default 200 LinkedIn and 300 X, adjustable with flags), then reports the actual credits afterwards from `meta.creditsCharged`.
3. **Which pack.** Start with the 94 free credits you have left, then buy Starter ($14).

## Implementation notes for YAS-6

- **Fetcher:** prefer LinkedIn v2. Resolve the entity ID once through Social Fetch and cache it in `person.json`, or take it from `--linkedin-id`. Then fetch pages of 100 with `cursor` until the cap or `hasMore` is false. Tag reposts and reshares as in §2a. Fall back to v1 only if v2 returns errors.
- **Stop conditions:** stop at the post cap or when `hasMore` is false.
- **On HTTP 402** (out of credits), stop cleanly and say so.
- **Logging:** record `meta.requestId` and `meta.creditsCharged` for every call in the person's folder.
- **Prices:** keep Social Fetch and model prices in one config file (for example `resonance/pricing.py`) with a "last checked" date.
