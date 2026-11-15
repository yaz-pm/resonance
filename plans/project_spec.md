# Project Spec: Resonance

**Source:** [brainstorm_resonance.md](brainstorm_resonance.md)
**Date:** 2026-11-14
**Deadline:** None

## Overview
**Type:** Personal project

> Resonance is a local Python command-line tool that builds a deep, cited profile of one person from their public posts, finds where what they value overlaps with what you can honestly offer, and drafts a first message they're likely to reply to. v1 is for the author's own job outreach to founders.

---

## 1. Product Requirements

### Who it's for and the job to be done
- **Target user:** Me (single user), job-hunting by cold-messaging founders for roles I'm a stretch for.
- **Job to be done:** When I want to reach a specific founder, I want to understand what they value and turn that into the right message, so they write back.

### Problems it solves
- **Too much data:** hundreds of posts overwhelm a single AI prompt, so details get lost.
- **Understanding doesn't become a message:** even with a good profile, I didn't know what to say.
- **Slow:** doing it by hand took a big chunk of an evening.
- **Trust:** AI profiles can invent things, so every claim needs a traceable source.

### Key user flows
**Main flow: one founder, one run**
1. Run `resonance run --linkedin <url> --x <url> --goal "I want an interview for the Future AI Founder role"`. Optional flags: `--paste <file>` (repeatable), `--about <path>` (defaults to `about_me.md`), `--refresh`, and `--yes`.
2. Resonance checks the cache. For a new person (or with `--refresh`), it shows how many posts it found and the estimated Social Fetch cost, and waits for you to confirm.
3. It fetches and saves the posts, gives every post and pasted source a stable ID, and splits them into chunks.
4. It shows the estimated model cost for the run and waits for you to confirm.
5. Sonnet extracts cited findings from each chunk, and a checker drops or flags any finding whose quote isn't really in its source.
6. Opus merges the findings into the profile. Opus then writes the match and two or three drafts. The citation checker runs again on the final document.
7. It writes `report.md`, prints its path, the citation-check summary, and the actual cost.
8. I read the report, pick a draft, edit it into my own voice, and send it myself.

**Supporting flows**
- **Re-run on a cached person:** uses the saved posts with no fetch cost. Only model calls are charged, and those still need confirmation.
- **Paste-only person:** a run with only `--paste` files works with no links at all.
- **Forget someone:** `resonance forget <person>` deletes that person's folder.

### UI/UX
- Terminal only. Progress is shown as short status lines. There are confirmation prompts before any spend.
- The output is a single Markdown file with five parts: **Profile**, **Match**, **Drafts**, **Sources**, and **Citation check**.

### Scope and milestones

**MVP (Milestone 1):**
- CLI: `run` and `forget`.
- Social Fetch fetching for LinkedIn and X, with a per-person cache and `--refresh`.
- Manual paste-in sources.
- Reusable `about_me.md` input and a one-line goal.
- Chunked extraction with citations, then a merge step.
- Profile covering values, what they hire for, pet peeves, recurring stories, and writing style. Every point is cited.
- Match: the three strongest overlaps, the biggest gap and how to handle it honestly, and one lead angle.
- Two or three short drafts, each built on a named, different strategy.
- Citation checker.
- Cost estimate and confirmation before spending, plus the actual cost at the end.

**Deferred (not in the MVP, may come later):**
- Persona critic: the AI plays the founder and reacts to drafts (V2).
- Built-in reply tracking.
- A local web app.

**Out of scope (not part of this project):**
- Sending messages of any kind.
- Batches or lists. Each run covers one person.
- Domains other than job outreach to founders. The core stays general so they're easy to add later.
- Follow-ups, interview prep, and conversation coaching.

**V2 (Milestone 2):**
- Persona critic that reviews and scores drafts as the founder.

**Future versions:**
- Reply tracking, other domains (sales, fundraising), and a simple local web app.

---

## 2. Engineering Requirements

### Tech Stack
| Layer | Choice | Why |
|-------|--------|-----|
| Language | Python 3.11+ | Agreed in the brainstorm. Strong HTTP, JSON, and AI SDK support. |
| CLI | Typer (or argparse) | Simple subcommands and flags. |
| AI SDK | Anthropic Python SDK | Claude models, with structured (JSON) output for findings. |
| Chunk extraction model | Claude Sonnet 5.5 | Decided. Cheaper and fast for many small calls. |
| Synthesis model (profile, match, drafts) | Claude Opus 5.5 | Decided. Quality matters most here. |
| Data source | Social Fetch API | Already used, and the data is good. Endpoints and credit costs are **(research needed)**. |
| Storage | Plain files (JSON and Markdown), one folder per person | Decided. Easy to inspect, edit, or delete by hand. |
| Validation | Pydantic | Checks the model's JSON output and keeps the data shapes explicit. |
| Secrets | `.env` file (`ANTHROPIC_API_KEY`, `SOCIALFETCH_API_KEY`) plus `.env.example` | Keeps keys out of the code. `.env` is gitignored. |

### Architecture
> One command runs a linear pipeline. A **fetcher** gets posts from Social Fetch, or reads them from the cache, and loads pasted text. A **chunker** splits all sources into token-sized chunks. An **extractor** (Sonnet) turns each chunk into findings, and each finding carries source IDs and a short exact quote. A **checker** confirms each quote really appears in its cited source. A **synthesizer** (Opus) merges the checked findings into the profile, then writes the match and drafts using the profile, `about_me.md`, and the goal. The checker runs again on the final text. A **reporter** writes `report.md` with a Sources list. A **cost guard** sits in front of every paid step.

**Building blocks:**
- **CLI:** parses flags, prints progress, and asks for confirmation before spending.
- **Pipeline:** fetch → chunk → extract → check → synthesize → check → report.
- **Storage:** per-person folders on disk.
- **Prompts:** kept as separate text files, so they can be tuned without code changes and kept domain-neutral. "Founder job outreach" lives in the goal and prompt settings, not in code.

**How the blocks connect:**
```
CLI → Cost guard → Fetcher ──→ Social Fetch API (LinkedIn, X posts)
                      ↓ cache (data/people/<slug>/)
                   Chunker → Extractor ──→ Claude Sonnet 5.5
                                ↓
                             Checker
                                ↓
                   Synthesizer ──→ Claude Opus 5.5 (profile → match + drafts)
                                ↓
                       Checker → Reporter → report.md
```

### Data Model
Stored on disk under `data/people/<slug>/`:
- **Person** (`person.json`): name, slug, profile links, and fetch dates.
- **Source**: one fetched post (`sources/linkedin.json`, `sources/x.json`) or one pasted file (`sources/pasted/*.md`). It has a stable ID (`P1…Pn` for posts, `S1…Sn` for pasted text), plus platform, URL (none for pasted text), date, and text. IDs never change once assigned, so earlier reports stay valid after a refresh.
- **Finding** (`findings/chunk_NN.json`): category (value, hiring signal, pet peeve, recurring story, or writing style), claim, source IDs, an exact quote, and check status.
- **Run** (`runs/<timestamp>/`): goal, the `about_me.md` snapshot used, models, token counts and cost, `report.md`, and the check results.
- **About me** (`about_me.md`, at the project root): written once and reused across runs.

### External Services and Setup
- **Social Fetch account and API key.** You set this up. Pricing is pay-as-you-go credits, with a free tier.
- **Anthropic API account and key**, with billing enabled. You set this up.
- **`about_me.md`:** your resume, projects, and proof stories. You write this.
- **Your manual example-founder profile**, saved in the repo (for example `benchmarks/example-founder_manual.md`) so the side-by-side test can use it. You provide this.

### Research Needed
- **Social Fetch:** the exact endpoints for LinkedIn and X user posts, how pagination works, how many posts back each platform goes, how many credits a profile fetch costs, and what the response looks like. This decides the fetcher's shape and the cost estimates.
- **Model IDs and prices:** confirm the current API names and per-token prices for Sonnet 5.5 and Opus 5.5, for the cost estimates.
- **Chunk size:** pick a token budget per chunk. Start around 15–25k tokens and tune it against the example-founder benchmark.

---

## 3. Verification: Success and Proof
_These are planned checks. None has been run yet._

### Successful Outcome
From a founder's profile links, a goal, and my `about_me.md`, one command produces a report within minutes. The report has a profile where every claim traces to a real post, a match with an angle I hadn't thought of, and at least one draft I'd send after light edits.

### Verification Criteria and Methods
| Criterion | How to verify | Passing result |
|-----------|---------------|----------------|
| Covers everything the manual run found, and more | Run on example-founder and compare against `benchmarks/example-founder_manual.md`, point by point (you review) | Every point in the manual profile appears, plus at least one real new insight |
| No made-up claims | Spot-check 10 claims by opening the cited posts (you review). Also check the automated checker's report | All 10 are supported by their posts. The checker shows 0 failed citations in the final report. **One invented claim fails the test.** |
| Citation checker catches bad citations | Unit test: feed findings with an ID that doesn't exist and a quote that isn't in the post | Both are flagged and left out of the final profile |
| New angle | Read the Match section (you review) | The lead angle is one you didn't come up with yourself |
| Sendable draft | Read the drafts (you review) | At least one is sendable with only light edits. The 2–3 drafts use clearly different strategies. |
| Fast | Time a full run on example-founder after the first fetch | Under about 10 minutes from command to report, excluding the time you spend at prompts |
| Cache prevents paying twice | Run example-founder twice without `--refresh` | The second run makes 0 Social Fetch calls (shown in the log and cost summary) |
| Asks before spending | Run a new person without `--yes` and answer "no" at the prompt | Nothing is fetched or charged, and the program exits cleanly |
| Paste-only and failed fetch | Run with a broken or private link plus a `--paste` file | A clear message names the source that failed. The run continues on the remaining sources, and pasted claims cite `S#` IDs. |
| Very large profile | Run on someone with 300+ posts, or a padded test set | Every chunk is processed with no context errors, and the report includes findings from the oldest and newest posts |
| `forget` removes data | Run `resonance forget example-founder` | The person's folder is gone |
| Replies (long-term) | Track by hand in a spreadsheet across about 10 founders | More replies than your cold outreach without Resonance. Even 2–3 real replies counts as a yes. |

### End-to-End Proof
- **Environment:** Local, on your machine, with real API keys.
- **How it's driven:** Terminal. Run the real `resonance run` command, with no test shortcuts.
- **Starting state and inputs:** An empty `data/` folder, `about_me.md` filled in, `benchmarks/example-founder_manual.md` present, and example-founder's LinkedIn and X links with the goal "I want an interview for the Future AI Founder role."
- **Steps:** Run the command → confirm the fetch estimate → confirm the model estimate → wait for the report → open `report.md` → run the spot-check and side-by-side → run the command again to confirm the cache is used.
- **Expected final result:** `data/people/example-founder/` contains sources with P-IDs, findings, and a timestamped run folder. `report.md` has all five parts, and its Citation check section reads 0 failures.
- **Evidence to capture:** the terminal log with the cost estimates and actual cost, the report file, the run's timing, the side-by-side notes, the 10-claim spot-check results, and the second run's log showing 0 fetches.

### Verification Constraints
- Live runs need your Social Fetch and Anthropic keys. Without them, only unit tests with saved sample posts can run, and the end-to-end proof stays unverified.
- The side-by-side, angle, and draft criteria need your judgement. An agent can prepare them but can't pass them.
- The reply-rate criterion takes weeks of real outreach and sits outside the build.

---

## Assumptions and Open Questions
- **Assumption:** Social Fetch returns enough post history for LinkedIn and X to build a deep profile. If LinkedIn coverage is thin, pasted sources matter more.
- **Assumption:** Citing exact quotes (checked by matching the text) is enough to catch invented claims. A claim could still overstate what an accurate quote says, which is why the human spot-check stays.
- **Assumption:** Running all of Resonance's prompts in English is fine for v1.
- **Open question (you, before build):** Which draft strategies to use. A proposed default set: *shared belief* (lead with a value you both hold), *proof of work* (lead with something you built that maps to what they hire for), and *direct and brief* (a short ask that respects their time).
- **Open question (agent, research):** The Social Fetch endpoints, credit costs, and history limits listed under Research Needed.
- **Open question (you):** How long drafts should be: a word limit, and LinkedIn DM versus email length.
- **Open question (agent, at build):** The chunk size and merge prompt, tuned against the example-founder benchmark.

## What Agents Should Ask You
- **Check with me first:**
  - Any change to the model choice (Sonnet for chunks, Opus for synthesis).
  - Any live call that spends money, outside the confirmed flow.
  - Changes to how fetched data is stored or cached, or deleting cached data.
  - Changes to how chunk-and-merge works or how citations link back to posts.
  - Adding any new paid service.
