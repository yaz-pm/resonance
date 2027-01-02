# Resonance: notes for Claude

Resonance is a personal Python CLI. It builds a cited profile of one person from their public LinkedIn and X posts, and matches it against the owner's `about_me.md` to give talking points. The owner writes the message; `critique` reads it as the person would. v1 is for the owner's own job outreach to founders.

**Read first:**
- [plans/project_spec.md](plans/project_spec.md): what to build and how it's verified.
- [plans/research_notes.md](plans/research_notes.md): Social Fetch routes, fields, credit costs, model prices, and the test call results.
- [plans/feature_spec_v2.md](plans/feature_spec_v2.md): V2, the redraft command and the persona critic. Its drafting and rewrite parts were cut in YAS-21; the specs are kept as history.

The brainstorm is in `plans/brainstorm_resonance.md`.

## Where things stand (update this section when an issue moves)
Work is tracked in Linear: team **Yaseen_personal**, project **Resonance**. The **MVP** milestone is done (YAS-5 to YAS-9, PRs #1–#8). The **V2** work (YAS-10 to YAS-16) is merged. The repo has been public since 2026-12-28, with the sample report on GitHub Pages.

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
| YAS-20 Phase 3: Make it visibly work | Done (PR #2 in this repo). For YAS-17 on, don't merge without the owner's yes. The repo goes public before 2027-01-04. |
| YAS-21 Cut automated drafting; turn the match into talking points | Done (PR #3 in this repo). A full live run passed on 2026-12-28 ($0.39, 207 citations, 0 failures). Lenny is the only public sample (owner, 2026-12-28). |
| YAS-22 Other people's views get credited to the person being profiled | Fix merged (PR #5), issue still open. Blind audits: 11 to 0 on the Lenny sample, 1 minor case in 73 claims on a second, private person. Open: when someone's own post passes on another person's idea, the model tagged all 3 such quotes on the second person as their own. |
| YAS-24 Claims go further than the posts they cite | Done (PR #6). Paired blind audits: corrections needed fell from 19 of 74 to 5 of 73 on the Lenny sample, and from 35 of 73 to 3 of 68 on the second person. On a third person the rules hadn't seen: 1 of 30. |
| YAS-25 Make the final check faster and cheaper | Done (PR #7). The check stays: without it, 13 of 60 sampled claims needed a correction, with it 3 of 60. Batches run side by side. Sonnet does the check (owner, 2026-12-28): 5 of 60 needed a correction, against 4 of 60 with Opus, for about half the cost. Audits sample about 30 claims per report. |
| YAS-26 Phase 2: Brief-first report layout | Done (PR #8). The first real run failed: Sonnet's check turned advice into descriptions and skipped claims, so it now asks again about those. The replay and the second run kept every rule, bridge point and fact. Audit: 0 of 13 brief claims and 3 of 30 sampled claims needed a correction, one over the bar of 2 set beforehand, and the owner chose to merge (2026-12-28). The top sentence on the sample page is corrected by hand to match the lead. No more fixes in this phase (owner, 2026-12-28). |
| YAS-27 Phase 3: Compare Resonance with plain Claude | Dropped by the owner (2026-12-28). PR #9 is closed, not merged. The README says nothing about it and shouldn't claim Resonance beats plain Claude. |
| YAS-28 Phase 4: README and sample refresh | Done (PR #10). The README leads with what someone is saying right now, every claim linked to its post (owner, 2026-12-28). |
| YAS-29 UX pass, part 1: a founder on a phone | Done (PR #11). The owner's emails link to github.com/yaz-pm/resonance#readme, so the README's first phone screen has to work. The top line of the sample page is the owner's wording. |
| YAS-30 UX pass, part 2: running the tool | Done (PR #12). The goal is asked for before anything is spent, and the last goal is offered, never used without asking. The critic now sees the brief's lead, top sentence and reference, and says how the message compares (owner, 2026-12-29). |
| YAS-31 Claude Desktop extension, part 1: the server | Done (PR #13). For the owner only, on a Mac, with no public download (owner, 2026-12-29). The user always gives both the LinkedIn URL and the X handle; there's no X search. The accuracy records are in `data/audits/yas-31/`, on the owner's Mac only. The real refresh and Delete click moved to YAS-32, where they stay untested. |
| YAS-32 Claude Desktop extension, part 2: packaging, README, accuracy check | Done (PR #14). Accuracy check, run in Claude Code: 0 of 30 claims needed a correction, twice. Both runs came before the final drafting rule (2026-12-30) and weren't repeated. The first try in the desktop app ignored the rules, so they now travel in the tool replies. Version 0.1.2 then did a real fetch there (15 of 19 credits) and wrote no draft, but Claude still ran a few web searches before the estimate. Version 0.1.3 (2026-12-30) saved a profile and fetched a second person there (15 of 19 credits), with no web search visible. A real refresh was dropped from this issue (owner, 2027-01-01). The refresh and a real Delete click are untested in the app, and the README says so. |
| YAS-35 Claude Desktop extension: read everything, then a brief | In progress. After a fetch, Claude reads every saved post with `catch_up`, then shows a brief before any question (owner, 2027-01-01). Briefs aren't saved. Accuracy checks of two briefs each, in Claude Code (2027-01-01): the first failed at 4 of 32 (the grader found 2, the reviewer 2 more: a top line resting on a closed request, and a misquote). After the outline was tightened, 0 of 29, or 1 counted strictly. Records are in `data/audits/yas-35/`, on the owner's Mac only. In the desktop app (2027-01-01), asking for the brief worked, but a question that didn't name Resonance was answered from the web. The tool descriptions now start with what a user would ask, and the owner reports that the question works there on 0.3.0 (2027-01-01; the chat wasn't reviewed, and the app's Tool access setting wasn't recorded). A brief appearing by itself after a fetch is untested anywhere. |
| YAS-36 Claude Desktop extension: write the message once the plan is agreed | In progress. Asked for a message, Claude shows a plan first and writes only after a yes, in 100 words or fewer (owner, 2027-01-01). In Claude Code it skips the plan when told outright "Don't show me a plan" (2 of 2), but not for a plain "just write it". The owner reports that the plan, then the message, works in the desktop app on 0.3.0 (2027-01-01; the chat wasn't reviewed). Still to do: a blind test against a message the owner wrote. |
| YAS-23 Phase 4: Run the tests on every push | Done (PR #4 in this repo). No video. The owner will add real usage numbers after they have results from outreach starting 2027-01-04. |

The live test person is a real founder, called `example-founder` in every tracked file. Never write their real name, handle or company in code, docs, commits, PRs or issues. The owner's hand-made profile and message for them are the benchmarks, kept locally in `benchmarks/`, which is gitignored.

## Commands
```bash
source .venv/bin/activate          # Python 3.11+, installed with: pip install -e ".[dev]"
pytest                             # run before every commit; uses a fake Social Fetch, so no keys or credits
resonance                          # who is saved, and where their reports are
resonance <LinkedIn URL>           # same as `run`; asks for the goal. Live: spends Social Fetch credits after a prompt
resonance match <handle>           # new talking points from the latest saved profile; no fetch, no extraction
resonance critique <handle>        # one critic read of the message on the clipboard, or --draft <file>; needs a saved world model
resonance forget <handle>          # deletes data/people/<handle>/
```

## Code layout
- `resonance/cli.py`: Typer commands, input parsing, cost estimate and confirmation. `match` (called `draft` before YAS-21) reuses the newest run with a `profile.json`: it copies that profile into a new run folder, records `profile_from` in `run.json`, and lets the talking points cite only the posts that profile cites. It never reads `findings/`. The owner chose this on 2026-11-15.
- `resonance/socialfetch.py`: the Social Fetch client. It maps API fields into `RawPost` and tags reposts and reshares.
- `resonance/store.py`: per-person files under `data/people/<slug>/`. It assigns the stable `P#` / `S#` IDs and writes the credit log. Each `run` also saves `quotes.json` (the first checked quote per source), which `match` copies so Sources shows real quotes.
- `resonance/models.py`: Pydantic `Source`, `Person`, and the `ExtractedFinding` / `Finding` shapes.
- `resonance/chunking.py`: splits sources into token-sized chunks of whole posts, oldest first.
- `resonance/extract.py`: Sonnet extraction behind a small `LLM` interface, the cost estimate, and `findings/chunk_NN.json` files.
- `resonance/checker.py`: the citation checker. Each finding carries one quote per cited source. A citation holds up if its ID exists, was in its chunk, and its quote is in that source's own text. Citations that don't hold up are dropped (kept on file, never passed on), and a finding fails only if none hold up. The owner chose this on 2026-11-15; check before changing it. **Whose view it is (YAS-22):** each quote is tagged `own`, `relayed` or `repost` (code sets `repost`), and each finding and profile point has a basis: `own`, `shared` or `habit`. An `own` claim keeps only own quotes, a `shared` one must name whose view it is, and a rule can't rest on a shared view. `Evidence` carries this from the findings to the profile and every later step. `check_profile` / `check_match` apply the same rule to what Opus writes: only IDs from checked findings stay, and a claim with none left is removed.
- `resonance/support.py`: the final check (YAS-24, owner's rules of 2026-12-28). After each Opus step, Sonnet calls (batches of `SUPPORT_BATCH` claims, side by side) read every claim next to the full text of its posts and keep, soften or drop it. A claim the check skips, or a rewrite that turns advice into a description or loses the writer's facts, is asked about once more, then dropped (YAS-26). Rules in code run after that: "often" and the like need 3 cited posts (only when the sentence itself claims the habit, not when it reports what they said), and a claim whose newest post is over a year old says when. A current role may come only from the LinkedIn headline saved at the last fetch (`person.json`).
- `resonance/deadlines.py`: reads deadlines out of the cited posts and flags a suggestion ("Check first: ...") that names something already over. It flags and never removes. `named_anywhere` also catches a critique suggestion that names something over from a post it doesn't cite.
- `resonance/synth.py`: the Opus steps (profile, then talking points) and their cost estimate.
- `resonance/critic.py`: the persona critic (YAS-10, design in `plans/design_persona_critic.md`). Opus builds a world model once per profile, including the person's rules (saved in `world_models/<profile run>.json` and copied into each run). `run` and `match` build or reuse it before the talking points. `critique` (YAS-14) gives one full read of the owner's own text against it, written about the person in the third person. It may cite only the IDs the profile cites, and a change is kept only if the text it replaces is really in the message. A change that needs a fact `about_me.md` doesn't give becomes a question to the owner (2026-12-28, after a rewrite invented a store visit). It writes a new run folder holding `draft.md`, `critique.json`, `critique.md` and `run.json`, and no `profile.json`, so `match` still finds the right profile.
- **Cut in YAS-21 (owner, 2026-12-28):** the three drafts, the gut pass and the rewrite loop. In four blind tests they never beat the owner's benchmark message (three losses, one about equal). Don't bring drafting back to the command-line tool without the owner. The extension is different (YAS-36): the user agrees to the plan first. Old runs with drafts still load; the drafts are ignored.
- `resonance/assistant.py` and `resonance/mcp_server.py` (YAS-31): the Claude desktop extension. The first holds what the tools do, the second offers them to the Claude app. No model calls: Claude reads the posts in the user's own chat, on their plan. `estimate_fetch` only makes the free balance call. `confirm_fetch` and `forget_person` each need a click in a window on the Mac, because "always allow" in the app would skip its own prompt; don't weaken that. The credit limit goes by listed prices: one call may go over if Social Fetch raises a price, and the fetch stops right after it (owner, 2026-12-30), so don't call it a hard limit. Someone new gets a folder only once a post is saved. Claude writes a message in the app only when the user asks, and only once they've agreed to a plan for it (owner, 2027-01-01, replacing the no-drafting rule of 2026-12-30). The steps are in `prompts/assistant_brief.txt`. The rules for Claude are in `prompts/assistant_rules.txt` (under 4,096 characters, or Claude Code cuts them), and they're repeated in tool replies and descriptions, because the Claude desktop app is reported not to pass on a server's instructions. Test rule changes in the desktop app, not only in Claude Code. The server must not import `anthropic`, `typer` or `dotenv`.
- `catch_up` in `assistant.py` (YAS-35) returns the user's profile, the goal and every saved post in full, newest first, in parts of `PART_CHARS`. The brief's layout is `prompts/assistant_brief.txt` and comes only with the last part, so Claude can't start writing before it has read everything. The server can ask Claude to call it but can't force it, so test that in the desktop app.
- `extension/manifest.json` and `scripts/build_extension.py` (YAS-32): build the installable file, `dist/resonance.mcpb` (gitignored). A new module the server imports has to be added to `MODULES`. Don't publish the file without the owner.
- `resonance/page.py`: saves each run as `report.html` or `critique.html` (YAS-30). The layout lives only in `docs/index.html`; a private page is that file with the run's data written in, and `d.private` turns on what the public page must never show, such as the gap. Commands open it only in a real terminal.
- `resonance/report.py`: renders `report.md`. The Brief comes first (YAS-26): the one thing to say, the lead, the bridge, their rules as do and don't, one thing to reference, and posts from the last 90 days. The evidence follows: Profile, Their world, Sources, Citation check. Each claim links to its posts and says when they're from. The word limits in `match_system.txt` keep the brief to one desktop screen.
- `resonance/ui.py`: `rich` tables, spinner and progress bar, used only when stdout is a real terminal. Piped output and tests keep the plain lines, so change both when a message changes.
- `docs/`: the public report viewer (GitHub Pages) and its data in `docs/samples/`. `scripts/export_sample.py` writes that data and `examples/<id>/report.md`, only for people in `examples/samples.json`. The page shows the person's rules but never the guesses about their day, and never the writer's biggest gap, which stays in private runs (owner, 2026-12-28). The critique may appear only as a prediction: third person, labeled with `critique_label`, a source on every point (owner, 2026-12-28; this replaces the earlier rule against showing it). `rules_note` labels rules the person never stated about how to write to them ("Inferred from his posts"). The exporter drops points with no source and refuses first-person text. A fix that removes a private detail goes in `private_corrections.json` in the person's data folder, because `samples.json` is public. Other hand corrections go in `corrections`, `rule_corrections` and `critique_corrections` in `samples.json`, never in the output files, and the page lists them. Drop any rule or claim that rests on a guest's view. `run` pins which run is published, and `critique_run` names the critique to show. Run that critique on `--corrected-copy` data, so it doesn't use claims the page has corrected. The Lenny sample's filtered posts and published run are in `data/lenny_sample/support_run` (older runs are in `views_run` and `data`): set `RESONANCE_DATA_DIR` to it to export. `scripts/record_demo.py` records any real, paid command and trims it for a GIF; the README shows `docs/report.png` for now.
- `resonance/prompts/`: prompt text files. Keep them domain-neutral. The word limit lives in `config.py`.
- `resonance/config.py`: defaults, including the extraction model, effort, output limit and chunk size.
- `resonance/pricing.py`: every credit cost and model price, plus a `LAST_CHECKED` date. Update this file, never hard-code prices elsewhere.
- `.github/workflows/tests.yml`: runs `pytest` on every push and pull request, on Python 3.11 and 3.12. It uses no keys.
- `tests/`: `conftest.py` has the fake Social Fetch and the fake Claude (`FakeLLM`). Add new API shapes there.

## Rules
- **Secrets:**
  - Never print, log, commit or paste API keys. Keys live only in `.env`, which is gitignored.
  - Don't open `.env`. To check that a key is set, test whether the variable exists, not its value.
- **Personal data stays out of git:** that means `data/`, `about_me.md`, `benchmarks/` and fetched posts. Don't paste founders' post text into PRs, issues or commits. The only exception is `docs/samples/` and `examples/`, for people the owner has approved in `examples/samples.json` after reading the full report. Never add anyone the owner is contacting.
- **Stable IDs:** never renumber `P#` / `S#` IDs. Reports cite them.
- **Prompts:** keep them in separate text files and keep them domain-neutral. "Founder job outreach" comes from the goal, not the code.
- **The person's rules are hard constraints** (the owner's rule of 2026-11-15, YAS-15). What a person says about how they want to be written to (length, directness, what they can't stand) goes in the talking points, and a message that breaks one gets a High flag. Messages are capped at 100 words; a person's rule can only lower the cap.
- **Tests:** keep them offline. Any new API call gets a fake in `tests/conftest.py`.

- **Runs are capped:** `CappedLLM` in `extract.py` stops a run before any call that could take it past `MAX_RUN_COST` ($3, the owner's limit of 2026-12-28; `--max-cost` changes it for one run). Every model call goes through it.
- **Pronouns:** reports say "they" unless the person's posts state their pronouns.

## Check with the owner first
- Any change to the models: Sonnet 5.5 (`claude-sonnet-5-5`) reads the chunks and does the final check (owner, 2026-12-28), and Opus 5.5 (`claude-opus-5-5`) does the synthesis. Exception, approved 2026-11-15: Anthropic's recommended server-side refusal fallback (`fallbacks: "default"`) stays on, so a declined chunk may be finished by Claude Sonnet 5.
- Any live call that spends money outside the normal confirmed `resonance run` flow, including test calls.
- Changes to how fetched data is stored or cached, or deleting anyone's saved data.
- Changes to how chunk-and-merge works or how citations link back to posts.
- Adding a new paid service or dependency with a cost.

## Workflow
- **Branches:** one per Linear issue, using Linear's branch name (for example `yasoelmehrek/yas-7-chunked-extraction-with-citation-checker`).
- **Linear:** set the issue to **In Progress** when you start. When the PR opens, comment with what was verified and what wasn't. Set it to **Done** only when every acceptance criterion is met, including live checks.
- **Commits:** start the subject with the issue key, for example `YAS-7: Add citation checker`. Add a short body that says why.
- **PRs:** one per issue, titled `YAS-N: <issue title>`. The description says what changed, what was verified (tests, end-to-end run) and what still needs the owner. The PR's "What still needs the owner" section lists only open decisions; if there are none, it says "Nothing".
- **Merging (the owner chose this on 2026-12-30, replacing the rule of 2026-11-15):** the owner merges. Claude never merges a PR. When a PR is ready, give the owner a squash message in the usual format (subject `YAS-N: <title> (#n)`, why, what changed, what was verified, the Co-Authored-By line). After the owner merges, sync `main` locally. If something can't be checked without spending money, stop and ask the owner. Things unverified only because of access don't hold a PR; say so in it and on the Linear issue.
- **Verification:** go by each issue's "Acceptance Criteria and Verification" section, and exercise the real `resonance` command, not only unit tests. Say plainly what couldn't be verified and why.

## For every Linear issue

1. Read it. If "done" isn't testable, ask me before coding.
2. Work on a new branch. Write a failing test, then make it pass.
   If a test doesn't fit, say what proof you'll use instead.
3. Commit to the branch, then send the full issue text to the
   reviewer subagent and have it review the branch against main.
4. Fix blockers, commit and review again, 3 rounds at most. If still
   blocked, comment on the issue and stop. If the only blocker is
   something that costs money to check, stop and ask me.
5. On PASS, open a PR with the test proof and the reviewer's verdict.
6. Link the PR in Linear. Never merge.
