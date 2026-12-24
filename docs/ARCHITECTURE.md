# Architecture

Memory is a log of claims. Nothing in it is overwritten. What is true is worked out at the moment you ask.

```text
claim: ana | city | Berlin | holds 2026-05-10 until open | learned 2026-05-12 | source: user
```

| Module | Job |
|---|---|
| `store.py` | The log and the rules for reading it |
| `render.py` | Facts as text for a prompt |
| `server.py` | The same memory as MCP tools |
| `evaluate.py` | Both benchmarks |

## Two clocks

Every claim records when it holds in the world and when the agent learned it. Databases call this bitemporal. It answers two different questions:

- `recall("ana", "city", at="2025-01-01")`: where did Ana live then, as far as we know today?
- `recall("ana", "city", at="2025-01-01", known_at="2025-02-01")`: where did we *believe* Ana lived, at that time?

The second one matters when someone asks why the agent did something last month.

## Choosing the claim in force

Of all claims that cover the moment, the most trusted source wins, and among equals the one that started last. Several behaviours follow from this one rule:

- **Late news sorts itself in.** The start date decides, not the order of arrival.
- **Temporary facts expire by themselves.** Once "in Oslo until 1 July" no longer covers the day, the older claim is in force again.
- **Planned changes wait.** A claim that starts next month does not cover today.

## Trust

The order is user, system, tool, inferred. If a web page contradicts the user, the user's value stays and the other one is reported as unconfirmed. Without this rule, text from any page could rewrite memory. A less trusted source cannot use `correct` to get around it either.

The level is only as honest as the caller. Through the MCP server, the model itself states where a fact came from. If you need a guarantee, set the source in your own code.

## Conclusions remember their basis

A fact that was worked out from others lists them in `depends_on`. When one of them changes, the conclusion is not deleted. It is returned with the reason why it is outdated, also through a chain of conclusions. A repeat of the same value does not count as a change.

Prompts contain the reason but not the outdated value. A first version showed the value with the words "OUTDATED, do not use", and a small model used it in 10 of 10 cases. Python code can still read it through `recall`.

## Change, correction, erasure

| Call | Meaning | The past |
|---|---|---|
| `remember` | It changed | Kept |
| `end` | It stopped, nothing replaced it | Kept |
| `correct` | It was never true | Rewritten, but `known_at` still shows the mistake |
| `forget` | The person wants it gone | Deleted, with everything derived from it |

`forget` uses SQLite's `secure_delete`, so the bytes are overwritten in the file. Backups are yours to handle.
