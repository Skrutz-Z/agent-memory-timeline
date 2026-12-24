"""Memory as an append-only log of claims. What is true is computed when you ask.

Every claim has two clocks: when it holds in the world (valid_from, valid_to) and when the agent
learned it (recorded_at) or took it back (retracted_at). Nothing is overwritten, so late news,
corrections and questions about the past all work without special cases.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

TRUST = {"user": 3, "system": 2, "tool": 1, "inferred": 0}
"""Who said it. A lower level never replaces a higher one, it is reported as a dispute."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject TEXT NOT NULL,
    attribute TEXT NOT NULL,
    value TEXT NOT NULL,
    present INTEGER NOT NULL,
    many INTEGER NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    recorded_at TEXT NOT NULL,
    retracted_at TEXT,
    source TEXT NOT NULL,
    depends_on TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS claims_slot ON claims (subject, attribute);
"""


class InvalidMemory(ValueError):
    """The request does not make sense for this memory."""


@dataclass(frozen=True)
class Claim:
    id: int
    subject: str
    attribute: str
    value: str
    present: bool
    many: bool
    valid_from: str
    valid_to: str | None
    recorded_at: str
    retracted_at: str | None
    source: str
    depends_on: tuple[int, ...]

    @property
    def rank(self) -> tuple[int, str, str, int]:
        return TRUST[self.source], self.valid_from, self.recorded_at, self.id


@dataclass
class Fact:
    """A claim that holds at the moment asked about, with what an agent should know about it."""

    claim: Claim
    disputes: list[Claim] = field(default_factory=list)
    stale_because: list[str] = field(default_factory=list)

    @property
    def value(self) -> str:
        return self.claim.value


def to_utc(moment: str | datetime, end_of_day: bool = False) -> str:
    """Normalise to one sortable format. A plain date means the start of that day in UTC.

    Questions use the end of the day, so "on 1 May" includes what happened on 1 May.
    """
    if isinstance(moment, str):
        text = moment
        try:
            moment = datetime.fromisoformat(text)
            if end_of_day and len(text) == 10:
                moment = moment.replace(hour=23, minute=59, second=59)
        except ValueError:
            raise InvalidMemory(f"not an ISO date or time: {moment!r}") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _key(text: str, what: str) -> str:
    key = " ".join(text.lower().replace("_", " ").split())
    if not key:
        raise InvalidMemory(f"{what} must not be empty")
    return key


class Memory:
    def __init__(
        self, path: str | Path = ":memory:", now: Callable[[], datetime] | None = None
    ) -> None:
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA secure_delete = ON")  # forgotten data is overwritten on disk
        self._db.execute("PRAGMA busy_timeout = 5000")
        self._db.executescript(SCHEMA)
        self._now = now or (lambda: datetime.now(UTC))

    def close(self) -> None:
        self._db.close()

    # writing

    def remember(
        self,
        subject: str,
        attribute: str,
        value: str,
        *,
        since: str | datetime | None = None,
        until: str | datetime | None = None,
        source: str = "user",
        many: bool = False,
        depends_on: Iterable[int] = (),
    ) -> int:
        """Record that something holds from `since` (default now), optionally only `until` a date.

        `many` is for attributes that can hold several values at once, such as allergies.
        `depends_on` lists the claims this one was worked out from.
        """
        return self._add(subject, attribute, value, True, many, since, until, source, depends_on)

    def end(
        self,
        subject: str,
        attribute: str,
        value: str = "",
        *,
        at: str | datetime | None = None,
        source: str = "user",
    ) -> int:
        """Record that something stopped being true, with nothing in its place."""
        many = self._is_many(_key(subject, "subject"), _key(attribute, "attribute"))
        if many and not value:
            raise InvalidMemory(f"say which {attribute} ended, there can be several")
        return self._add(subject, attribute, value, False, bool(many), at, None, source, ())

    def retract(self, claim_id: int) -> None:
        """Take back a claim that was never true. The log keeps it for questions about the past."""
        changed = self._db.execute(
            "UPDATE claims SET retracted_at = ? WHERE id = ? AND retracted_at IS NULL",
            (to_utc(self._now()), claim_id),
        ).rowcount
        if not changed:
            raise InvalidMemory(f"there is no active claim {claim_id}")

    def correct(self, claim_id: int, value: str, *, source: str = "user") -> int:
        """Replace a claim that was recorded wrongly, for the whole period it covered."""
        old = self.claim(claim_id)
        if source not in TRUST or TRUST[source] < TRUST[old.source]:
            raise InvalidMemory(f"{source} may not correct what {old.source} said")
        with self._transaction():
            self.retract(claim_id)
            return self._add(
                old.subject,
                old.attribute,
                value,
                True,
                old.many,
                old.valid_from,
                old.valid_to,
                source,
                old.depends_on,
            )

    def forget(self, subject: str) -> int:
        """Erase everything about a subject, and everything that was worked out from it."""
        with self._transaction():
            doomed = {c.id for c in self._claims(_key(subject, "subject"))}
            rows = self._db.execute("SELECT id, depends_on FROM claims ORDER BY id").fetchall()
            for row in rows:  # a claim can only depend on earlier ones, so one pass is enough
                if doomed.intersection(json.loads(row["depends_on"])):
                    doomed.add(row["id"])
            self._db.executemany("DELETE FROM claims WHERE id = ?", [(i,) for i in doomed])
        return len(doomed)

    # reading

    def recall(
        self,
        subject: str,
        attribute: str | None = None,
        *,
        at: str | datetime | None = None,
        known_at: str | datetime | None = None,
    ) -> list[Fact]:
        """What holds at `at` (default now), using only what was known at `known_at`."""
        moment = to_utc(at or self._now(), end_of_day=True)
        known = to_utc(known_at, end_of_day=True) if known_at else None
        key = _key(attribute, "attribute") if attribute else None
        slots: dict[tuple[str, str], list[Claim]] = {}
        for claim in self._claims(_key(subject, "subject"), key, known):
            slot = (claim.attribute, claim.value.lower() if claim.many else "")
            slots.setdefault(slot, []).append(claim)
        facts = []
        for claims in slots.values():
            winner = _winner(claims, moment)
            if winner is None:
                continue
            disputes = [
                c
                for c in claims
                if _covers(c, moment)
                and (c.valid_from, c.recorded_at) > (winner.valid_from, winner.recorded_at)
                and (c.value.lower(), c.present) != (winner.value.lower(), winner.present)
            ]
            if winner.present:
                reasons = self._stale_reasons(winner, moment, known)
                facts.append(Fact(winner, disputes, reasons))
        return sorted(facts, key=lambda fact: (fact.claim.attribute, fact.claim.id))

    def history(self, subject: str, attribute: str) -> list[tuple[str, str | None, str | None]]:
        """(from, to, value) periods in order. A value of None means nothing was known to hold."""
        claims = self._claims(_key(subject, "subject"), _key(attribute, "attribute"))
        if any(claim.many for claim in claims):
            raise InvalidMemory(f"{attribute} can hold several values, use recall with a date")
        edges = {c.valid_from for c in claims} | {c.valid_to for c in claims if c.valid_to}
        periods: list[tuple[str, str | None, str | None]] = []
        for edge in sorted(edges):
            winner = _winner(claims, edge)
            value = winner.value if winner and winner.present else None
            if periods and periods[-1][2] == value:
                continue
            if periods:
                periods[-1] = (periods[-1][0], edge, periods[-1][2])
            periods.append((edge, None, value))
        return periods

    def claim(self, claim_id: int) -> Claim:
        row = self._db.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if row is None:
            raise InvalidMemory(f"there is no claim {claim_id}")
        return _to_claim(row)

    # internals

    def _add(
        self,
        subject: str,
        attribute: str,
        value: str,
        present: bool,
        many: bool,
        start: str | datetime | None,
        end: str | datetime | None,
        source: str,
        depends_on: Iterable[int],
    ) -> int:
        subject, attribute = _key(subject, "subject"), _key(attribute, "attribute")
        value = value.strip()
        if present and not value:
            raise InvalidMemory("value must not be empty")
        if source not in TRUST:
            raise InvalidMemory(f"source must be one of {', '.join(TRUST)}")
        now = to_utc(self._now())
        valid_from = to_utc(start) if start else now
        valid_to = to_utc(end) if end else None
        if valid_to and valid_to <= valid_from:
            raise InvalidMemory("a fact must end after it starts")
        known_kind = self._is_many(subject, attribute)
        if known_kind is not None and known_kind != many:
            kind = "several values" if known_kind else "one value at a time"
            raise InvalidMemory(f"{attribute} of {subject} is stored as holding {kind}")
        parents = sorted(set(depends_on))
        for parent in parents:
            self.claim(parent)
        cursor = self._db.execute(
            "INSERT INTO claims (subject, attribute, value, present, many, valid_from, valid_to,"
            " recorded_at, source, depends_on) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                subject,
                attribute,
                value,
                present,
                many,
                valid_from,
                valid_to,
                now,
                source,
                json.dumps(parents),
            ),
        )
        return int(cursor.lastrowid)

    def _transaction(self) -> _Transaction:
        return _Transaction(self._db)

    def _is_many(self, subject: str, attribute: str) -> bool | None:
        row = self._db.execute(
            "SELECT many FROM claims WHERE subject = ? AND attribute = ? LIMIT 1",
            (subject, attribute),
        ).fetchone()
        return None if row is None else bool(row["many"])

    def _claims(
        self, subject: str, attribute: str | None = None, known: str | None = None
    ) -> list[Claim]:
        sql, params = "SELECT * FROM claims WHERE subject = ?", [subject]
        if attribute is not None:
            sql, params = sql + " AND attribute = ?", [*params, attribute]
        claims = [_to_claim(row) for row in self._db.execute(sql + " ORDER BY id", params)]
        if known is None:
            return [c for c in claims if c.retracted_at is None]
        return [
            c
            for c in claims
            if c.recorded_at <= known and (c.retracted_at is None or c.retracted_at > known)
        ]

    def _stale_reasons(self, claim: Claim, moment: str, known: str | None) -> list[str]:
        """Why a derived claim can no longer be relied on: something underneath it moved."""
        reasons = []
        for parent_id in claim.depends_on:
            parent = self.claim(parent_id)
            siblings = [
                c
                for c in self._claims(parent.subject, parent.attribute, known)
                if not parent.many or c.value.lower() == parent.value.lower()
            ]
            current = _winner(siblings, moment)
            name = f"{parent.subject} {parent.attribute}"
            if current is None or not current.present:
                reasons.append(f"{name} is no longer {parent.value}")
            elif current.value.lower() != parent.value.lower():
                reasons.append(f"{name} changed from {parent.value} to {current.value}")
            else:
                reasons.extend(self._stale_reasons(parent, moment, known))
        return list(dict.fromkeys(reasons))


def _covers(claim: Claim, moment: str) -> bool:
    return claim.valid_from <= moment and (claim.valid_to is None or moment < claim.valid_to)


def _winner(claims: Iterable[Claim], moment: str) -> Claim | None:
    """The claim in force: most trusted first, then the one that started last.

    A claim with an end date simply stops covering the moment, so the older one is back in force.
    """
    return max((c for c in claims if _covers(c, moment)), key=lambda c: c.rank, default=None)


def _to_claim(row: sqlite3.Row) -> Claim:
    data = dict(row)
    data.update(present=bool(row["present"]), many=bool(row["many"]))
    return Claim(**{**data, "depends_on": tuple(json.loads(row["depends_on"]))})


class _Transaction:
    def __init__(self, db: sqlite3.Connection) -> None:
        self._db = db

    def __enter__(self) -> None:
        self._db.execute("BEGIN IMMEDIATE")

    def __exit__(self, kind: object, *_: object) -> None:
        self._db.execute("ROLLBACK" if kind else "COMMIT")
