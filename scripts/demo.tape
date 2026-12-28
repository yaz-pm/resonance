# Records docs/demo.gif from a real run on the fictional founder.
#
#   brew install vhs
#   vhs scripts/demo.tape
#
# This makes real Claude calls: about $1.07 by Resonance's own estimate (at most $8.38). It types
# "y" at the cost prompt for you, so only run it when you're happy to spend that. It needs your .env
# and about_me.md. The waiting is sped up in the GIF.

Output docs/demo.gif
Require resonance
Set Shell bash
Set FontSize 17
Set Width 1180
Set Height 700
Set Padding 22
Set Framerate 12
Set PlaybackSpeed 6
Set TypingSpeed 180ms
Set Theme "GitHub Dark"

Hide
Type "export PS1='$ ' && posts=() && for f in examples/fictional-founder/posts/*.md; do posts+=(--paste $f); done && clear"
Enter
Sleep 2s
Show

Type 'resonance run "${posts[@]}" --name odette-marlowe --person-name "Odette Marlowe" \'
Enter
Type '  --goal "Ask for a 15-minute call about the first business operations role at Pantry Relay"'
Sleep 3s
Enter
Wait+Screen@60s /Go ahead/
Sleep 24s
Type "y"
Sleep 2s
Enter
Wait+Screen@15m /Run saved in/
Sleep 30s
