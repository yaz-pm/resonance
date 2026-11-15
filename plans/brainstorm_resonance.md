# Brainstorm: Resonance

**Date:** 2026-11-14

---

## Core

### What are you building?
Resonance helps you write a message that actually resonates with one specific person, so they reply. It builds a deep, cited profile of the person from their public posts, finds the overlap between what they value and what you can honestly offer, and drafts the message.

It came out of a job search: emailing founders about roles I was underqualified for but really wanted. Feeding one founder's LinkedIn and X posts to an AI gave a remarkable sense of what he wanted, but two things broke: there was too much data to process well, and even with that understanding I didn't know how to turn it into the right message. Resonance does the whole job, from data to draft.

v1 is for my own founder outreach. Long term, people persuade each other online every day (email, LinkedIn, everywhere), so the core should eventually work in any domain.

**Project type:** Personal project

### MVP Features
- **One-command Python script** run locally: `founder profile links + goal → one output file`.
- **Inputs:**
  - The founder's LinkedIn and/or X profile links.
  - My reusable "about me" file (resume, projects, stories that show what I can do). I write it once and reuse it.
  - A one-line goal, e.g. "I want an interview for the Future AI Founder role."
- **Fetching with a cache:** pulls all of the person's posts via the Social Fetch API and saves them, so I never pay to fetch the same person twice.
- **Manual paste-in:** if something can't be fetched, or I want to add a job post or podcast transcript, I can paste text in by hand.
- **Chunked reading:** works through posts in chunks so even hundreds get read properly instead of overwhelming the model, then merges everything into one picture of the person.
- **One output document with three parts:**
  1. **Profile:** what they value, what they hire for, pet peeves, the stories they keep coming back to, and how they write. **Every point links to the actual posts** so I can verify it isn't made up.
  2. **Match:** my three strongest overlaps with what they care about, my biggest gap and how to handle it honestly, and the one angle I should lead with.
  3. **Drafts:** two or three short draft messages, each built on a different strategy.
- I pick a draft, make it sound like me, and send it myself.

### Verification: Success and Proof
- **Success looks like:** I go from a founder's profile links to a draft I'm happy to send in minutes, with a clear angle I didn't come up with myself. I'm never left staring at a blank email.
- **How to verify:**
  - **Side-by-side on example-founder:** run Resonance on the same founder I profiled by hand. It must catch everything the manual version caught, plus things the manual run missed because of data volume.
  - **Citation spot-check:** check ~10 claims; every one must trace back to a real post. **Even one made-up claim is a fail.**
  - **Angle test:** the match section gives a lead angle I didn't think of on my own.
  - **Draft test:** at least one draft I'd actually send with only light edits.
  - **Speed:** minutes, not the big chunk of an evening the manual version took.
  - **Real-world result:** after using it on ~10 founders I actually want to reach, more of them reply than with my cold outreach without it. Even 2–3 real replies from people I had no business hearing back from counts as a yes. (Tracked by hand in a spreadsheet.)

---

## Optional Questions

### Future Features / Ideas (for v2, v3 etc)
- **Persona critic (v2):** the AI plays the founder (a simulated persona) and reacts to my drafts. This is the exciting part, but it only comes after profile and matching are proven good.
- Built-in reply tracking.
- Other domains: sales, fundraising, general persuasion. The core stays general so these are easy to add.
- A simple local web app, if I start using it a lot or want others to try it.
- Follow-ups, interview prep, conversation coaching.

### Out of Scope
- **No sending.** Drafts only; I edit and send from my own email or LinkedIn. This keeps me in control and keeps it from ever becoming a spam tool.
- **No reply tracking.** A manual spreadsheet for the first ~10 founders.
- **One person per run.** No batches or lists. The point is depth on one person, and batching pulls toward mass outreach.
- **No simulated persona / persona critic** (v2).
- **Only job outreach to founders.** No sales, fundraising, or other domains yet.
- **No follow-ups, interview prep, or conversation coaching.** It stops at the first message.
- **No web app or UI.** Just the script and an output file.

### Design & Style
- N/A for v1 (no UI). Output is a single readable document. Time goes into output quality, not interface.

### Tech Stack
- Language: Python (likely, open to recommendation)
- Framework: none, a CLI script
- Database: undecided (needs a local cache of fetched posts per person)
- Hosting: none, runs locally on my computer
- Auth: none (single user)
- AI model: **undecided**
- Already set up: Social Fetch (used before; the data is good). API keys still needed for Social Fetch and the chosen model.

### Other Engineering Requirements
- Local-only, single user.
- Cache fetched posts per person so the same profile is never paid for twice.
- Chunk-and-merge processing that scales to hundreds of posts.
- Every profile claim must carry a citation back to its source post(s). Traceability is a hard requirement, not a nice-to-have.
- Keep the core domain-agnostic (founder/job outreach is a configuration of it, not baked in).
- API keys kept out of code (e.g. environment variables).

### Existing Context
- **Manual example-founder profile** from my first hand-run: the benchmark for what good output looks like and the baseline for the side-by-side test.
- **Prior Social Fetch usage:** confirms the data source is good.
- **The v1 flow and milestones** worked out in this brainstorm.
- No code or repo yet.

### What Agents Should Ask You
- **Check with me first:**
  - Which AI model to use.
  - Anything that costs money on Social Fetch (or the model API).
  - How fetched data is stored and cached.
  - How the chunk-and-merge step works.
  - How citations link back to posts.

### Open Questions and Next Step
- **Open questions:**
  - Which model, and whether to use different models for the chunk reading and the final synthesis.
  - Chunk-and-merge design: chunk size, what each chunk extracts, and how merging avoids losing details or inventing new ones.
  - Citation format: how a profile point links to post IDs/URLs in the output file, and how to keep citations accurate through the merge step.
  - Cache storage: format and location (e.g. JSON files per person vs. SQLite), and when to refresh a cached profile.
  - Output file format (Markdown likely) and structure.
  - How pasted text (job posts, transcripts) is cited, since it has no post URL.
  - How draft "strategies" are defined, so the 2–3 drafts are actually different.
  - Social Fetch: cost per profile, rate limits, and coverage for LinkedIn vs. X.
  - Handling the privacy of stored posts: they stay local, plus a simple way to delete a person's cached data.
- **Next step:** Write a spec (e.g. with `create-spec`) and settle the open questions with me before an agent builds anything.
