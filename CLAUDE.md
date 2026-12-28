# Resonance: notes for Claude

Resonance is a personal Python CLI. It builds a cited profile of one person from their public LinkedIn and X posts, matches it against the owner's `about_me.md`, and drafts a first message. v1 is for the owner's own job outreach to founders.

**Read first:**
- [plans/project_spec.md](plans/project_spec.md): what to build and how it's verified.
- [plans/research_notes.md](plans/research_notes.md): Social Fetch routes, fields, credit costs, model prices, and the test call results.
- [plans/feature_spec_v2.md](plans/feature_spec_v2.md): V2, the redraft command and the persona critic.

The brainstorm is in `plans/brainstorm_resonance.md`.

## Where things stand (update this section when an issue moves)
Work is tracked in Linear: team **Yaseen_personal**, project **Resonance**. The **MVP** milestone is done (YAS-5 to YAS-9, PRs #1–#8). The **V2** work (YAS-10 to YAS-16) is merged. Now: making the repo ready to share publicly.

| Issue | Status |
|---|---|
| YAS-11 Test an Extruct-style critic on an example-founder draft | Done. Go: the owner preferred the critic's rewrite. Notes are on the issue. |
| YAS-12 Redraft from a saved profile | Done (PR #10). |
| YAS-10 Persona critic (V2) | Done (PR #12). |
| YAS-13 Critic rewrite loop | Merged (PR #13). Ran live on 2026-11-15 (run 20261115T231814Z): 2 rewrites, best was the original. |
| YAS-15 Follow the person's own rules strictly | Cut fix merged (PR #17). Ran live: over-limit rewrites cut to 95–99 words. |
| YAS-16 Draft quality: benchmark and fix the regressions | Merged (PR #15); follow-up in PR #19: the owner picks the version, confessions are flagged, first-line rules read by paragraph. The benchmark (99 words) still beat every pipeline version in the blind test of 2026-11-16. |
| YAS-14 Critique your own draft | Done (PR #16). Saves to a new run folder (owner, 2026-11-15). |
| YAS-17 Phase 0: Update `about_me.md` | Done. Local file only, so no PR. |
| YAS-18 Phase 1: Make the repo safe to click | Done. PRs #1–#20 are in the private `resonance-archive` repo. This repo starts from the cleaned history. |
| YAS-19 Phase 2: Make the README clear in 30 seconds | Done (PR #1 in this repo). |
| YAS-20 Phase 3: Make it visibly work | PR open, waiting for the owner. For YAS-17 on, don't merge without the owner's yes. The repo goes public after YAS-21 and before 2027-01-04. |
| YAS-21 Cut automated drafting; turn the match into talking points | Plan approved 2026-12-28. Own PR, on top of YAS-20. |

The live test person is a real founder, called `example-founder` in every tracked file. Never write their real name, handle or company in code, docs, commits, PRs or issues. The owner's hand-made profile and message for them are the benchmarks, kept locally in `benchmarks/`, which is gitignored.

## Commands
```bash
source .venv/bin/activate          # Python 3.11+, installed with: pip install -e ".[dev]"
pytest                             # run before every commit; uses a fake Social Fetch, so no keys or credits
resonance run --linkedin <handle> --x <handle> --goal "..."   # live: spends Social Fetch credits after a prompt
resonance draft <handle> --goal "..."   # new match and drafts from the latest saved profile; no fetch, no extraction
resonance critique <handle> --draft my_edit.md   # one critic read of your own text; needs a saved world model
resonance forget <handle>          # deletes data/people/<handle>/
```

## Code layout
- `resonance/cli.py`: Typer commands, input parsing, cost estimate and confirmation. `draft` reuses the newest run with a `profile.json`: it copies that profile into a new run folder, records `profile_from` in `run.json`, and lets the match cite only the posts that profile cites. It never reads `findings/`. The owner chose this on 2026-11-15.
- `resonance/socialfetch.py`: the Social Fetch client. It maps API fields into `RawPost` and tags reposts and reshares.
- `resonance/store.py`: per-person files under `data/people/<slug>/`. It assigns the stable `P#` / `S#` IDs and writes the credit log. Each `run` also saves `quotes.json` (the first checked quote per source), which `draft` copies so Sources shows real quotes.
- `resonance/models.py`: Pydantic `Source`, `Person`, and the `ExtractedFinding` / `Finding` shapes.
- `resonance/chunking.py`: splits sources into token-sized chunks of whole posts, oldest first.
- `resonance/extract.py`: Sonnet extraction behind a small `LLM` interface, the cost estimate, and `findings/chunk_NN.json` files.
- `resonance/checker.py`: the citation checker. Each finding carries one quote per cited source. A citation holds up if its ID exists, was in its chunk, and its quote is in that source's own text. Citations that don't hold up are dropped (kept on file, never passed on), and a finding fails only if none hold up. The owner chose this on 2026-11-15; check before changing it. `check_profile` / `check_match` apply the same rule to what Opus writes: only IDs from checked findings stay, and a claim with none left is removed.
- `resonance/synth.py`: the Opus steps (profile, then match and drafts) and their cost estimate.
- `resonance/critic.py`: the persona critic (YAS-10, design in `plans/design_persona_critic.md`). Opus builds a world model once per profile (saved in `world_models/<profile run>.json` and copied into each run), does a gut pass on all three drafts, then a full read of the one it picks. It may cite only the IDs the profile cites. A change is kept only if the text it replaces is really in the draft. Then the rewrite loop (YAS-13): the writer (Opus, `rewrite_*.txt`) applies the top 3 changes. A change that needs a fact `about_me.md` doesn't give is never applied; the report asks the owner for it instead (2026-12-28, after a rewrite invented a store visit). The critic reads the result again. A rewrite over the word limit is cut by one more writer call (`cut_*.txt`) before the critic reads it, and discarded if it's still over (YAS-15). The loop stops on Yes with no High or Medium flags, on a rewrite that changes under 10% of words, or after 2 rewrites. Every version stays in the report, and the owner picks which to send: the critic doesn't choose a best version (the owner's call of 2026-11-16, after its picks lost two blind tests). Versions that break the person's rules are marked. These are the owner's settings of 2026-11-15, in `config.py`. `run` and `draft` run the critic unless `--no-critic` is given. `critique` (YAS-14) gives one full read of the owner's own text against the saved world model, with no gut pass over other drafts and no rewrites. It writes a new run folder holding `draft.md`, `critique.json`, `critique.md` and `run.json`, and no `profile.json`, so `draft` still finds the right profile.
- `resonance/report.py`: renders `report.md` (Profile, Match, Drafts, Sources, Citation check).
- `resonance/ui.py`: `rich` tables, spinner and progress bar, used only when stdout is a real terminal. Piped output and tests keep the plain lines, so change both when a message changes.
- `docs/`: the public report viewer (GitHub Pages) and its data in `docs/samples/`. `scripts/export_sample.py` writes that data and `examples/<id>/report.md`, only for people in `examples/samples.json`. A real person's sample never includes the critique or rewrites (owner, 2026-12-28). Hand corrections go in `corrections` in `samples.json`, never in the output files, and the page lists them. The Lenny sample's filtered posts and run are in `data/lenny_sample/data`: set `RESONANCE_DATA_DIR` to it to export. `scripts/record_demo.py` records a real, paid run and trims it for the GIF.
- `resonance/prompts/`: prompt text files. Keep them domain-neutral. Draft strategies, channel and word limit live in `config.py`.
- `resonance/config.py`: defaults, including the extraction model, effort, output limit and chunk size.
- `resonance/pricing.py`: every credit cost and model price, plus a `LAST_CHECKED` date. Update this file, never hard-code prices elsewhere.
- `tests/`: `conftest.py` has the fake Social Fetch and the fake Claude (`FakeLLM`). Add new API shapes there.

## Rules
- **Secrets:**
  - Never print, log, commit or paste API keys. Keys live only in `.env`, which is gitignored.
  - Don't open `.env`. To check that a key is set, test whether the variable exists, not its value.
- **Personal data stays out of git:** that means `data/`, `about_me.md`, `benchmarks/` and fetched posts. Don't paste founders' post text into PRs, issues or commits. The only exception is `docs/samples/` and `examples/`, for people the owner has approved in `examples/samples.json` after reading the full report. Never add anyone the owner is contacting.
- **Stable IDs:** never renumber `P#` / `S#` IDs. Reports cite them.
- **Prompts:** keep them in separate text files and keep them domain-neutral. "Founder job outreach" comes from the goal, not the code.
- **Draft quality is judged against the owner's benchmark** (YAS-16). Before merging a change to how drafts are written, compare its best live version blind with the owner's benchmark draft in `benchmarks/`. Citations, word counts and the critic's verdict aren't evidence of quality. Every draft makes the full case (proof, bridge, ask), and drafts don't confess weaknesses.
- **The person's rules are hard constraints** (the owner's rule of 2026-11-15, YAS-15). What a person says about how they want to be written to (length, directness, what they can't stand) must reach the writer before it drafts, and breaking one is a High flag. Drafts are capped at 100 words; a person's rule can only lower the cap.
- **Tests:** keep them offline. Any new API call gets a fake in `tests/conftest.py`.

- **Runs are capped:** `CappedLLM` in `extract.py` stops a run before any call that could take it past `MAX_RUN_COST` ($3, the owner's limit of 2026-12-28; `--max-cost` changes it for one run). Every model call goes through it.
- **Pronouns:** reports say "they" unless the person's posts state their pronouns.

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
- **PRs:** one per issue, titled `YAS-N: <issue title>`. The description says what changed, what was verified (tests, end-to-end run) and what still needs the owner. The PR's "What still needs the owner" section lists only open decisions; if there are none, it says "Nothing".
- **Merging (the owner chose this on 2026-11-15):** Claude merges its own PRs when `pytest` passes and the "What still needs the owner" section says "Nothing". Use `gh pr merge <n> --squash --delete-branch` with a squash message in the usual format (subject `YAS-N: <title> (#n)`, why, what changed, what was verified, the Co-Authored-By line). Then sync `main` locally. A PR with an open owner decision stays open for the owner. Things unverified only because of cost or access don't hold a PR; say so in it and on the Linear issue.
- **Verification:** go by each issue's "Acceptance Criteria and Verification" section, and exercise the real `resonance` command, not only unit tests. Say plainly what couldn't be verified and why.
