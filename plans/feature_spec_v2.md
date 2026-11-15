# Feature Spec: Resonance V2: Redraft and Persona Critic

**Source:** The owner's V2 plan (conversation, 2026-11-15); [YAS-10 Persona critic](https://linear.app/yaseen-personal/issue/YAS-10/persona-critic-v2); "V2 (Milestone 2)" in [project_spec.md](project_spec.md). The structure and checklist borrow from Extruct's [email-response-simulation](https://www.skills.sh/extruct-ai/gtm-skills/email-response-simulation) skill.
**Date:** 2026-11-15
**Deadline:** None given.

## Overview
> V2 adds two things. `resonance draft` writes a new match and drafts from a person's saved profile, so trying a new goal costs cents instead of a full re-run. A persona critic then reads the drafts as that person would, flags what fails, and tightens the best draft. The aim is a first message the founder actually replies to, not just one that's well researched.

**Not in this spec:** housekeeping. Updating CLAUDE.md to show the MVP done and V2 next, and deleting the 8 merged branches on GitHub, is a separate chore done before V2 starts.

---

## 1. Product Requirements

### Who it's for and the job to be done
- **User:** the owner, running Resonance locally for job outreach to founders.
- **Job to be done:** When a person already has a profile, the owner wants to try a new goal or new drafts and have them pressure-tested by a stand-in for that person, so they can send the version most likely to get a reply without paying to re-read every post.

### Step 0: Test before building (gate)
- In a Claude Code session, give Extruct's SKILL.md and its persona-review template, example-founder's latest `report.md` and one of its drafts. Skip Extruct's research step, because the report replaces it.
- The owner reads the critique. **If it doesn't change how they'd edit the draft, stop and rethink the critic before building B.** Part A goes ahead either way.
- Read Extruct's text for its structure only. Don't copy it into the repo, since the repo states no license.

### A. Redraft from a saved profile (built first)
- New command: `resonance draft <person> --goal "..."`. Optional flags: `--about <path>` (default `about_me.md`), `--yes`, and `--no-critic` (once B exists).
- It reuses the person's latest saved, checked profile. It makes no Social Fetch calls and no extraction calls. It runs only the match-and-drafts step, the same Opus call and prompt as in `run`.
- It writes a new run folder with `run.json` (recording which run the profile came from), `match.json` and `report.md`. The Profile, Sources and Citation check sections match what `run` produces.
- The same cost estimate and confirmation come before spending, and the actual cost is shown at the end. The expected cost is about $0.15–0.25, against about $0.85 for a full run.

### B. Persona critic (YAS-10)

**World model.** It's built once per profile from the cited profile, then saved and reused by later `draft` and `critique` calls on that profile.
- **Daily reality:** what they're building or worried about now.
- **Psychology:** how they decide, and what earns their trust.
- **Inbox behavior:** their tolerance for cold email, why they'd ignore one, and what would make them reply.
- Every point cites posts (`P#`/`S#`) or is marked **"unknown: inferred from role"**. Nothing else is allowed.

**Critique**, written in character as the person:
- **Two passes.** A gut reaction comes first (subject, opening line, overall vibe). The closer read (motivation fit, the bridge to the owner, credibility, whether the ask is worth their time) happens only if the email survives the gut pass.
- **Verdict:** Yes, Maybe or No, with one or two sentences of reasoning.
- **Flags**, each with a location (subject or paragraph) and a severity of High, Medium or Low:
  - wrong motivation
  - weak bridge
  - bad personalization, including "I noticed…" and flattery
  - CTA mismatch
  - tone clash
  - credibility gap
  - length
  - spam
- **Ranked changes:** for each, the current text (exact), why it fails *for this person*, and a suggested rewrite.
- Every reaction and flag cites the posts behind it. A reaction with no checked citation is removed, the same rule as the rest of the report.

**Selection and loop**, run automatically at the end of `run` and `draft`:
1. A gut pass on all three drafts picks the strongest one.
2. That draft gets the full critique.
3. The writer (the existing Opus drafts step, not the critic) rewrites it, applying only the top-ranked changes.
4. The rewrite is critiqued again. That makes at most 2 rewrites and 3 full critiques.
5. The loop stops early when the verdict is Yes with no High flags, or when a rewrite barely changes the draft (threshold set at build time and recorded).

**Guardrails against over-polishing**
- Only the top-ranked changes are applied, never every change.
- Every version stays side by side in the report: the original, rewrite 1 and rewrite 2, each with its verdict and flags. The owner can pick an earlier one.
- The critic plays the person and never writes the email. The writer stays the writer.
- Rewrites keep the draft rules: email channel, a 150-word body, and the same strategy name.

**Critique your own draft:** `resonance critique <person> --draft my_edit.md` gives one full critique of the owner's text against the saved world model. It does no rewrites and saves the critique to a file.

**Cost:** the owner guesses $0.40–0.80 per person. This gets confirmed once the critic is built. The estimate shown before spending includes the critic's calls at their worst case (3 critiques and 2 rewrites).

### UI/UX (terminal and report)
- The terminal shows each critic step on one line, for example `Gut pass: picked Draft 2 (Proof of work)`, `Critique 1: Maybe, 2 High flags`, `Rewrite 1…`, `Critique 2: Yes, 0 High flags. Stopping.`
- `report.md` gets a new **Critique** section after Drafts. It holds the world model (with citations), the gut-pass result for all three drafts, then each version of the chosen draft with its verdict, flags table and ranked changes. A short note points to the version with the best verdict.

### Edge Cases
| Scenario | Expected Behavior |
|----------|-------------------|
| `draft` or `critique` on a person with no saved profile | Clear message telling the owner to run `resonance run` first. No model calls. |
| The latest run failed before writing its profile | Use the newest run that has a checked `profile.json`, and say which run it came from. |
| A critic citation points to an ID that isn't in the saved, checked profile, or its quote isn't in the source | The citation is dropped. A reaction left with none is removed and counted in Citation check. |
| The world model has a point with no citation and no "unknown" marker | The point is removed and counted in Citation check. |
| All three drafts get No on the gut pass | Loop on the least-bad draft anyway, and say plainly in the report that none survived the gut pass. |
| A rewrite goes over 150 words or changes strategy | The checker flags it, and it's handled like any over-limit draft in v1. |
| The critic call is declined and the server-side fallback finishes it | Recorded in `run.json` and shown in the terminal, as extraction does now. |
| A critic or rewrite call fails partway | Keep the versions done so far, mark the loop as stopped by error in the report, and exit non-zero. Drafts and match are still written. |
| `--no-critic` | `run` and `draft` behave exactly as v1, and the estimate leaves out the critic. |
| `critique --draft` file is empty or missing | Error before any model call. |

### Out of Scope
- Sending anything. The output is still drafts only.
- Batches or lists. Each command still covers one person.
- Reply tracking, other domains, follow-ups and a web app.
- Re-fetching or re-extracting in `draft` or `critique`. Fresh posts mean `resonance run --refresh`.
- Rewrites of the owner's own draft in `critique --draft`. It's critique only.
- Extruct's research step and its sales-only parts: tiers, KPIs and budget authority, and the "scraping tell" flag. The data comes from the person's own posts, not a scraped table.

---

## 2. Engineering Requirements

### Scope of Changes
**Confirmed in the code:**
- `resonance/cli.py`:
  - Today `run` does extraction, then profile, then match, then report inside `_run_models`.
  - `draft` needs the match and report half on its own.
  - The critic adds a step after match.
  - `critique` is a new command.
- `resonance/synth.py` holds the Opus steps. The world model, gut pass, critique and rewrite join it.
- `resonance/checker.py` drops citations and removes unsupported claims for the profile and match (`check_profile` and `check_match`). The same rule extends to the world model and critique.
- `resonance/report.py` renders `report.md`. It gets a Critique section.
- `resonance/prompts/` gets new prompt files for the world model, gut pass, critique and rewrite, kept domain-neutral. Flag names and severity levels go in `config.py`.
- `resonance/config.py` gets the loop limits: max rewrites, the stop rule, and how many top changes to apply.

**Inferred:**
- The cost-estimate code needs a critic estimate (a fixed number of calls with known input sizes).
- `tests/conftest.py`'s `FakeLLM` needs canned outputs for the new calls.

### Data, API, and Dependency Changes
**Proposed, and each needs the owner's OK because it changes how data is stored:**
- **Run folders from `draft`:** a new folder per call, with `run.json` gaining `profile_from: <run id>`. No `profile.json` copy is made, because the report reads the source run's profile.
- **World model:** saved as `world_model.json` in the run folder that holds the profile, and reused while that profile is the latest.
- **Critique files:** `critique.json` (every version, verdict, flag and change) in each run folder, and `critique_NN.md` for `critique --draft` runs.
- **Which IDs count as checked in `draft` and `critique`:** today the checked set is rebuilt from `findings/`, which `run` clears and rewrites. A redraft from a saved profile should check against the IDs that profile already cites, so it doesn't depend on `findings/` still matching. That changes how citations link back for these commands.

No new libraries and no new paid services. It uses the same Anthropic API and the same models.

### Models (owner-approved 2026-11-15)
- **World model, gut pass and critique:** Claude Opus 5.5 (`claude-opus-5-5`), at synthesis effort.
- **Rewrite:** the existing Opus drafts step.
- The server-side refusal fallback (`fallbacks: "default"`) stays on, as already approved.

### External Services and Setup
- None new. It uses the existing `ANTHROPIC_API_KEY`, and needs no Social Fetch key for `draft` or `critique`.

---

## 3. Verification: Success and Proof
These are planned checks. None has been run yet.

### Successful Outcome
For a person with a saved profile:
- `resonance draft` produces a new match and drafts in under a minute for about $0.25, with no fetch and no extraction.
- The report's Critique section shows, in that person's voice and with citations, why the best draft would or wouldn't get a reply.
- It shows an improved version, every earlier version, and which one to send.
- The owner judges the final version better than the v1 draft it started from.

### Verification Criteria and Methods
| Criterion | How to verify | Passing result |
|-----------|---------------|----------------|
| Step 0 gate | Owner reads the Extruct-style critique of one example-founder draft | The owner says it would change their edit. Otherwise B is rethought before building. |
| `draft` reuses the profile | `pytest` with the fake Social Fetch and `FakeLLM`, then live `resonance draft example-founder --goal "..."` | 0 Social Fetch calls (`fetch_log.jsonl` line count unchanged), 0 extraction calls, and one Opus match call |
| `draft` cost and speed | Live run; read `run.json` | Actual cost ≤ $0.30 (without critic), under 60s |
| `draft` report is complete | Open the new `report.md` | It has Profile, Match, Drafts, Sources and Citation check. Its Profile matches the source run's. `run.json` names `profile_from`. |
| A new goal changes the match | Live `draft` with a different goal from the last run | Match and drafts reflect the new goal, and the Profile is unchanged |
| World model is grounded | `pytest`: points without a citation or the "unknown" marker are removed. Live: read the world model. | Every point cites `P#`/`S#` that passes the checker, or is marked "unknown: inferred from role". 0 failures. |
| Critique is grounded, not generic | Live run on example-founder; read the critique (owner review) | Reactions cite posts and refer to things specific to example-founder. Citation check shows 0 failures. |
| Critique has the full structure | `pytest` on the rendered report; live read | Gut pass for all 3 drafts, verdict (Yes/Maybe/No), flags table with severities, ranked changes with current text, reason and rewrite |
| Loop limits hold | `pytest` with `FakeLLM` scripted for each case: Yes-with-no-High after critique 1, a near-identical rewrite, and never Yes | Stops after 1, after 2, and after 3 critiques respectively. Never more than 2 rewrites. |
| Writer applies only top changes | `pytest`: the rewrite prompt contains only the top-ranked changes | Only the configured top-N changes are passed to the writer |
| All versions kept | Live report | Original, each rewrite, and each version's verdict shown side by side |
| Rewrites keep draft rules | `pytest` and live | Each version ≤ 150 words with the same strategy name, or flagged by the checker |
| The critique really helps (YAS-10) | Owner compares the original v1 draft with the final version for example-founder, not knowing which is which | Owner picks the final version and judges it sendable with light edits |
| Own-draft critique | Live `resonance critique example-founder --draft my_edit.md` | One critique saved to a file. No rewrites. Cost shown. |
| No profile yet | `pytest`: `draft` or `critique` on an unknown person | Clear message, exit non-zero, 0 model calls |
| `--no-critic` | `pytest` and a live `run`/`draft` with the flag | Output matches v1. No critic calls in `run.json` or the estimate. |
| Critic cost | Live `run` on example-founder with the critic | Actual critic cost recorded in `run.json`. Within the shown estimate's "at most". The owner's $0.40–0.80 guess is confirmed or corrected. |
| Existing `run` still works | Full `pytest`, then live `resonance run` on example-founder (cached) | 0 fetch calls, citation check 0 failures, and the profile, match and drafts as before plus the Critique section |
| `forget` still removes everything | `pytest`: `forget` after `draft` and `critique` | `data/people/<handle>/` gone, including world model and critique files |

### End-to-End Proof
- **Environment:** local terminal, with live Anthropic calls after the confirmation prompt.
- **How it's driven:** the real `resonance` commands in a terminal, as the owner would type them.
- **Starting state and inputs:** example-founder's saved data from run `20261115T185225Z`, `about_me.md` filled in, and a goal different from the last run's.
- **Steps:**
  1. `resonance draft example-founder --goal "<new goal>"`. Confirm the estimate. Wait for the critic loop.
  2. Open the new `report.md`. Read the world model, gut pass, each critique and each version.
  3. Edit the best version by hand into `my_edit.md`, then run `resonance critique example-founder --draft my_edit.md`.
  4. Do the blind comparison: the original v1 draft against the final version.
- **Expected final result:** a report with match, drafts and a cited Critique section with up to three versions, a separate critique file for the owner's edit, 0 fetch calls, citation check 0 failures, and actual costs shown and recorded.
- **Evidence to capture:** the terminal log, both `run.json` files (costs, timing, `profile_from`, loop stop reason), `report.md`, the critique file, the `fetch_log.jsonl` line count before and after, and the owner's blind-comparison verdict.

### Verification Constraints
- **Owner review:** the Step 0 gate, "grounded, not generic", and the blind comparison need the owner. An agent can prepare them but can't pass them.
- **Live calls:** each live check costs about $0.25–1.00 and needs `ANTHROPIC_API_KEY`. They run through the normal confirmed commands. Any test call outside them needs the owner first.
- **Reply rate:** whether critiqued drafts get more replies only shows up after real outreach to about 10 founders. That's outside this spec.

---

## Assumptions and Open Questions
- **Assumption:** the latest checked profile is good enough to critique against. If a profile is thin, the world model will be mostly "unknown", and the critique will say so instead of inventing.
- **Assumption:** the rewrite reuses the existing drafts prompt with the ranked changes added. If that gives poor rewrites, it may need its own prompt file. It still runs on Opus, so no model change is involved.
- **Assumption:** the critic sees the profile and checked findings, not raw post text. If citations are too coarse, giving it the cited quotes is the next step.
- **Open question (owner):** approve the storage proposal: new run folders from `draft` with `profile_from`, `world_model.json` stored next to the profile, and `critique.json` / `critique_NN.md`.
- **Open question (owner):** in `draft` and `critique`, check citations against the IDs the saved profile cites, rather than rebuilding from `findings/`. This changes how citations link back, so it needs the owner's OK.
- **Open question (build time, then owner):** the "barely changes" threshold for stopping the loop, and how many top changes to apply per rewrite (proposed: the top 3).
- **Open question (owner):** whether the critique for the owner's own draft (`critique --draft`) should go in the latest run folder or a new one.

## What Agents Should Ask You
- **Check with me first:**
  - any model change
  - the storage and citation-linking proposals above
  - live calls outside the normal confirmed commands
  - changing the flag list or verdict scale
  - copying Extruct's text into the repo
  - starting B if the Step 0 gate fails
