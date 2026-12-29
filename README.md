# Resonance

[![Tests](https://github.com/yaz-pm/resonance/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/yaz-pm/resonance/actions/workflows/tests.yml)

**Resonance reads one person's public posts, works out what they care about, and tells me what to lead with when I write to them. Every claim about the person links back to a real post.**

[![A sample report: one sentence to say first, then what to lead with, the bridge between the person and the writer, and the person's rules](docs/report.png)](https://yaz-pm.github.io/resonance/)

<sub>A real report on Lenny Rachitsky, built from his public LinkedIn posts. Not affiliated with him. Each number opens the post behind the claim.</sub>

**[See the sample report](https://yaz-pm.github.io/resonance/)**

- **It shows its sources.** Code checks every quote against the original post and drops the ones that don't match.
- **It says what to lead with.** The report opens with a one-screen brief: the one thing to say, how to open, the bridge between us, the person's rules for messages, and what they've posted lately. The full profile sits below it as evidence.
- **I write the message.** Resonance can predict how they'd read my message and flag problems, but it doesn't write or send anything.

## Why I built it
I was emailing founders about roles that were a stretch for me, and pasting hundreds of someone's posts into an AI chat was too much for it to read properly. Even when I understood the person, I still didn't know what to say to them.

## How it works

```mermaid
flowchart TD
    A["Public posts"] -->|Sonnet 5.5 reads in chunks| B["Findings with quotes"]
    B --> C["Citation checker (code)"]
    C -->|quote not in the post| D["Dropped"]
    C -->|quote is real| E["Cited profile and<br/>their rules for messages"]
    F["My background<br/>and goal"] --> G["Talking points"]
    E -->|Opus 5.5 writes, Sonnet 5.5 checks<br/>each claim against its posts| G
    G --> H["I write the message"]
    H -->|Opus 5.5 predicts how they'd read it| I["Critique"]
    I --> J["I edit and send"]
```

The result is one report with the brief, the profile, the sources and the citation check. The sample run cost $0.74 in Claude usage, not counting the fetch, and took just under 3 minutes. A critique of my message cost $0.19.

## Results and what I learned

**The citations hold up.** Across every profile saved so far, 2,178 of 2,182 quotes matched their post, and the other 4 were dropped. This proves the quotes are real. It doesn't prove each claim reads the quote fairly, so I still check by hand. The page lists every correction.

**It credits the right person.** People often post other people's ideas: a guest's takeaways, a quote, a repost. Every quote is tagged with whose view it is, and code won't let someone else's view back a claim about what the person believes. In a blind audit of the sample report, guests' views credited to the host fell from 11 to 0, and corrections needed fell from 24 to 13.

**It says only what the posts say.** Real quotes can still be stretched: one post becomes a habit, or an old job becomes a current one. So a last step rereads every claim next to its posts and softens or drops the ones that go too far. A separate Claude agent then checked old and new reports without being told which was which:

| Claims that needed a correction | Before | After |
|---|---|---|
| Sample person | 19 of 74 | 5 of 73 |
| Second person, kept private | 35 of 73 | 3 of 68 |

Those two audits covered every claim. Later ones check a random sample of 30 claims per report:

- **Someone new:** I wrote the rules after seeing mistakes in the first two people's reports, so I tried a third person, also kept private. 1 of 30 claims needed a correction.
- **Without the last step:** I reran the first two people with the same rules but no last step. 13 of 60 claims needed a correction, against 3 of 60 with it, so I kept it.
- **A cheaper checker:** Opus did the check in all the tests above. Sonnet was about as accurate on a sample of 60: 5 claims needed a correction, against 4 with Opus. It costs about half as much, so it does the check now.

The report on the sample page is newer than these tests. In its audit, all 13 claims in the brief held up, and 3 of 30 sampled from the rest needed a small correction. I made those by hand, and the page lists them.

**I cut automated drafting.** In four blind tests it never beat a message I'd worked out with Claude: it lost three and roughly tied one.

| Blind test | What I compared with that message | What I preferred |
|---|---|---|
| 1 | A new first draft | About equal |
| 2 | The draft an AI critic picked | The message I'd worked out |
| 3 | The critic's pick, after making the critic stricter | The message I'd worked out |
| 4 | Every version from a new run | The message I'd worked out |

What I took from that:
- **I had been measuring the wrong things.** Citations, word counts and the critic's verdict all looked good while the drafts were getting worse.
- **The useful part was knowing what to say.** I kept the profile, the talking points and the critique of my own messages. The drafting code is in the git history.
- **These tests are small.** They cover one judge (me) and one recipient. The real test is whether people reply.

### Known limits
- **Some claims still go too far.** The audits found a few small ones in most reports, so I check anything I plan to use against its post.
- **The brief can pull in two directions.** I had a Claude agent write a message from the sample's first screen alone. It got a usable draft, but called the screen only partly enough: the top sentence and the lead told different stories, and one bridge point was no help. I corrected the top sentence on the sample page by hand, but the tool can still do this.
- **It can suggest something that's over.** Critiques keep suggesting I pitch a project whose call for entries has closed. A deadline check catches some of these, not all, so I removed them from the sample by hand.
- **It can miss whose idea it is.** When someone passes on another person's idea in their own words, it may be credited to them. This happened with 3 quotes on the second person. The third person's posts had no case like it, so it's still untested.
- **The auditor is also Claude,** and samples of 30 are small.

## How it was built
I wrote the specs with Claude and made the product decisions. Claude Code wrote the code.

- **Specs first.** The [project spec](plans/project_spec.md), [V2 spec](plans/feature_spec_v2.md) and [critic design](plans/design_persona_critic.md) say what to build and how to prove it works.
- **One issue, one pull request.** The work is tracked in Linear, and commits carry the issue key (YAS-5 onward). Pull requests from before this repo went public aren't visible here.
- **Clear limits for the AI.** [CLAUDE.md](CLAUDE.md) says what Claude must ask me about first: changing models, spending money outside the normal flow, changing how data is stored, or changing how citations work.
- **My review where it counts.** I judged the output and made the open decisions. During the first build, Claude could merge its own pull request only if the tests passed and nothing was waiting on me.
- **221 offline tests.** They use a fake Social Fetch and a fake Claude, so they need no keys and cost nothing. GitHub runs them on every push.

## Design decisions and tradeoffs

| Decision | Why | What it costs |
|---|---|---|
| **Check every quote in code** | In an early run, 43 of 91 findings also cited posts whose quotes hadn't been checked. Now every citation needs its own quote. | Longer output, so each run costs more. |
| **Check every claim again at the end** | A real quote doesn't stop a claim from going too far. | A slower, more expensive run. With Opus it added $0.45 to $0.77. Sonnet costs about half that. |
| **Two models** | Sonnet 5.5 does the bulk reading and the last check for half the price per token. Opus 5.5 does the judgment and writing. | Details Sonnet misses never reach Opus. |
| **Estimate and ask before spending** | An early run used 36 credits against an estimate of 15. The estimate is now shown first, and it's a hard cap on fetching. Claude usage stops at $3 a run. | One or two extra prompts per run. |
| **Their rules come first** | If someone's posts say how they want to be written to, those rules go in the talking points. The critique flags any message that breaks one or runs past 100 words. | Good details get cut. |
| **Ask me, don't invent** | A rewrite once claimed I had visited a store. I hadn't. Now a suggestion that needs a fact I haven't given becomes a question to me. | Some good suggestions wait for my answer. |
| **I write the message** | Automated drafts never beat one I'd worked on. | Each message takes me longer. |

## Privacy and responsible use
- **Public posts only.** Resonance reads a person's public LinkedIn and X posts, plus any text I paste in.
- **Saved data stays on my computer.** Posts, profiles and reports are saved in folders that git ignores. To do its work, Resonance sends the person's handle to Social Fetch, and the posts and my background to the Claude API.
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
# Full run: fetch, profile and talking points
resonance run --linkedin <handle> --x <handle> --goal "I'd like 15 minutes to ask about your operations role"

# New goal, same person: new talking points from the saved profile, with no fetching
resonance match <handle> --goal "..."

# Predict how they'd read a message you wrote
resonance critique <handle> --draft my_message.md

# Delete everything saved for a person
resonance forget <handle>
```

Every command that spends money shows an estimate and asks first.

| Useful `run` option | What it does |
|---|---|
| `--paste <file>` | Adds text that can't be fetched, such as a job post. Repeatable. |
| `--refresh` | Fetches again for someone already saved. |
| `--linkedin-max`, `--x-max` | Limits how many posts to fetch (default 200 and 300). |
| `--yes` | Skips the cost prompts. |

Each run is saved in `data/people/<handle>/runs/<timestamp>/`. Open `report.md` first. `run.json` has the models, tokens and actual cost.

## Tests
```bash
pytest
```

## License
[MIT](LICENSE)
