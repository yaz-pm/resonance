# Resonance: notes for Claude

Resonance is a personal Python CLI. It builds a cited profile of one person from their public LinkedIn and X posts, matches it against the owner's `about_me.md`, and drafts a first message. v1 is for the owner's own job outreach to founders.

**Read first:**
- [plans/project_spec.md](plans/project_spec.md): what to build and how it's verified.
- [plans/research_notes.md](plans/research_notes.md): Social Fetch routes, fields, credit costs, model prices, and the test call results.

The brainstorm is in `plans/brainstorm_resonance.md`.

## Where things stand (update this section when an issue moves)
Work is tracked in Linear: team **Yaseen_personal**, project **Resonance**, milestone **MVP**.

| Issue | Status |
|---|---|
| YAS-5 Research Social Fetch API and model pricing | Done |
| YAS-6 Fetch and cache a person's posts | Done (PR #5 merged) |
| YAS-7 Chunked extraction with citation checker | Done (PR #6 merged) |
| YAS-8 Generate the profile, match and drafts report | In progress. Owner decisions: strategies shared belief / proof of work / direct and brief; email of 150 words or fewer with a subject; Opus refusal fallback on. |
| YAS-9 Verify v1 against the example-founder benchmark | Blocked by YAS-8 |
| YAS-10 Persona critic (V2) | Later |

The test founder is example-founder (LinkedIn `example-founder`). Their manual profile is the benchmark, saved as `benchmarks/example-founder_manual.md` once the owner provides it.

## Commands
```bash
source .venv/bin/activate          # Python 3.11+, installed with: pip install -e ".[dev]"
pytest                             # run before every commit; uses a fake Social Fetch, so no keys or credits
resonance run --linkedin <handle> --x <handle> --goal "..."   # live: spends Social Fetch credits after a prompt
resonance forget <handle>          # deletes data/people/<handle>/
```

## Code layout
- `resonance/cli.py`: Typer commands, input parsing, cost estimate and confirmation.
- `resonance/socialfetch.py`: the Social Fetch client. It maps API fields into `RawPost` and tags reposts and reshares.
- `resonance/store.py`: per-person files under `data/people/<slug>/`. It assigns the stable `P#` / `S#` IDs and writes the credit log.
- `resonance/models.py`: Pydantic `Source`, `Person`, and the `ExtractedFinding` / `Finding` shapes.
- `resonance/chunking.py`: splits sources into token-sized chunks of whole posts, oldest first.
- `resonance/extract.py`: Sonnet extraction behind a small `LLM` interface, the cost estimate, and `findings/chunk_NN.json` files.
- `resonance/checker.py`: the citation checker. Each finding carries one quote per cited source. A citation holds up if its ID exists, was in its chunk, and its quote is in that source's own text. Citations that don't hold up are dropped (kept on file, never passed on), and a finding fails only if none hold up. The owner chose this on 2026-11-15; check before changing it. `check_profile` / `check_match` apply the same rule to what Opus writes: only IDs from checked findings stay, and a claim with none left is removed.
- `resonance/synth.py`: the Opus steps (profile, then match and drafts) and their cost estimate.
- `resonance/report.py`: renders `report.md` (Profile, Match, Drafts, Sources, Citation check).
- `resonance/prompts/`: prompt text files. Keep them domain-neutral. Draft strategies, channel and word limit live in `config.py`.
- `resonance/config.py`: defaults, including the extraction model, effort, output limit and chunk size.
- `resonance/pricing.py`: every credit cost and model price, plus a `LAST_CHECKED` date. Update this file, never hard-code prices elsewhere.
- `tests/`: `conftest.py` has the fake Social Fetch and the fake Claude (`FakeLLM`). Add new API shapes there.

## Rules
- **Secrets:**
  - Never print, log, commit or paste API keys. Keys live only in `.env`, which is gitignored.
  - Don't open `.env`. To check that a key is set, test whether the variable exists, not its value.
- **Personal data stays out of git:** that means `data/`, `about_me.md` and fetched posts. Don't paste founders' post text into PRs, issues or commits.
- **Stable IDs:** never renumber `P#` / `S#` IDs. Reports cite them.
- **Prompts:** keep them in separate text files and keep them domain-neutral. "Founder job outreach" comes from the goal, not the code.
- **Tests:** keep them offline. Any new API call gets a fake in `tests/conftest.py`.

## Check with the owner first
- Any change to the models: Sonnet 5.5 (`claude-sonnet-5-5`) reads the chunks, and Opus 5.5 (`claude-opus-5-5`) does the synthesis. Exception, approved 2026-11-15: Anthropic's recommended server-side refusal fallback (`fallbacks: "default"`) stays on, so a declined chunk may be finished by Claude Sonnet 5.
- Any live call that spends money outside the normal confirmed `resonance run` flow, including test calls.
- Changes to how fetched data is stored or cached, or deleting anyone's saved data.
- Changes to how chunk-and-merge works or how citations link back to posts.
- Adding a new paid service or dependency with a cost.

## Workflow
- **Branches:** one per Linear issue, using Linear's branch name (for example `yasoelmehrek/yas-7-chunked-extraction-with-citation-checker`).
- **Linear:** set the issue to **In Progress** when you start. When the PR opens, comment with what was verified and what wasn't. Set it to **Done** only when every acceptance criterion is met, including live checks.
- **Commits:** start the subject with the issue key, for example `YAS-7: Add citation checker`. Add a short body that says why.
- **PRs:** one per issue, titled `YAS-N: <issue title>`. The description says what changed, what was verified (tests, end-to-end run) and what still needs the owner. The owner merges unless they say otherwise.
- **Verification:** go by each issue's "Acceptance Criteria and Verification" section, and exercise the real `resonance` command, not only unit tests. Say plainly what couldn't be verified and why.
