# Fictional sample: Odette Marlowe, founder of Pantry Relay

**Odette Marlowe and Pantry Relay are made up.** Claude wrote all 40 posts for this sample. Any resemblance to a real person or company is a coincidence.

The posts go through the same pipeline as real ones: the same prompts, models, citation checker and critic. Only the fetching is skipped, because the posts are pasted in.

## Run it yourself
```bash
args=(); for f in examples/fictional-founder/posts/*.md; do args+=(--paste "$f"); done
resonance run "${args[@]}" --name odette-marlowe --person-name "Odette Marlowe" \
  --goal "Ask for a 15-minute call about the first business operations role at Pantry Relay"
```
