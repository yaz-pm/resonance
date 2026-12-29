# Is Resonance better than asking Claude to research someone?

Written before anything was run. The sections above "Results" don't change afterwards.

## What's compared
| | Resonance | Plain Claude |
|---|---|---|
| Model | Sonnet 5.5 reads and checks, Opus 5.5 writes | Opus 5.5, high effort |
| What it reads | 93 saved LinkedIn posts, September to December 2026 | The web: up to 15 searches and 12 opened pages |
| What it's given | The same goal, the same description of me | The same goal, the same description of me, their public profile links |
| What it writes | The one-screen brief and the profile | The same sections, with the same word limits |

- **Person:** Lenny Rachitsky, the public sample.
- **Resonance's side** is the published sample's run exactly as the tool wrote it (2026-12-28), before any correction by hand.
- **Plain Claude's side** is one run. I use the first one that finishes, with no second try for a better or worse one. A run that fails for a technical reason (an API error or a broken output format) is run again, and the results say so.
- **Its prompts** are in [scripts/baseline_prompts/](../scripts/baseline_prompts/). They ask for the same things Resonance's prompts do: the person's own words first, recent posts first, whose view it is, dates, no overstating.
- **It can open pages as well as search,** because the Claude apps can. My description is added after the research, with the tools off, so nothing about me goes into a search.

## How it's scored
One blind audit by a separate Claude agent. It gets every claim about the person from both briefs and both profiles, shuffled into one list, and isn't told that they come from two tools. It checks each claim against its sources: the saved posts, and the web pages. Resonance's guesses about the person's day and the predicted reaction are left out, because plain Claude isn't asked for them.

For each claim it records:
- **Verdict:** right, overstated, credited to the wrong person, wrong, or not supported by its sources. "Can't check" if no source will open.
- **Specific:** has a name, number, date, quote, or named project or event that isn't true of most people in their field.
- **Recent:** rests on something from the 90 days up to 2026-12-28.
- **Usable:** right, specific, and something I could mention or act on in a message for this goal.
- **Same fact:** which claims state the same fact, so a repeated fact counts once for each tool.

I check every claim marked wrong or credited to the wrong person against its source myself. If I disagree, the results say so.

## What counts as a win
| Measure | Winner |
|---|---|
| Specific facts, recent facts, usable facts (different facts that are right) | At least 20% more |
| Claims that need a correction (share of the claims that could be checked) | At least 5 points lower |
| Claims credited to the wrong person or wrong (count) | Lower, by at least 2 |
| Cost and time (Resonance's include the fetch) | At least 20% lower |

Anything closer is a tie.

**Overall, a tool wins if it wins on usable facts and doesn't lose on claims that need a correction.** Otherwise there's no overall winner. Each measure is reported either way.

## Known weak spots, before running
- One person, one run each, one auditor, and the auditor is also Claude.
- Lenny is a hard test for Resonance in one way: he's well known, so the web has a lot on him. It's an easy one in another: I built and fixed Resonance's checks on his posts.
- 24 of his posts were left out by hand before Resonance read them, mostly jokes, reposts and off-topic posts.
- The auditor may guess that there are two tools, because one cites posts and the other cites web pages.
- Counting facts favors a longer report. So the results also give each count as a share of that tool's claims.

## Budget
$3 in total. The script starts no new request past $2.50.

## Results
Not run yet.
