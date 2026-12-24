import asyncio
import json
from datetime import UTC, datetime

import pytest
from mcp import Client

from memory_timeline.cli import main
from memory_timeline.evaluate import KINDS, build_cases, timeline
from memory_timeline.render import context
from memory_timeline.server import build_server
from memory_timeline.store import InvalidMemory, Memory


class Clock:
    def __init__(self, day="2026-12-01"):
        self.set(day)

    def set(self, day):
        self.now = datetime.fromisoformat(day).replace(tzinfo=UTC)

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def memory(clock):
    return Memory(now=clock)


def values(facts):
    return [fact.value for fact in facts]


def test_new_value_replaces_old_but_the_past_stays(memory):
    memory.remember("Ana", "city", "Paris", since="2024-01-01")
    memory.remember("ana", "City", "Berlin", since="2026-01-01")
    assert values(memory.recall("ana", "city")) == ["Berlin"]
    assert values(memory.recall("ana", "city", at="2025-01-01")) == ["Paris"]
    assert memory.recall("ana", "city", at="2023-01-01") == []


def test_order_of_arrival_does_not_matter(clock):
    claims = [("Paris", "2024-01-01"), ("Rome", "2025-01-01"), ("Berlin", "2026-01-01")]
    expected = None
    for order in ([0, 1, 2], [2, 1, 0], [1, 2, 0]):
        memory = Memory(now=clock)
        for index in order:
            memory.remember("ana", "city", claims[index][0], since=claims[index][1])
        history = memory.history("ana", "city")
        expected = expected or history
        assert history == expected
    assert [period[2] for period in expected] == ["Paris", "Rome", "Berlin"]


def test_a_temporary_fact_expires_and_the_old_one_returns(memory):
    memory.remember("ana", "city", "Paris", since="2024-01-01")
    memory.remember("ana", "city", "Oslo", since="2026-06-01", until="2026-07-01")
    assert values(memory.recall("ana", "city", at="2026-06-15")) == ["Oslo"]
    assert values(memory.recall("ana", "city", at="2026-07-01")) == ["Paris"]
    assert [p[2] for p in memory.history("ana", "city")] == ["Paris", "Oslo", "Paris"]


def test_a_planned_change_is_not_true_yet(memory):
    memory.remember("ana", "city", "Paris", since="2024-01-01")
    memory.remember("ana", "city", "Lima", since="2027-01-01")
    assert values(memory.recall("ana", "city")) == ["Paris"]


def test_ended_fact_is_gone_but_remembered(memory):
    memory.remember("ana", "employer", "Acme", since="2024-01-01")
    memory.end("ana", "employer", at="2026-01-01")
    assert memory.recall("ana", "employer") == []
    assert values(memory.recall("ana", "employer", at="2025-01-01")) == ["Acme"]


def test_correction_rewrites_the_period_but_not_what_we_believed(memory, clock):
    clock.set("2026-01-01")
    wrong = memory.remember("ana", "city", "Bern", since="2025-01-01")
    clock.set("2026-02-01")
    memory.correct(wrong, "Berlin")
    assert values(memory.recall("ana", "city", at="2025-06-01")) == ["Berlin"]
    belief = memory.recall("ana", "city", at="2025-06-01", known_at="2026-01-15")
    assert values(belief) == ["Bern"]


def test_less_trusted_source_is_a_dispute_not_an_update(memory):
    memory.remember("ana", "iban", "DE01", since="2024-01-01")
    memory.remember("ana", "iban", "XX99", since="2026-01-01", source="tool")
    [fact] = memory.recall("ana", "iban")
    assert fact.value == "DE01"
    assert [claim.value for claim in fact.disputes] == ["XX99"]
    assert "UNCONFIRMED" in context(memory, "ana")


def test_less_trusted_source_cannot_use_a_correction_to_overwrite(memory):
    claim = memory.remember("ana", "iban", "DE01")
    with pytest.raises(InvalidMemory, match="may not correct"):
        memory.correct(claim, "XX99", source="tool")
    assert values(memory.recall("ana", "iban")) == ["DE01"]


def test_a_date_covers_the_whole_day(memory, clock):
    clock.set("2026-12-01T15:00")
    memory.remember("ana", "city", "Paris")
    assert values(memory.recall("ana", at="2026-12-01", known_at="2026-12-01")) == ["Paris"]
    assert memory.recall("ana", at="2026-11-30") == []


def test_untrusted_end_does_not_remove_a_fact(memory):
    memory.remember("ana", "plan", "Pro", since="2024-01-01")
    memory.end("ana", "plan", at="2026-01-01", source="tool")
    [fact] = memory.recall("ana", "plan")
    assert fact.value == "Pro" and len(fact.disputes) == 1


def test_agreeing_source_is_not_a_dispute(memory):
    memory.remember("ana", "plan", "Pro", since="2024-01-01")
    memory.remember("ana", "plan", "pro", since="2026-01-01", source="tool")
    assert memory.recall("ana", "plan")[0].disputes == []


def test_several_values_can_hold_at_once(memory):
    memory.remember("ana", "allergy", "peanuts", since="2020-01-01", many=True)
    memory.remember("ana", "allergy", "latex", since="2021-01-01", many=True)
    memory.end("ana", "allergy", "peanuts", at="2025-01-01")
    assert values(memory.recall("ana", "allergy")) == ["latex"]
    assert values(memory.recall("ana", "allergy", at="2024-01-01")) == ["peanuts", "latex"]


def test_single_and_multiple_cannot_be_mixed(memory):
    memory.remember("ana", "allergy", "peanuts", many=True)
    with pytest.raises(InvalidMemory):
        memory.remember("ana", "allergy", "latex")
    with pytest.raises(InvalidMemory):
        memory.end("ana", "allergy")


def test_an_outdated_value_never_reaches_the_prompt(memory):
    city = memory.remember("ana", "city", "Paris", since="2024-01-01")
    memory.remember("ana", "commute", "25 minutes", since="2024-01-02", depends_on=[city])
    assert "25 minutes" in context(memory, "ana", at="2024-06-01")
    memory.remember("ana", "city", "Berlin", since="2026-01-01")
    text = context(memory, "ana", at="2026-06-01")
    assert "commute: OUTDATED" in text
    assert "25 minutes" not in text


def test_conclusions_go_stale_through_a_chain(memory):
    city = memory.remember("ana", "city", "Paris", since="2024-01-01")
    commute = memory.remember(
        "ana", "commute", "50 min", since="2024-01-02", source="inferred", depends_on=[city]
    )
    memory.remember(
        "ana", "leaves home", "8:00", since="2024-01-03", source="inferred", depends_on=[commute]
    )
    assert memory.recall("ana", "leaves home")[0].stale_because == []
    memory.remember("ana", "city", "Berlin", since="2026-01-01")
    [fact] = memory.recall("ana", "leaves home")
    assert fact.stale_because == ["ana city changed from Paris to Berlin"]
    assert memory.recall("ana", "leaves home", at="2025-01-01")[0].stale_because == []


def test_conclusion_survives_a_repeat_of_the_same_fact(memory):
    city = memory.remember("ana", "city", "Paris", since="2024-01-01")
    memory.remember("ana", "commute", "50 min", since="2024-01-02", depends_on=[city])
    memory.remember("ana", "city", "Paris", since="2026-01-01")
    assert memory.recall("ana", "commute")[0].stale_because == []


def test_forget_erases_derived_facts_about_others_and_the_bytes(tmp_path, clock):
    path = tmp_path / "m.db"
    memory = Memory(path, now=clock)
    city = memory.remember("ana", "city", "Zzyzx-secret")
    memory.remember("bo", "visits", "Zzyzx-secret weekly", depends_on=[city])
    memory.remember("bo", "city", "Rome")
    assert memory.forget("Ana") == 2
    assert values(memory.recall("bo")) == ["Rome"]
    memory.close()
    assert b"Zzyzx" not in path.read_bytes()


def test_memory_survives_a_restart(tmp_path, clock):
    path = tmp_path / "m.db"
    first = Memory(path, now=clock)
    first.remember("ana", "city", "Paris", since="2024-01-01")
    first.close()
    assert values(Memory(path, now=clock).recall("ana")) == ["Paris"]


def test_time_zones_are_compared_correctly(memory):
    memory.remember("ana", "status", "in", since="2026-11-01T09:00:00+02:00")
    assert memory.recall("ana", "status", at="2026-11-01T06:59:00+00:00") == []
    assert values(memory.recall("ana", "status", at="2026-11-01T07:00:00+00:00")) == ["in"]


@pytest.mark.parametrize(
    "call",
    [
        lambda m: m.remember("", "city", "Paris"),
        lambda m: m.remember("ana", "city", " "),
        lambda m: m.remember("ana", "city", "Paris", since="last week"),
        lambda m: m.remember("ana", "city", "Paris", since="2026-01-02", until="2026-01-01"),
        lambda m: m.remember("ana", "city", "Paris", source="rumour"),
        lambda m: m.remember("ana", "city", "Paris", depends_on=[99]),
        lambda m: m.correct(99, "x"),
        lambda m: m.retract(99),
    ],
)
def test_nonsense_is_rejected(memory, call):
    with pytest.raises(InvalidMemory):
        call(memory)
    assert memory.recall("ana") == []


def test_a_failed_correction_changes_nothing(memory):
    claim = memory.remember("ana", "city", "Paris")
    with pytest.raises(InvalidMemory):
        memory.correct(claim, "")
    assert values(memory.recall("ana", "city")) == ["Paris"]


@pytest.mark.parametrize("kind", KINDS)
def test_benchmark_cases_are_answered(kind):
    cases = [case for case in build_cases(20) if case.kind == kind]
    assert all(timeline(case) == case.answer for case in cases)


def test_mcp_tools(memory):
    async def go():
        async with Client(build_server(memory)) as client:

            async def call(tool, **arguments):
                return json.loads((await client.call_tool(tool, arguments)).content[0].text)

            fact = {"subject": "ana", "attribute": "city", "origin": "user"}
            first = await call("remember", **fact, value="Paris", since="2024-01-01")
            await call("remember", **fact, value="Rome", since="2025-01-01")
            now = await call("recall", subject="ana")
            then = await call("recall", subject="ana", at="2024-06-01")
            bad = await call("recall", subject="ana", at="yesterday")
            return first, now, then, bad

    first, now, then, bad = asyncio.run(go())
    assert first == {"id": 1}
    assert [f["value"] for f in now["facts"]] == ["Rome"]
    assert [f["value"] for f in then["facts"]] == ["Paris"]
    assert "ISO" in bad["error"]


def test_cli(tmp_path, capsys):
    assert main(["demo"]) == 0
    assert "OUTDATED" in capsys.readouterr().out
    assert main(["show", "ana", "--db", str(tmp_path / "m.db"), "--at", "soon"]) == 2
