# Resonance

Write a message that actually resonates with one specific person, so they reply.

Resonance builds a cited profile of one person from their public posts, finds the overlap between what they value and what you can honestly offer, and drafts a first message. v1 is a local Python CLI for job outreach to founders.

- Brainstorm: [plans/brainstorm_resonance.md](plans/brainstorm_resonance.md)
- Spec: [plans/project_spec.md](plans/project_spec.md)

## Setup
Requires Python 3.11+.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env              # then add your Social Fetch and Anthropic keys
cp about_me.example.md about_me.md # then fill it in
```

## Usage
```bash
# Fetch and save one person's posts (asks before spending credits)
resonance run --linkedin https://www.linkedin.com/in/<handle>/ --x @<handle> \
  --goal "I want an interview for the Future AI Founder role"

# Add text that can't be fetched, like a job post or a podcast transcript
resonance run --linkedin <handle> --paste job_post.md

# Fetch new posts for someone already saved
resonance run --linkedin <handle> --refresh

# Delete everything saved for a person
resonance forget <handle>
```

Useful flags:
- `--linkedin-max` / `--x-max`: post limits (defaults 200 and 300).
- `--linkedin-id`: skip the ID lookup.
- `--name`: folder name.
- `--yes`: don't ask before spending.

Everything for a person is saved under `data/people/<handle>/`, which is gitignored. Posts get stable IDs (`P1`, `P2`, …), pasted text gets `S1`, `S2`, …, and every Social Fetch call is logged with its credit cost in `fetch_log.jsonl`.

After the sources are saved, `run` shows one estimate for all the model calls and asks before going on (`--yes` skips the question). Then:

1. **Extraction:** Claude Sonnet 5.5 reads the sources in chunks (`--chunk-tokens`, default 10,000) and returns findings, each citing posts with an exact quote from each. A citation checker drops any citation whose quote isn't in its post. Findings are saved to `data/people/<slug>/findings/chunk_NN.json`.
2. **Profile:** Claude Opus 5.5 merges the checked findings into a profile: values, what they look for in people, pet peeves, recurring stories and writing style.
3. **Match and drafts:** Opus compares the profile with your `about_me.md` and the `--goal`, then writes the three strongest overlaps, your biggest gap, a lead angle, and three email drafts of 150 words or fewer (shared belief, proof of work, direct and brief). This step is skipped if `--goal` or `about_me.md` is missing.
4. **Report:** the checker runs again on everything Opus wrote, so every claim in the report cites a checked post. `report.md` has five parts: Profile, Match, Drafts, Sources and Citation check.

Each run is saved in `data/people/<slug>/runs/<timestamp>/` with `report.md`, a snapshot of `about_me.md`, `profile.json`, `match.json` and `run.json` (goal, models, tokens and actual cost). The command prints the report's path, the citation summary and the actual cost.

## Privacy
- **Public posts only.** Resonance reads a person's public LinkedIn and X posts, plus any text you paste in yourself.
- **Saved data stays on your computer.** Posts, profiles and drafts are saved under `data/`. That folder, `about_me.md` and `benchmarks/` are gitignored. To do its work, Resonance sends the person's handle to Social Fetch, and the posts and your `about_me.md` to the Claude API.
- **Easy to delete.** `resonance forget <handle>` deletes everything Resonance saved for that person.
- **It never sends messages.** It handles one person at a time, and you choose, edit and send the message yourself.

## Tests
```bash
pytest
```
The tests use a fake Social Fetch API, so they need no keys and spend no credits.

## License
[MIT](LICENSE)
