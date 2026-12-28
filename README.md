# Resonance

**Resonance reads one person's public posts, works out what they care about, and drafts a first message to them. Every claim in the profile links back to a real post.**

![Resonance reading 40 posts by a made-up founder: the cost estimate, each step, and the actual cost](docs/demo.gif)

<sub>A real run on a made-up founder. The waiting is sped up.</sub>

**[See sample reports](https://yaz-pm.github.io/resonance/)** · **[Placeholder: watch the 2-minute video]**

- **It shows its sources.** Code checks every quote against the original post and drops the ones that don't match.
- **It argues with itself.** A second pass reads the drafts as the recipient would, then rewrites the strongest one.
- **It doesn't send anything.** I choose, edit and send every message myself.

## Why I built it
I was emailing founders about roles that were a stretch for me, and pasting hundreds of someone's posts into an AI chat was too much for it to read properly. Even when I understood the person, I still didn't know what to say to them.

## How it works

```mermaid
flowchart TD
    A["Public posts"] -->|Sonnet 5.5 reads in chunks| B["Findings with quotes"]
    B --> C["Citation checker (code)"]
    C -->|quote not in the post| D["Dropped"]
    C -->|quote is real| E["Cited profile and<br/>their rules for messages"]
    F["My background<br/>and goal"] --> G["3 drafts,<br/>100 words max"]
    E -->|Opus 5.5 writes| G
    G -->|critic reads as the recipient| H["Up to 2 rewrites"]
    H --> I["I pick, edit and send"]
```

The result is one report with the profile, the match, the drafts, the critique, the sources and the citation check. A full run has cost me $0.52 to $1.66 in Claude usage and taken 3 to 8 minutes, not counting the fetch.

## Results and what I learned

**The citations hold up.** Across every profile saved so far, 2,237 of 2,241 quotes matched their post, and the other 4 were dropped. This proves the quotes are real. It doesn't prove each claim reads the quote fairly, so I still check by hand. In one sample, that caught a podcast guest's opinion credited to the host. The sample page lists every correction.

**The drafts are good, but not yet the best I can get.** My benchmark is a message I worked out with Claude in one guided session, by merging the best parts of two drafts and trimming the result. I compared it with the automated versions without knowing which was which:

| Blind test | Compared with the benchmark | What I preferred |
|---|---|---|
| 1 | A new first draft | About equal |
| 2 | The critic's pick | The benchmark |
| 3 | The critic's pick, after making the critic stricter | The benchmark |
| 4 | Every version from a new run | The benchmark |

What I took from that:
- **I had been measuring the wrong things.** Citations, word counts and the critic's verdict all looked good while the drafts were getting worse. Now a change to the drafts has to face the benchmark in a blind test.
- **The critic is a useful editor and a poor judge.** Its picks lost both tests, so I took that decision away from it. It still flags problems and rewrites, but I choose the version.
- **These tests are small.** They cover one judge (me) and one recipient. The real test is whether people reply.

## How it was built
I wrote the specs with Claude and made the product decisions. Claude Code wrote the code.

- **Specs first.** The [project spec](plans/project_spec.md), [V2 spec](plans/feature_spec_v2.md) and [critic design](plans/design_persona_critic.md) say what to build and how to prove it works.
- **One issue, one pull request.** The work is tracked in Linear, and commits carry the issue key (YAS-5 onward). Pull requests from before this repo went public aren't visible here.
- **Clear limits for the AI.** [CLAUDE.md](CLAUDE.md) says what Claude must ask me about first: changing models, spending money outside the normal flow, changing how data is stored, or changing how citations work.
- **My review where it counts.** I judged the drafts and made the open decisions. During the first build, Claude could merge its own pull request only if the tests passed and nothing was waiting on me.
- **168 offline tests.** They use a fake Social Fetch and a fake Claude, so they need no keys and cost nothing.

## Design decisions and tradeoffs

| Decision | Why | What it costs |
|---|---|---|
| **Check every quote in code** | In an early run, 43 of 91 findings also cited posts whose quotes hadn't been checked. Now every citation needs its own quote. | Longer output, so each run costs more. |
| **Two models** | Sonnet 5.5 does the bulk reading for half the price per token. Opus 5.5 does the judgment and writing. | Details Sonnet misses never reach Opus. |
| **Estimate and ask before spending** | An early run used 36 credits against an estimate of 15. The estimate is now shown first, and it's a hard cap on fetching. Claude usage stops at $3 a run. | One or two extra prompts per run. |
| **100 words at most** | Busy people skim. If someone's posts ask for even shorter messages, the limit drops. Rewrites that are still too long after a trim are thrown out. | Good details get cut. |
| **Ask me, don't invent** | A rewrite once claimed I had visited a store. I hadn't. Now a suggestion that needs a fact I haven't given becomes a question to me. | Some good suggestions wait for my answer. |
| **I pick the version** | The critic's picks lost two blind tests. | It isn't fully automatic, on purpose. |

## Privacy and responsible use
- **Public posts only.** Resonance reads a person's public LinkedIn and X posts, plus any text I paste in.
- **Saved data stays on my computer.** Posts, profiles and drafts are saved in folders that git ignores. To do its work, Resonance sends the person's handle to Social Fetch, and the posts and my background to the Claude API.
- **Easy to delete.** `resonance forget <handle>` deletes everything Resonance saved for that person.
- **One person at a time, and no sending.** There is no bulk mode. It's for writing one careful message, not for spam.
- **No profiles of people I contact.** I don't publish them, and the founder I tested on isn't named in this repo.

## What's next
1. **Track replies.** Whether people write back matters more than any blind test.
2. **Test on more people, with more judges.** One recipient and one judge isn't enough to trust.

---

## Setup
You need Python 3.11+, a [Social Fetch](https://www.socialfetch.dev) key and an [Anthropic API](https://platform.claude.com) key.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env                 # add your two API keys
cp about_me.example.md about_me.md   # add your background
```

## Commands
```bash
# Full run: fetch, profile, match, drafts and critique
resonance run --linkedin <handle> --x <handle> --goal "I'd like 15 minutes to ask about your operations role"

# New goal, same person: reuses the saved profile, with no fetching
resonance draft <handle> --goal "..."

# Have the critic read a message you wrote yourself
resonance critique <handle> --draft my_edit.md

# Delete everything saved for a person
resonance forget <handle>
```

Every command that spends money shows an estimate and asks first.

| Useful `run` option | What it does |
|---|---|
| `--paste <file>` | Adds text that can't be fetched, such as a job post. Repeatable. |
| `--refresh` | Fetches again for someone already saved. |
| `--linkedin-max`, `--x-max` | Limits how many posts to fetch (default 200 and 300). |
| `--no-critic` | Skips the critic and rewrites. Also works with `draft`. |
| `--yes` | Skips the cost prompts. |

Each run is saved in `data/people/<handle>/runs/<timestamp>/`. Open `report.md` first. `run.json` has the models, tokens and actual cost.

## Tests
```bash
pytest
```

## License
[MIT](LICENSE)
