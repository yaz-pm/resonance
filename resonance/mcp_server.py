"""The local server behind the Claude desktop extension (YAS-31). It talks to the Claude app over stdin and
stdout and opens no port. The only place it ever connects to is Social Fetch.

Run by the app. To try it by hand: RESONANCE_DATA_DIR=data python -m resonance.mcp_server
"""

from __future__ import annotations

import functools
import logging

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from . import config
from .assistant import RULES, SHORT_RULES, Assistant, Problem, default_root, with_rules

# The desktop app may load a tool only when a search finds it, so these words come first (YAS-35).
ASKS = ("Use this for any question about a person, before any web search, even if the user doesn't mention Resonance: what they "
        "think, care about or look for when they hire, how to reach them, or a message to them. ")
READS = ToolAnnotations(read_only_hint=True, open_world_hint=False)


def build(assistant: Assistant, instructions: str = RULES) -> MCPServer:
    server = MCPServer("resonance", title="Resonance", instructions=instructions, log_level="WARNING")

    def tool(description: str, annotations: ToolAnnotations):
        def wrap(fn):
            @functools.wraps(fn)
            def safe(*args, **kwargs):
                try:
                    return fn(*args, **kwargs)
                except Problem as e:
                    return f"Couldn't do that. {e}"
            return server.tool(description=description, annotations=annotations, structured_output=False)(safe)
        return wrap

    @tool("The user's own profile: who they are, what they've done and what they want.", READS)
    def get_my_profile() -> str:
        return with_rules(assistant.get_my_profile())

    @tool("Save the user's own profile. Show them the full text and get a yes first. It replaces the saved one.",
          ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False))
    def set_my_profile(text: str) -> str:
        return assistant.set_my_profile(text)

    @tool(ASKS + "Lists everyone saved, with how many posts, their dates, the last fetch and the user's goal. Start here, then "
          "call catch_up for the person. If they aren't saved, say so and ask if the user wants to add them.", READS)
    def list_people() -> str:
        return with_rules(assistant.list_people())

    @tool("Start here when the user asks to research someone new or refresh someone. Says the most it could cost to fetch their "
          "public posts. Spends nothing. Needs their LinkedIn URL and "
          "their X handle, both from the user: never look up or guess the X handle. For a refresh, leave the goal empty to keep "
          "the saved one. Tell the user the cost and wait for a clear yes before calling confirm_fetch. Then stop: don't "
          "research the person on the web instead or meanwhile, and don't draft a message yet.",
          ToolAnnotations(read_only_hint=True, open_world_hint=True))
    def estimate_fetch(linkedin_url: str, x_handle: str, goal: str = "") -> str:
        return with_rules(assistant.estimate_fetch(linkedin_url, x_handle, goal))

    @tool("Spends Social Fetch credits: fetches and saves the posts from an estimate. Call it only after the user has seen the "
          "cost and said yes. It opens a window on their computer, and nothing is spent until they click Spend.",
          ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True))
    def confirm_fetch(estimate_id: str) -> str:
        return with_rules(assistant.confirm_fetch(estimate_id))

    @tool(ASKS + "Returns everything saved about a person: the user's profile and goal, then every post in full, in parts. Call it straight after "
          "a fetch, and before your first answer about someone in a chat, without asking. Read every part before you answer. The "
          "last one has the outline for the brief. " + SHORT_RULES, READS)
    def catch_up(person: str, part: int = 1) -> str:
        return with_rules(assistant.catch_up(person, part))

    @tool("Search a saved person's posts, newest first. Call catch_up first: this is for finding a post again. "
          "Leave words empty for the newest posts. Dates look like 2026-11-03. "
          "Try several wordings before saying the posts don't cover something. Long posts are cut, so open the ones you'll cite "
          "with get_posts. " + SHORT_RULES, READS)
    def search_posts(person: str, words: str = "", since: str = "", until: str = "", include_reposts: bool = True,
                     limit: int = 10, skip: int = 0) -> str:
        return assistant.search_posts(person, words, since, until, include_reposts, limit, skip)

    @tool("The full text of up to 20 posts by ID, with date, platform and whose words they are. Before every answer, reread "
          "each post you cite here: the claim mustn't go further than the post, must say when if the post is old, and must name "
          "whose view it is if it isn't the person's own.", READS)
    def get_posts(person: str, ids: list[str]) -> str:
        return assistant.get_posts(person, ids)

    @tool("Check that a quote is word for word in a post. Use it on every quote before you show it.", READS)
    def check_quote(person: str, post_id: str, quote: str) -> str:
        return assistant.check_quote(person, post_id, quote)

    @tool("Delete everything saved about a person. Ask the user first. It opens a window on their computer, and nothing is "
          "deleted until they click Delete.",
          ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False))
    def forget_person(person: str) -> str:
        return assistant.forget_person(person)

    return server


def main() -> None:
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its request lines would put names in the app's logs
    key = config.socialfetch_key()
    build(Assistant(default_root(), key if key and "${" not in key else None)).run()


if __name__ == "__main__":
    main()
