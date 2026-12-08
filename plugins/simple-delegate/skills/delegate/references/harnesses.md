# Delegating in each harness

The three subagents exist only where the plugin or `install.py` put them. Check before you use one; if none exists, fall back to T0.

| Agent | Tier | Access |
|---|---|---|
| `delegate-scout` | T1 | read-only: search, read, extract |
| `delegate-runner` | T1 | runs commands, no edits |
| `delegate-worker` | T2 | edits within the scope you give |

## Claude Code

- Call the Agent tool with `subagent_type` set to `simple-delegate:delegate-scout` (plugin) or `delegate-scout` (installed with `install.py`).
- Models: scout and runner use `haiku`, worker uses `sonnet`. The Agent tool also accepts a per-call `model` (`haiku`, `sonnet`, `opus`) for one-off escalation.
- Parallel: several Agent calls in one message run at the same time.
- The built-in `Explore` agent runs on your own model; prefer `delegate-scout` for cheap searches.

## Codex (CLI, IDE, ChatGPT desktop)

- Ask for the custom agent by name: "spawn `delegate_scout` to ...". Names use underscores in Codex.
- Models come from `.codex/agents/*.toml` (written by `install.py`). Without a `model` line an agent inherits yours.
- Parallel: request several agents in one turn; `[agents] max_threads` caps them (default 6).
- `sandbox_mode` in an agent file does not override the parent session; the scout's read-only rule is an instruction.

## OpenCode

- Use the `subagent` tool with `delegate-scout`, `delegate-runner` or `delegate-worker`.
- Models: `provider/model` in `.opencode/agents/*.md`. Without one, a subagent inherits yours.
- Subagents run in background child sessions; you get a report when each one finishes.

## Antigravity (App, CLI, IDE)

- Use `invoke_subagent` with `delegate-scout`, `delegate-runner` or `delegate-worker`.
- Models are tiers: scout and runner use `flash_lite`, worker uses `flash`; you are usually `pro`.
- Several subagents can run at once; each gets its own session and no conversation history.

## Chats without subagents (ChatGPT, Claude.ai)

- No subagents and no model switching. Use T0 if code execution is available, otherwise keep context lean: read selectively, quote little, summarize tool output before reasoning on it.
- Never describe work as delegated here.
