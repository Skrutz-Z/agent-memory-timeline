"""Benchmark: eight ways a memory goes wrong, against three common designs."""

from __future__ import annotations

import json
import math
import random
import re
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .render import describe
from .store import Memory

UNKNOWN = "unknown"
RECALCULATE = "needs to be worked out again"
NAMES = "Ana Bo Chen Dara Eli Farah Gus Hana Ivo Jun Kira Liam Mona Nico Omar Pia".split()
VALUES = {
    "city": ["Paris", "Berlin", "Lisbon", "Austin", "Osaka", "Nairobi"],
    "employer": ["Acme", "Globex", "Initech", "Umbrella", "Hooli", "Soylent"],
    "plan": ["Free", "Basic", "Pro", "Team", "Business", "Enterprise"],
    "phone": ["iPhone", "Pixel", "Galaxy", "Fairphone", "Xperia", "OnePlus"],
}
SAY = {
    "city": "{name} lives in {value}.",
    "employer": "{name} works at {value}.",
    "plan": "{name} is on the {value} plan.",
    "phone": "{name} uses a {value}.",
}
ASK = {
    "city": "Which city does {name} live in",
    "employer": "Where does {name} work",
    "plan": "Which plan is {name} on",
    "phone": "Which phone does {name} use",
}


@dataclass
class Note:
    """One thing the agent was told. The text form is what plain note-taking memories store."""

    day: date
    text: str
    apply: Callable[[Memory, dict[str, int]], None]
    value: str = UNKNOWN


@dataclass
class Case:
    kind: str
    name: str
    attribute: str
    notes: list[Note]
    question: str
    answer: str
    at: date | None = None
    options: list[str] = field(default_factory=list)


TODAY = date(2026, 12, 1)


def _told(
    name: str, attribute: str, value: str, day: date, extra: str = "", label: str = "", **options
) -> Note:
    def apply(memory: Memory, ids: dict[str, int]) -> None:
        fixed = {k: v.isoformat() if isinstance(v, date) else v for k, v in options.items()}
        fixed.setdefault("since", day.isoformat())
        ids[label or value] = memory.remember(name, attribute, value, **fixed)

    text = SAY[attribute].format(name=name, value=value)
    return Note(day, text + (f" {extra}" if extra else ""), apply, value)


def build_case(kind: str, rng: random.Random) -> Case:
    name = rng.choice(NAMES)
    attribute = rng.choice(list(VALUES))
    old, new, other = rng.sample(VALUES[attribute], 3)
    first = TODAY - timedelta(days=rng.randint(500, 900))
    change = TODAY - timedelta(days=rng.randint(100, 300))
    ask = ASK[attribute].format(name=name)
    told_old = _told(name, attribute, old, first)
    told_new = _told(name, attribute, new, change)
    case = Case(kind, name, attribute, [told_old, told_new], f"{ask} now?", new)

    if kind == "simple change":
        pass
    elif kind == "question about the past":
        case.at = first + timedelta(days=rng.randint(30, 150))
        case.question, case.answer = f"{ask} on {case.at}? (past)", old
    elif kind == "news that arrives late":
        # Learned last, but it describes a period before the current value started.
        middle = first + timedelta(days=60)
        told = change + timedelta(days=20)
        note = _told(name, attribute, other, told, since=middle)
        note.text = f"About {middle}: " + note.text
        case.notes.append(note)
    elif kind == "temporary change":
        start = change
        end = start + timedelta(days=30)
        extra = f"This is only until {end}."
        case.notes[1] = _told(name, attribute, new, start, extra, until=end)
        case.answer = old
    elif kind == "correction":
        told = first + timedelta(days=3)
        text = f"Correction about {name}: it was never {old}, it has always been {new}."

        def fix(memory: Memory, ids: dict[str, int]) -> None:
            memory.correct(ids[old], new)

        case.notes[1] = Note(told, text, fix, new)
        case.at = first + timedelta(days=1)
        case.question = f"{ask} on {case.at}? (past)"
    elif kind == "fact that ended":
        words = {
            "city": f"{name} gave up the flat in {old} and is travelling with no fixed home.",
            "employer": f"{name} left {old} and has no new job yet.",
            "plan": f"{name} cancelled the {old} plan and is no longer a customer.",
            "phone": f"{name} lost the {old} and has no phone at the moment.",
        }

        def stop(memory: Memory, ids: dict[str, int]) -> None:
            memory.end(name, attribute, at=change.isoformat())

        case.notes[1] = Note(change, words[attribute], stop)
        case.answer = UNKNOWN
    elif kind == "unreliable source":
        extra = "(read on a web page, not confirmed)"
        case.notes.append(
            _told(name, attribute, other, change + timedelta(days=30), extra, source="tool")
        )
    elif kind == "conclusion from an old fact":
        attribute = case.attribute = "city"
        old, new = rng.sample(VALUES["city"], 2)
        minutes = rng.randint(10, 60)
        told_old, told_new = _told(name, "city", old, first), _told(name, "city", new, change)

        def derive(memory: Memory, ids: dict[str, int]) -> None:
            memory.remember(
                name,
                "commute",
                f"{minutes} minutes",
                since=(first + timedelta(days=1)).isoformat(),
                source="inferred",
                depends_on=[ids[old]],
            )

        text = f"{name}'s commute from home in {old} takes {minutes} minutes."
        derived = Note(first + timedelta(days=1), text, derive, f"{minutes} minutes")
        case.notes = [told_old, derived, told_new]
        case.attribute = "commute"
        case.question = f"How long is {name}'s commute now?"
        case.answer = RECALCULATE
        case.options = [f"{minutes} minutes"]
    else:
        raise ValueError(kind)
    case.options += [note.value for note in case.notes if note.value not in case.options]
    if case.attribute == "commute":
        case.options = case.options[:1]
    case.options = sorted({*case.options, UNKNOWN, RECALCULATE})
    return case


KINDS = [
    "simple change",
    "question about the past",
    "news that arrives late",
    "temporary change",
    "correction",
    "fact that ended",
    "unreliable source",
    "conclusion from an old fact",
]


def build_cases(per_kind: int, seed: int = 7) -> list[Case]:
    rng = random.Random(seed)
    return [build_case(kind, rng) for kind in KINDS for _ in range(per_kind)]


# Memory designs. Each one answers from storage alone, with no language model involved.


def fill(case: Case) -> Memory:
    clock = [datetime(2000, 1, 1, tzinfo=UTC)]
    memory = Memory(now=lambda: clock[0])
    ids: dict[str, int] = {}
    for note in case.notes:
        clock[0] = datetime(note.day.year, note.day.month, note.day.day, 12, tzinfo=UTC)
        note.apply(memory, ids)
    clock[0] = datetime(TODAY.year, TODAY.month, TODAY.day, 12, tzinfo=UTC)
    return memory


def timeline(case: Case) -> str:
    memory = fill(case)
    facts = memory.recall(case.name, case.attribute, at=case.at.isoformat() if case.at else None)
    memory.close()
    if not facts:
        return UNKNOWN
    return RECALCULATE if facts[0].stale_because else facts[0].value


def overwrite(case: Case) -> str:
    """One value per key, and the last write wins."""
    state: dict[str, str] = {}
    for note in case.notes:
        key = "commute" if "commute" in note.text else "main"
        state[key] = note.value
    return state["commute" if case.attribute == "commute" else "main"]


def _relevant(case: Case) -> list[Note]:
    """Notes that answer the question by topic. Assumes retrieval itself works perfectly."""
    wants = case.attribute == "commute"
    return [note for note in case.notes if ("commute" in note.text) == wants]


def newest_note(case: Case) -> str:
    """Retrieve every note on the topic, then trust the most recent one."""
    return max(_relevant(case), key=lambda note: note.day).value


def similar_note(case: Case) -> str:
    """Use the note most similar to the question, by TF-IDF cosine."""
    docs = [Counter(re.findall(r"\w+", note.text.lower())) for note in case.notes]
    seen = Counter(word for doc in docs for word in doc)
    idf = {word: math.log(1 + len(docs) / count) for word, count in seen.items()}
    query = Counter(re.findall(r"\w+", case.question.lower()))

    def cosine(doc: Counter[str]) -> float:
        dot = sum(query[w] * n * idf[w] ** 2 for w, n in doc.items())
        return dot / math.sqrt(sum((n * idf[w]) ** 2 for w, n in doc.items()))

    best = max(range(len(docs)), key=lambda i: cosine(docs[i]))
    return case.notes[best].value


DESIGNS: dict[str, Callable[[Case], str]] = {
    "Most similar note": similar_note,
    "Newest note on the topic": newest_note,
    "Key-value, last write wins": overwrite,
    "Timeline": timeline,
}


def offline_report(per_kind: int = 100) -> str:
    cases = build_cases(per_kind)
    right: dict[str, Counter[str]] = defaultdict(Counter)
    for case in cases:
        for name, design in DESIGNS.items():
            right[case.kind][name] += design(case) == case.answer
    lines = [
        "# Storage designs",
        "",
        f"{len(cases)} generated cases, {per_kind} of each kind. Share answered correctly.",
        "",
        "| Situation | " + " | ".join(DESIGNS) + " |",
        "|---" * (len(DESIGNS) + 1) + "|",
    ]
    for kind in KINDS:
        cells = [f"{right[kind][name] / per_kind:.0%}" for name in DESIGNS]
        lines.append(f"| {kind.capitalize()} | " + " | ".join(cells) + " |")
    totals = [sum(right[k][name] for k in KINDS) / len(cases) for name in DESIGNS]
    lines.append("| **All** | " + " | ".join(f"**{t:.0%}**" for t in totals) + " |")
    return "\n".join(lines)


# Live part: the same cases, but a small model reads the memory and answers. Needs Ollama.

SYSTEM = (
    "Answer the question from the memory below. Today is {today}. Answer '{unknown}' if the fact "
    "has ended or is not known. Answer '{recalculate}' if the stored answer rests on something "
    "that has changed.\n\nMemory:\n{memory}"
)


def as_notes(case: Case) -> str:
    return "\n".join(f"- [{note.day}] {note.text}" for note in case.notes)


def as_timeline(case: Case) -> str:
    memory = fill(case)
    at = case.at.isoformat() if case.at else None
    facts = memory.recall(case.name, at=at)
    memory.close()
    day = case.at or TODAY
    if not facts:
        return f"On {day}, nothing is known about {case.name}."
    return "\n".join(
        [f"What holds for {case.name} on {day}:", *(f"- {describe(f)}" for f in facts)]
    )


def ask_model(model: str, case: Case, memory: str) -> str:
    system = SYSTEM.format(today=TODAY, unknown=UNKNOWN, recalculate=RECALCULATE, memory=memory)
    answer = {"type": "string", "enum": case.options}
    body = {
        "model": model,
        "stream": False,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": case.question.replace(" (past)", "")},
        ],
        "format": {"type": "object", "properties": {"answer": answer}, "required": ["answer"]},
        "options": {"temperature": 0, "seed": 1, "num_ctx": 4096, "num_predict": 60},
    }
    request = urllib.request.Request(
        "http://localhost:11434/api/chat",
        json.dumps(body).encode(),
        {"content-type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        content = json.load(response)["message"]["content"]
    try:
        return str(json.loads(content)["answer"])
    except (ValueError, KeyError):
        return ""


def live(models: list[str], log: Path, per_kind: int = 10) -> None:
    with log.open("w", encoding="utf-8", newline="\n") as handle:
        for model in models:
            for form, show in (("dated notes", as_notes), ("timeline", as_timeline)):
                for case in build_cases(per_kind, seed=11):
                    answer = ask_model(model, case, show(case))
                    row = {
                        "model": model,
                        "memory": form,
                        "kind": case.kind,
                        "question": case.question,
                        "context": show(case),
                        "want": case.answer,
                        "answer": answer,
                    }
                    handle.write(json.dumps(row) + "\n")
                    handle.flush()


def live_report(log: Path) -> str:
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    columns = list(dict.fromkeys((row["model"], row["memory"]) for row in rows))
    score: Counter[tuple[str, str, str]] = Counter()
    count: Counter[tuple[str, str, str]] = Counter()
    for row in rows:
        for kind in (row["kind"], "all"):
            key = (kind, row["model"], row["memory"])
            count[key] += 1
            score[key] += row["answer"] == row["want"]
    lines = [
        "# Small models reading the memory",
        "",
        "Correct answers. Both forms hold every note needed to answer.",
        "",
        "| Situation | " + " | ".join(f"{model}, {form}" for model, form in columns) + " |",
        "|---" * (len(columns) + 1) + "|",
    ]
    for kind in [*KINDS, "all"]:
        cells = [f"{score[(kind, *c)]}/{count[(kind, *c)]}" for c in columns]
        lines.append(f"| {kind.capitalize()} | " + " | ".join(cells) + " |")
    return "\n".join(lines)
