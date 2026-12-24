# agent-memory-timeline

[![CI](https://github.com/Skrutz-Z/agent-memory-timeline/actions/workflows/ci.yml/badge.svg)](https://github.com/Skrutz-Z/agent-memory-timeline/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

Agent memory that knows when a fact stopped being true, who said it, and what depended on it.

Most agent memories store notes and look up the most similar one. "Ana lives in Paris" is still a good match after she has moved to Berlin. This one stores dated claims and works out what holds at the moment you ask.

```text
$ memory-timeline demo
Known about ana:
- allergy: peanuts (since 2020-01-01, source: user)
- city: Berlin (since 2026-05-10, source: user) UNCONFIRMED: tool said on 2026-06-01: Madrid
- commute: OUTDATED, because ana city changed from Paris to Berlin

On 2025-01-01: Paris
```

The commute was worked out from the old address, so it is no longer used. A web page that claims Madrid does not override what Ana said herself.

It runs on SQLite, as a Python library or as an MCP server.

## Results

### Can a small model use it?

Two local models answer 80 questions. They get the same information either as dated notes or as the timeline.

| Situation | qwen2.5 1.5B, notes | qwen2.5 1.5B, timeline | phi4-mini, notes | phi4-mini, timeline |
|---|---|---|---|---|
| Simple change | 8/10 | 10/10 | 9/10 | 10/10 |
| Question about the past | 0/10 | 9/10 | 1/10 | 10/10 |
| News that arrives late | 5/10 | 10/10 | 9/10 | 10/10 |
| Temporary change | 0/10 | 10/10 | 0/10 | 10/10 |
| Correction | 4/10 | 10/10 | 2/10 | 10/10 |
| Fact that ended | 8/10 | 10/10 | 7/10 | 10/10 |
| Unreliable source | 2/10 | 10/10 | 0/10 | 10/10 |
| Conclusion from an old fact | 0/10 | 0/10 | 0/10 | 0/10 |
| **All** | **27/80** | **69/80** | **28/80** | **70/80** |

- **The same facts are much easier to use** when the memory works out what holds, and the model only has to read it.
- **The last row fails everywhere.** The right answer is "this needs to be worked out again". With the timeline both models say "unknown", which does no harm but misses the point.
- **This test changed the design.** The first version showed the old value next to a warning, and the smaller model used it in 10 of 10 cases. The old value is no longer put into the prompt, and now it is used in none.

### Which storage designs lose information?

800 generated cases, answered from storage alone, without a model:

| Situation | Most similar note | Newest note | Last write wins | Timeline |
|---|---|---|---|---|
| Simple change | 0% | 100% | 100% | 100% |
| Question about the past | 100% | 0% | 0% | 100% |
| News that arrives late | 0% | 0% | 0% | 100% |
| Temporary change | 100% | 0% | 0% | 100% |
| Correction | 0% | 100% | 100% | 100% |
| Fact that ended | 23% | 100% | 100% | 100% |
| Unreliable source | 0% | 0% | 0% | 100% |
| Conclusion from an old fact | 0% | 0% | 0% | 100% |

**Read the numbers with care.** The 100% is by design: I chose eight situations that this memory was built to handle. The table shows which situations break the simpler designs, not how often they happen in real life. The simpler designs are my own minimal versions, not specific products.

Both tests also start from claims that are already structured, and the timeline is told which day the question is about. Turning a conversation into claims is a separate problem, and a model will make mistakes there.

## Quick start

```bash
git clone https://github.com/Skrutz-Z/agent-memory-timeline.git
cd agent-memory-timeline
pip install -e ".[dev]"

memory-timeline demo
memory-timeline eval                   # the second table
memory-timeline serve --db memory.db   # MCP server over stdio
```

```python
from memory_timeline.store import Memory

memory = Memory("memory.db")
city = memory.remember("ana", "city", "Paris", since="2024-03-01")
memory.remember("ana", "commute", "25 minutes", source="inferred", depends_on=[city])
memory.remember("ana", "city", "Berlin", since="2026-05-10")

memory.recall("ana", "city")  # Berlin
memory.recall("ana", "city", at="2025-01-01")  # Paris
memory.recall("ana", "commute")[0].stale_because  # the city changed
```

## Four ways a fact can go away

| Call | Use it when | The past |
|---|---|---|
| `remember` | Something changed | Kept |
| `end` | It stopped, and nothing replaced it | Kept |
| `correct` | It was never true | Fixed, but you can still see what was believed then |
| `forget` | The person wants it deleted | Erased, with everything derived from it |

## Limitations

- **Lookup is by name.** You ask for a subject and an attribute. There is no search by meaning.
- **Names must match.** "Ana" and "Ana Silva" are two people to this memory.
- **The source is only as honest as the caller.** Through MCP, the model itself says where a fact came from.
- **`forget` does not reach backups** or copies of the database.

The design is described in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## License

[MIT](LICENSE)
