"""Nicer output for a real terminal: tables, a spinner and a progress bar.

Only the look changes. When output is piped or captured (scripts, tests), `fancy()` is False
and the commands print the same plain lines as before. Prompts stay in cli.py either way.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Callable, Iterator

import typer
from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Table
from rich.text import Text


def console() -> Console:
    """Made on each use, so it follows whatever stdout is at the time."""
    return Console(highlight=False)


def fancy() -> bool:
    return console().is_terminal


def table(title: str, columns: list[str], rows: list[list[str]], total: list[str] | None = None) -> None:
    """A table whose first column is text and whose other columns are right-aligned figures,
    except a column named "What", which is text too. Cells are never read as rich markup."""
    t = Table(title=Text(title, style="bold"), title_justify="left", header_style="bold cyan", show_footer=bool(total))
    for i, name in enumerate(columns):
        text = i == 0 or name == "What"
        t.add_column(name, justify="left" if text else "right", overflow="fold",
                     footer=Text(total[i], style="bold") if total else "")
    for row in rows:
        t.add_row(*(Text(cell) for cell in row))
    out = console()
    out.print()
    out.print(t)


class Work:
    failed = False


@contextmanager
def working(message: str) -> Iterator[Work]:
    """Show that a step is running: a spinner in a terminal, the plain line otherwise.
    Set `failed` on what it yields to end with a cross instead of a tick."""
    work = Work()
    if not fancy():
        typer.echo(message)
        yield work
        return
    with console().status(Text(message)):
        yield work
    mark = Text("✗ ", style="red") if work.failed else Text("✓ ", style="green")
    console().print(mark + Text(message.rstrip("."), style=""))


@contextmanager
def chunk_progress(total: int) -> Iterator[Callable[[], None]]:
    """A progress bar over the chunks. Yields a function to call as each one finishes."""
    if not fancy():
        yield lambda: None
        return
    bar = Progress(SpinnerColumn(), TextColumn("Reading posts"), BarColumn(), MofNCompleteColumn(),
                   TextColumn("batches"), TimeElapsedColumn(), console=console())
    with bar:
        task = bar.add_task("", total=total)
        yield lambda: bar.advance(task)
