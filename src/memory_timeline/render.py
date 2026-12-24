"""Turn facts into text for a prompt, including the doubts an agent should act on."""

from __future__ import annotations

from datetime import datetime

from .store import Fact, Memory


def _day(moment: str) -> str:
    return moment[:10]


def describe(fact: Fact) -> str:
    """One line. An outdated value is left out, since small models use it despite a warning."""
    claim = fact.claim
    if fact.stale_because:
        return f"{claim.attribute}: OUTDATED, because {'; '.join(fact.stale_because)}"
    line = f"{claim.attribute}: {claim.value} (since {_day(claim.valid_from)}"
    if claim.valid_to:
        line += f", until {_day(claim.valid_to)}"
    line += f", source: {claim.source})"
    for other in fact.disputes:
        said = other.value if other.present else "this has ended"
        line += f" UNCONFIRMED: {other.source} said on {_day(other.valid_from)}: {said}"
    return line


def context(memory: Memory, subject: str, at: str | datetime | None = None) -> str:
    """A block for the system prompt. Only what holds now, so old values cannot distract."""
    facts = memory.recall(subject, at=at)
    if not facts:
        return f"Nothing is known about {subject}."
    return "\n".join([f"Known about {subject}:", *(f"- {describe(fact)}" for fact in facts)])
