"""Record a real run on the fictional founder, then make the README's GIF from the recording.

    python scripts/record_demo.py record demo.cast     # a real, paid run: you answer the cost prompt yourself
    python scripts/record_demo.py trim demo.cast short.cast    # free: speeds up the waiting
    agg --font-size 15 short.cast docs/demo.gif        # free: https://github.com/asciinema/agg

`record` works like the normal command and needs your .env and about_me.md. The recording is an
asciinema file, so you can redo the GIF without paying for another run.
"""

from __future__ import annotations

import json
import os
import pty
import struct
import sys
import termios
import time
from fcntl import ioctl
from pathlib import Path

COLS, ROWS = 112, 30
POSTS = sorted(Path("examples/fictional-founder/posts").glob("*.md"))
GOAL = "Ask for a 15-minute call about the first business operations role at Pantry Relay"
COMMAND = ["resonance", "run", *(a for p in POSTS for a in ("--paste", str(p))),
           "--name", "odette-marlowe", "--person-name", "Odette Marlowe", "--goal", GOAL]
SHOWN = (f'$ resonance run "${{posts[@]}}" --name odette-marlowe --person-name "Odette Marlowe" \\\r\n'
         f'    --goal "{GOAL}"\r\n')  # posts holds a --paste for each file, as in the sample's README
READ_ESTIMATE, RUNNING, LAST_FRAME = 4.0, 14.0, 7.0  # seconds each part gets in the GIF


def record(out: Path, command: list[str] = COMMAND) -> int:
    """Run the command in a terminal of a fixed size, passing your keys through, and save what it prints."""
    events: list[list] = [[0.0, "o", SHOWN]]
    started = time.monotonic()
    pid, fd = pty.fork()
    if pid == 0:
        os.environ.update(TERM="xterm-256color", COLUMNS=str(COLS), LINES=str(ROWS))
        os.execvp(command[0], command)
    ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))

    import codecs
    import select
    decode = codecs.getincrementaldecoder("utf-8")("replace").decode
    inputs = [fd, sys.stdin.fileno()]
    while True:
        ready, _, _ = select.select(inputs, [], [])
        if fd in ready:
            try:
                data = os.read(fd, 65536)
            except OSError:  # the command has finished (Linux reports it this way)
                data = b""
            if not data:
                break
            os.write(sys.stdout.fileno(), data)
            events.append([round(time.monotonic() - started, 3), "o", decode(data)])
        elif len(inputs) > 1:
            keys = os.read(inputs[1], 1024)
            if keys:
                os.write(fd, keys)
            else:
                inputs.pop()
    save(out, events)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


def save(out: Path, events: list[list]) -> None:
    lines = [{"version": 2, "width": COLS, "height": ROWS}, *events]
    out.write_text("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines), encoding="utf-8")


def trim(events: list[list]) -> list[list]:
    """Same output in the same order, with the waiting squeezed: a pause on the estimate, then the
    whole run in RUNNING seconds, then a pause on the result."""
    asked = next((i for i, e in enumerate(events) if "Go ahead?" in e[2]), None)
    if asked is None or asked + 1 >= len(events):
        raise SystemExit("The recording has no answered cost prompt.")
    begin, end = events[asked + 1][0], events[-1][0]
    scale = min(1.0, RUNNING / max(end - begin, 0.001))
    out = [[0.0, *events[0][1:]]]
    out += [[1.5, *e[1:]] for e in events[1:asked + 1]]
    out += [[round(1.5 + READ_ESTIMATE + (e[0] - begin) * scale, 3), *e[1:]] for e in events[asked + 1:]]
    return out + [[round(out[-1][0] + LAST_FRAME, 3), "o", ""]]


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "record":
        sys.exit(record(Path(sys.argv[2])))
    if len(sys.argv) == 4 and sys.argv[1] == "trim":
        rows = [json.loads(line) for line in Path(sys.argv[2]).read_text(encoding="utf-8").splitlines()]
        save(Path(sys.argv[3]), trim(rows[1:]))
        sys.exit(0)
    sys.exit(__doc__)
