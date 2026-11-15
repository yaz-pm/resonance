# Design: Persona critic (YAS-10)

**Update (YAS-15, 2026-11-15):** the world model now also holds `their_rules` and `max_words`. It's built *before* the drafts, so the writer drafts under the person's rules. "broke their rule" is a new flag kind, always High. Going over the word limit (100, or lower by rule) adds a counted High length flag. A rule-breaking version can't be marked best while another version is clean.

**Status:** approved by the owner on 2026-11-15, with all four recommendations, and built in YAS-10. One detail differs from the draft below: `run.json` keeps each call's tokens and cost under `critic.calls`.
**Source:** [feature_spec_v2.md](feature_spec_v2.md), "B. Persona critic"; YAS-10; lessons from the YAS-11 hand test.
**Prompts:** `resonance/prompts/world_model_*.txt`, `gut_*.txt`, `critique_*.txt`. They're domain-neutral ("the person", "the writer", "a message"). The flag list, verdicts and limits come from `config.py`.

---

## 1. The three calls

All three use Opus 5.5 (`claude-opus-5-5`) at synthesis effort, with the server-side fallback on, as approved.

| Call | When | Sees | Returns |
|---|---|---|---|
| **World model** | Once per profile, then reused | The profile and the person's name | `WorldModel` |
| **Gut pass** | Every `run` and `draft` | The world model, profile and all three drafts | One `GutRead` per draft, and the pick |
| **Critique** | Every `run` and `draft`, on the picked draft | The world model, profile, picked draft, the writer's about-me (only so rewrites stay true) and the flag list | `Critique` |

- **The critic sees the profile, not raw posts.** The YAS-11 hand test worked from the profile alone, and that keeps each call to about 8–10k input tokens.
- **The about-me goes only to the critique call.** The prompt tells the critic it hasn't "seen" it. It's there so a rewrite can use real facts, and so `needs_confirmation` can mark facts the about-me doesn't support (the YAS-11 lesson).

## 2. Output shapes (Pydantic, enforced through structured output)

```text
WorldModel
  daily_reality:  [WorldPoint]
  psychology:     [WorldPoint]
  inbox_behavior: [WorldPoint]
WorldPoint: text, source_ids [ID], inferred: bool    # inferred=true → "unknown: inferred from role"

GutPass
  reads: [GutRead]           # one per draft, in draft order
  pick: strategy name
  pick_reason: str
GutRead: strategy, subject_reaction, opening_reaction,
         vibe: spam|bot|human|gets_me, survives: yes|maybe|no, source_ids [ID]

Critique
  subject_reaction, opening_reaction, vibe, red_flags [str], survived_gut: bool
  close_read: {motivation_fit, bridge, credibility, ask_worth_it}: each {text, source_ids}  # empty if not survived
  verdict: Yes|Maybe|No, verdict_reason, likely_action: reply|forward|skim_and_forget|archive|delete
  flags:   [Flag]   kind, location, severity: High|Medium|Low, issue, source_ids
  changes: [Change] current, why, rewrite, needs_confirmation: bool, source_ids   # ranked, at most 5
```

**Flag kinds** (from `config.py`):
- wrong motivation
- weak bridge
- bad personalization (including "I noticed…" and flattery)
- CTA mismatch
- tone clash
- credibility gap
- length
- spam

## 3. Checker rules (same spirit as `check_profile` / `check_match`)

The checked set of IDs is the IDs the saved profile cites. This matches the rule already used for `draft`.

| Item | Kept if | Otherwise |
|---|---|---|
| World model point | It has at least one checked ID, **or** `inferred` is true with no IDs | Removed, and listed in Citation check |
| Gut read, close-read item | It has at least one checked ID | IDs not in the profile are dropped. An item left with none keeps its text but is marked "no citation" (proposed) |
| Flag | It has at least one checked ID | Removed |
| Change | It has at least one checked ID **and** `current` appears exactly in the draft (the same normalising as the quote check) | Removed. This stops the critic from "quoting" text the draft doesn't contain |
| Pick | It names one of the three strategies | Fall back to the first draft that got `survives: yes`, else Draft 1, with a warning |

IDs written inside text are stripped, as in v1. The report's citation count includes the critic's citations, and the failure count stays at 0 by construction.

## 4. Storage (your decision)

**Proposed:**
```text
data/people/<slug>/
  world_models/<profile run id>.json   # built once per profile, reused by every later run/draft on it
  runs/<id>/
    world_model.json                   # copy of the one used, so the run folder stands alone
    critique.json                      # gut pass + critique, with the checker's drops
    report.md                          # gets a "Critique" section after Drafts
    run.json                           # + critic: {world_model: built|reused, gut: {...}, critique: {...}, picked}
```
- **Earlier run folders are never changed.** That fits your rule for `draft`, which is why the shared world model lives in `world_models/` and not inside the source run.
- **`forget` already deletes the whole person folder**, so these files go with it.
- **Alternative:** no `world_models/` folder. Every run rebuilds the world model, which costs about $0.10 more per run and gives a slightly different world model each time.

## 5. Checked quotes per run (your decision)

**Proposed: yes.** `run` also writes `runs/<id>/quotes.json` (source ID → first checked quote), from the same findings the report already uses.
- `draft` copies `quotes.json` from its source run, so redraft reports show real quotes in Sources again.
- Runs made before this change have no `quotes.json`, so they keep showing the opening words. That includes example-founder's current one.
- The critic doesn't need it, so this is only about the Sources section.

## 6. Commands and flags
- `run` and `draft` run the critic after match and drafts. It doesn't run when the match was skipped or failed.
- `--no-critic` skips the critic. Behaviour and estimate are then exactly as today.
- A critic failure keeps match and drafts, notes the error in the report, and exits non-zero.

## 7. Cost (Opus: $4 per million tokens in, $20 per million out)
| | About | At most |
|---|---|---|
| World model (first time per profile) | $0.10 | $0.68 |
| Gut pass | $0.10 | $0.68 |
| Critique | $0.13 | $0.68 |
| **Critic total, first run on a profile** | **≈ $0.33** | ≈ $2.04 |
| **Critic total, later draft runs** | **≈ $0.23** | ≈ $1.36 |

These sit inside your $0.40–0.80 guess for the full loop. The rewrite loop (YAS-13) adds up to 2 rewrites and 2 critiques later. The "at most" assumes every call uses its whole 32k output limit, the same convention as today.

## 8. Report: Critique section (sketch)
```text
## Critique
_How example-founder would likely read these, played by claude-opus-5-5 from the profile above._

### Their world
**Daily reality** … [P189, P244]
**How they decide** …
**Their inbox** … (inferred from role)

### First two seconds
| Draft | Subject | Opening | Vibe | Keeps reading? |
| 1. Shared belief | … [P243] | … | human | maybe |
| 2. Proof of work | … | … | gets me | yes ← picked |
| 3. Direct and brief | … | … | human | maybe |
Picked Draft 2: <reason>

### Full read: Draft 2 (Proof of work)
**Verdict: Maybe** (likely: forward) — <reason>
Pass 1 … / Pass 2: motivation, bridge, credibility, the ask …
| Flag | Where | Severity | Issue |
Ranked changes: 1. "<current>" → "<rewrite>" (why …) [confirm first]
```

## 9. Tests (all offline, with `FakeLLM` extended for the three output types)
- Grounding: uncited world-model points are removed, and inferred ones are kept and labelled. Flags or changes with no checked ID are removed. A change whose `current` isn't in the draft is removed.
- Structure: the report has the world model, a gut table with 3 rows, a verdict, flags and changes.
- The world model is reused (0 world-model calls the second time) and copied into the run.
- When all three drafts get `no`, the least-bad pick is still critiqued, and the report says none survived.
- `--no-critic` matches v1: no critic calls, and no critic cost in the estimate.
- A critic failure keeps match and drafts, and exits non-zero.
- `quotes.json` (if approved) is written by `run`, and `draft` reports show real quotes.
- `forget` removes everything.

## Decisions needed
1. **Prompts and output shapes** (sections 1–3 and the six prompt files): approve, or change.
2. **Storage** (section 4): `world_models/<run id>.json`, reused and copied into each run, or rebuild every run.
3. **Quotes** (section 5): `run` saves `quotes.json`, yes or no.
4. **Gut-read items with no citation** (section 3): keep the text marked "no citation", or remove it.
