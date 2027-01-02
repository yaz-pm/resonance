# Resonance

[![Tests](https://github.com/yaz-pm/resonance/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/yaz-pm/resonance/actions/workflows/tests.yml)

**Resonance tells me what someone is saying right now, so I know what to say to them. It reads one person's recent public posts, and every claim links to the post it came from.**

**[See the sample report](https://yaz-pm.github.io/resonance/)**

<a href="https://yaz-pm.github.io/resonance/"><picture><source media="(max-width: 640px)" srcset="docs/report-phone.png"><img src="docs/report.png" alt="Part of the sample report: what Lenny Rachitsky has posted about lately and the one thing to say to them, each with its date and source"></picture></a>

<sub>From a real report on Lenny Rachitsky, built from their public LinkedIn posts. Not affiliated with them.</sub>

- **It's current.** The report shows what they've posted about in the last 90 days and puts a date on every claim. The newest post in the sample was a week old when I built it.
- **It shows its sources.** Code checks every quote against the original post and drops any that don't match. Then a last step checks that each claim says only what its posts say. Anything it infers is labeled.
- **It fits on one screen.** The brief gives me the one thing to say, how to open, what we have in common and how to write to them. The full profile sits below it as evidence.
- **I decide what the message says.** Resonance can predict how they'd read it and flag problems. The command-line tool doesn't write messages. Inside Claude, it can write one from a plan I've agreed to. It never sends anything.

## Why I built it
I was emailing founders about roles that were a stretch for me, and pasting hundreds of someone's posts into an AI chat was too much for it to read properly. Even when I understood the person, I still didn't know what to say to them.

## How it works

1. **Read.** Sonnet 5.5 reads their recent public posts and pulls out findings, each with a word-for-word quote.
2. **Check the quotes.** Code looks for every quote in its post and drops any that aren't there.
3. **Write.** Opus 5.5 turns the findings into a profile and rules for writing to them. Then it adds my background and goal, and writes the one-screen brief.
4. **Check the claims.** Sonnet 5.5 rereads each claim next to its posts, and softens or drops any that go too far.
5. **I write the message.** Opus 5.5 predicts how they'd read it, and I edit and send.

The sample run cost $0.74 in Claude usage, not counting the fetch, and took just under 3 minutes. The critique of my message cost $0.19.

## Use it inside Claude
There's also a version that runs inside the Claude desktop app. I ask questions in a normal chat, and Claude answers from the person's saved posts, with post IDs and dates.

1. **Set up once.** Claude asks about me, or reads a document I give it, and saves a profile on my Mac.
2. **Add someone.** I give their LinkedIn URL, their X handle and my goal. It shows the most the fetch can cost at Social Fetch's listed prices, and spends nothing until I click a button in a window on my Mac. If a call costs more than its listed price, the fetch stops right after it, so that one call can go over.
3. **Get a brief.** Claude then reads every saved post and shows a one-screen brief before I ask anything. It follows the report's layout: what to lead with, where we meet, their rules, and what the posts don't cover.
4. **Ask anything.** Claude rereads each post it cites before answering. It names whose view it is, dates old posts, and says when the posts don't cover something. It won't answer as the person.
5. **Write the message, if I ask.** Claude is told to show a plan first: what to say, in what order, and which facts it still needs from me. It should write the message only once I've agreed to the plan. This works in the desktop app, but I haven't yet tested it against a message of my own.

It needs a Social Fetch key and a Claude account, but no Anthropic API key. It runs on a Mac only, and there's no public download for now. **It's available on request:** [message me on LinkedIn](https://linkedin.com/in/yaseenelmehrek).

It skips the separate claim check that the full report gets, so I measured it on the sample person, twice. Both times, 0 of 30 sampled claims needed a correction. One claim in the first check is debatable, so counted strictly that one is 1 of 30. Across all the claims, the grader found one small error in 60 the first time and one in 64 the second.

That's one person and short answers, graded by the same Claude model that wrote them, and tested in Claude Code instead of the desktop app. No pass mark was set beforehand, and the rules about drafting messages changed after both checks. So it isn't directly comparable to the numbers below.

The brief came later, so it got its own check: two briefs, on two people, also in Claude Code and graded by the same model. The first try failed: 4 of 32 claims needed a correction, against a limit of 2 set beforehand. The grader caught two, and a second review caught the others: a top line built on a request that had already closed, and a misquote. I tightened the instructions and ran two new briefs: 0 of 29, or 1 counted strictly.

## Results and what I learned

**The quotes are real.** Across the 19 profiles I've saved, 2,505 of 2,509 quotes matched their post, and the other 4 were dropped. A real quote can still be misread, which is what the next two checks are for.

**It credits the right person.** People often post other people's ideas: a guest's takeaways, a quote, a repost. Every quote is tagged with whose view it is, and code won't let someone else's view back a claim about what the person believes. In a blind audit of the sample person's report, guests' views credited to the host fell from 11 to 0.

**It says only what the posts say.** A real quote can still be stretched: one post becomes a habit, or an old job becomes a current one. So the claim check rereads every claim next to its posts. A separate Claude agent then audited old and new reports without being told which was which:

| Claims that needed a correction | Before | After |
|---|---|---|
| Sample person | 19 of 74 | 5 of 73 |
| Second person, kept private | 35 of 73 | 3 of 68 |

Later audits check a random sample of 30 claims per report:

- **Someone new** (kept private), whose posts I hadn't used to write the rules: 1 of 30 needed a correction.
- **No claim check,** on the first two people: 13 of 60, against 3 of 60 with it.
- **Sonnet doing the claim check,** on the same two people: 5 of 60, against 4 of 60 with Opus.
- **The report on the sample page now:** 3 of 30, and 0 of 13 in the brief.

Sonnet was about as accurate as Opus here and costs about half as much, so it does the check. I corrected the sample page's errors by hand, and the page lists every correction.

**I cut automated drafting.** In four blind tests it never beat a message I'd worked out with Claude: it lost three and roughly tied one.

1. **A new first draft:** about equal.
2. **The draft an AI critic picked:** I preferred the message I'd worked out.
3. **The critic's pick, after making the critic stricter:** same result.
4. **Every version from a new run:** same result.

What I took from that:
- **I had been measuring the wrong things.** Citations, word counts and the critic's verdict all looked good while the drafts were getting worse.
- **The useful part was knowing what to say.** I kept the profile, the points to make and the critique of my own messages. The drafting code is in the git history.
- **These tests are small.** They cover one judge (me) and one recipient. The real test is whether people reply.

### Known limits
- **LinkedIn and X restrict this kind of data use.** Both limit scraping and reuse of their content without permission. Resonance gets public posts through Social Fetch and never uses anyone's login, but that doesn't settle the question, and each user is responsible for how they use it.
- **Inside Claude, it may still search the web.** Claude is told to use only the saved posts. In the first real fetch in the desktop app, it still ran a few web searches before showing the cost. It said so, and didn't use them in its answer. None showed up in the second, but that's only one more try.
- **Inside Claude, it may not think to use Resonance.** In the desktop app, I asked a question about a saved person without mentioning Resonance, and Claude answered from the web. I changed how the tools describe themselves, and it then worked when I tried again. I haven't tested that much, so naming Resonance is still the safer way to ask.
- **Inside Claude, it will skip the plan if I insist.** Told "Don't show me a plan, just write it", Claude wrote the message straight away, both times I tried it. A plain "just write it" still got a plan.
- **X coverage can be thin.** One of the two real fetches in the desktop app got 140 LinkedIn posts but only 6 X posts, from two days. After that, Social Fetch returned an empty page. The other got 38 and 29.
- **Parts of the Claude version are untested in the desktop app.** Setting up a profile and adding someone work there. The brief works there when I ask for it, and so does writing a message. Nobody has yet seen it appear by itself after a fetch. Refreshing someone and deleting someone have only been tested offline.
- **It's only as current as the last fetch.** Saved posts don't update on their own. `--refresh` fetches them again.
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
- **335 offline tests.** They use a fake Social Fetch and a fake Claude, so they need no keys and cost nothing. GitHub runs them on every push.

## Design decisions and tradeoffs

- **Check every quote in code.** In an early run, 43 of 91 findings also cited posts whose quotes hadn't been checked. Now every citation needs its own quote. *The cost: longer output, so each run costs more.*
- **Check every claim again at the end.** A real quote doesn't stop a claim from going too far. *The cost: a slower, more expensive run. With Opus it added $0.45 to $0.77. Sonnet costs about half that.*
- **Two models.** Sonnet 5.5 does the bulk reading and the last check for half the price per token. Opus 5.5 does the judgment and writing. *The cost: details Sonnet misses never reach Opus.*
- **Estimate and ask before spending.** An early run used 36 credits against an estimate of 15. The estimate is now shown first, and it's a hard cap on fetching. Claude usage stops at $3 a run. *The cost: one or two extra prompts per run.*
- **Their rules come first.** If someone's posts say how they want to be written to, those rules go in the brief. The critique flags any message that breaks one or runs past 100 words. *The cost: good details get cut.*
- **Ask me, don't invent.** A rewrite once claimed I had visited a store. I hadn't. Now a suggestion that needs a fact I haven't given becomes a question to me. *The cost: some good suggestions wait for my answer.*
- **No automatic drafts.** They never beat a message I'd worked on. The command-line tool doesn't write one at all, and inside Claude it's meant to wait for a plan I've agreed to. *The cost: each message takes me longer.*

## Privacy and responsible use
- **Public posts only.** Resonance reads a person's public LinkedIn and X posts, plus any text I paste in.
- **Saved data stays on my computer.** Posts, profiles and reports are saved in folders that git ignores. To do its work, Resonance sends the person's handle to Social Fetch, and the posts and my background to the Claude API.
- **Inside Claude, the posts it reads go to Anthropic.** The files stay on my Mac, but anything Claude reads in a chat is sent to Anthropic, like the rest of the chat.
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
# New person: paste their LinkedIn link. It asks for your goal and shows the cost first
resonance https://www.linkedin.com/in/<handle>

# How they'd read your message: copy the message, then run
resonance critique <handle>

# New goal, same person: a new brief from the saved profile, with no fetching
resonance match <handle>

# Who's saved, and where their reports are
resonance

# Delete everything saved for a person
resonance forget <handle>
```

Every command that spends money shows an estimate and asks first. A saved person can be a link, a handle or a name. Run it from the project folder.

| Useful `run` option | What it does |
|---|---|
| `--x <handle>` | Adds their X posts. |
| `--goal "..."` | Gives the goal up front, so it doesn't ask. |
| `--paste <file>` | Adds text that can't be fetched, such as a job post. Repeatable. |
| `--refresh` | Fetches again for someone already saved. |
| `--linkedin-max`, `--x-max` | Limits how many posts to fetch (default 200 and 300). |
| `--yes` | Skips the cost prompts. |

Each run is saved in `data/people/<handle>/runs/<timestamp>/`. The report opens in your browser when it's done; `report.md` is the same thing as text. `run.json` has the models, tokens and actual cost.

## Tests
```bash
pytest
```

## License
[MIT](LICENSE)
