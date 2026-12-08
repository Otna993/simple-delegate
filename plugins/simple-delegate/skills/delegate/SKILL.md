---
name: delegate
description: Cut token, quota, context and time cost of agent work by routing each operation to the cheapest capable resource (scripts, light or mid-tier subagents), keeping raw data out of the main context, running independent work in parallel and reusing cached results. Use for multi-step tasks that read many files, search code or the web, run commands or tests, process logs, JSON or documents, or make repetitive edits.
---

# Delegate

Rule: use the cheapest resource that gives an equivalent result. Never trade correctness, completeness or security for savings. Do not write a plan for this; apply it as you go.

## For each operation

1. **Needed?** Skip anything whose result cannot change the answer.
2. **Already known?** Reuse what is in this conversation, or `cache get` (below).
3. **Pick the tier:**
   - **T0, deterministic:** native tools, shell, `scripts/delegate.py`. Whenever no judgment is needed.
   - **T1, light subagent:** `delegate-scout` (read-only search, read, extract), `delegate-runner` (run commands or tests, return a digest).
   - **T2, mid subagent:** `delegate-worker` (scoped edits, moderate analysis).
   - **T3, you:** architecture, ambiguous trade-offs, security judgment, final synthesis.
4. **Batch:** launch independent operations together, in one message.
5. **Brief minimally** (template below).
6. **Check the result** in proportion to its stakes: spot-check a cited `path:line`, rerun a cheap test.
7. **Escalate** one tier, once, when a result says `INSUFFICIENT` or fails its check. Pass on the reason, not the whole history.
8. **Keep only what matters** for the next step.

## Delegate or not (default: aggressive)

Delegate to a subagent when any of these holds:
- the operation would pull more than ~3k tokens of raw material (files, logs, pages, tool JSON) that you do not need word for word;
- two or more independent lookups or commands can run at once;
- it is mechanical work over many files.

Do it yourself, with T0 or one direct tool call, when:
- one tool call answers it;
- you need the raw content anyway, for example to edit it;
- the brief would be longer than the expected result;
- it depends on conversation context that does not fit in a few lines.

A subagent starts with its own system prompt plus your brief, often 3–15k tokens. It pays off only when it keeps more than that out of your context or runs on a much cheaper model.

## Brief template

```
Goal: <one sentence>
Inputs: <paths, globs, URLs, commands; paste content only if short>
Limits: <read-only? scope; what not to touch>
Return: <exact format, at most N lines>. Facts first, each with its source (path:line or URL).
If you cannot do it reliably, reply "INSUFFICIENT: <why>" and stop.
```

Never put secrets, credentials or unrelated personal data in a brief. Point to a sensitive file's path instead of pasting it, and give a subagent only the access its task needs.

## Return contract

Scripts and subagents return raw, sourced facts: values, `path:line`, counts, error lines, URLs. No narrative, no restating the brief, no advice unless asked.

## T0 toolkit

`python3 scripts/delegate.py <command>` (the path is relative to this skill's folder; Python 3.8+, standard library only):

| Command | Use it to |
|---|---|
| `size PATH...` | estimate tokens before reading; decide read, outline or delegate |
| `outline FILE` | list symbols or headings with line numbers, then read only the ranges you need |
| `digest [FILE]` | compress logs or test output: errors and warnings with counts, plus the tail |
| `pick FILE KEY.PATH...` | pull fields out of large JSON (tool or MCP output); `--keys` shows its shape |
| `cache get/put/clear` | per-project cache, invalidated when its source files change |

Prefer native tools that already do the job: `rg`, `git`, `jq`.

## Cache

Cache expensive results that only depend on their inputs: a repo map, a dependency list, an extraction from a document. Always pass the source files so a change invalidates the entry:

```
<command> | python3 scripts/delegate.py cache put repo-map --src src/a.py src/b.py
python3 scripts/delegate.py cache get repo-map   # exit 1 + reason on a miss or stale entry
```

Use `--ttl SECONDS` for anything from the web. The cache lives in `.delegate/cache/` at the project root, ignores itself in git, and refuses values that look like secrets. Never cache credentials or personal data.

## Harness specifics

Read `references/harnesses.md` only when you need to know how to start a subagent or choose its model in the current harness. If no subagent tool exists, use T0 and keep raw data out of your context.

## Honesty

Never say that you delegated, cached or switched models unless a tool call did it. If no cheaper model is configured, the subagents run on your own model: say so if asked.
