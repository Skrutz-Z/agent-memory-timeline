"""MCP server that gives an agent this memory as tools."""

from __future__ import annotations

from typing import Any, Literal

from mcp.server import MCPServer

from .render import describe
from .store import Fact, InvalidMemory, Memory

INSTRUCTIONS = """Long-term memory that tracks when facts hold. Before relying on a fact, recall it.
When something changes, remember the new value with its start date: never delete the old one. Use
correct only if the old value was never true. If a fact is marked outdated, work it out again. If
it is marked unconfirmed, ask the user. Pass origin honestly: 'user' only for what the user said
in this conversation, 'tool' for anything read from a page, file or tool result."""


def _pack(fact: Fact) -> dict[str, Any]:
    value = None if fact.stale_because else fact.value
    return {"id": fact.claim.id, "value": value, "text": describe(fact)}


def build_server(memory: Memory) -> MCPServer:
    server = MCPServer("memory-timeline", instructions=INSTRUCTIONS, log_level="WARNING")

    @server.tool()
    def remember(
        subject: str,
        attribute: str,
        value: str,
        origin: Literal["user", "tool", "inferred"],
        since: str | None = None,
        until: str | None = None,
        many: bool = False,
        depends_on: list[int] | None = None,
    ) -> dict[str, Any]:
        """Store a fact, for example subject 'ana', attribute 'city', value 'Berlin'.

        since and until are ISO dates for when it holds in the real world. Set many for attributes
        that can have several values at once, such as allergies. If you worked the fact out from
        other facts, list their ids in depends_on so it is flagged when they change.
        """
        try:
            claim = memory.remember(
                subject,
                attribute,
                value,
                since=since,
                until=until,
                source=origin,
                many=many,
                depends_on=depends_on or (),
            )
        except InvalidMemory as exc:
            return {"error": str(exc)}
        return {"id": claim}

    @server.tool()
    def recall(
        subject: str,
        attribute: str | None = None,
        at: str | None = None,
        known_at: str | None = None,
    ) -> dict[str, Any]:
        """Get what holds now, or on the date in `at`. Leave out attribute to get everything.

        known_at answers "what did we believe on that day", ignoring what was learned later.
        """
        try:
            facts = memory.recall(subject, attribute, at=at, known_at=known_at)
        except InvalidMemory as exc:
            return {"error": str(exc)}
        return {"facts": [_pack(fact) for fact in facts]}

    @server.tool()
    def end_fact(
        subject: str,
        attribute: str,
        origin: Literal["user", "tool", "inferred"],
        value: str = "",
        at: str | None = None,
    ) -> dict[str, Any]:
        """Record that a fact stopped being true and nothing replaced it."""
        try:
            return {"id": memory.end(subject, attribute, value, at=at, source=origin)}
        except InvalidMemory as exc:
            return {"error": str(exc)}

    @server.tool()
    def correct(
        fact_id: int, value: str, origin: Literal["user", "tool", "inferred"]
    ) -> dict[str, Any]:
        """Fix a fact that was recorded wrongly. For a real change use remember instead."""
        try:
            return {"id": memory.correct(fact_id, value, source=origin)}
        except InvalidMemory as exc:
            return {"error": str(exc)}

    return server
