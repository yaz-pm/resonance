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

After the sources are saved, `run` splits them into chunks, shows the estimated model cost and asks before going on (`--yes` skips the question). Claude Sonnet 5.5 extracts cited findings from each chunk, and a citation checker sets aside any finding whose source ID or quote doesn't hold up. Findings are saved to `data/people/<slug>/findings/chunk_NN.json`. Use `--chunk-tokens` to change the chunk size (default 20,000).

The profile, match and drafts step comes next (YAS-8).

## Tests
```bash
pytest
```
The tests use a fake Social Fetch API, so they need no keys and spend no credits.
