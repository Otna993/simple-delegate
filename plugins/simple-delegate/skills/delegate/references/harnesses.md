# Subagent names and model selection

Check the roles exposed by the current host. A skill-only install includes the toolkit. Named roles need a plugin that ships them or a separate agent installation.

| Host | Agent selection | Model selection |
|---|---|---|
| Codex | `delegate_scout`, `delegate_runner`, `delegate_worker` from `.codex/agents/*.toml` when available | Inherit by default. The installer accepts explicit `--tier1` and `--tier2` models. |
| Claude Code | Agent tool with `simple-delegate:delegate-scout` or the equivalent runner or worker. Omit the prefix for direct installs. | Plugin defaults to `haiku` for scout and runner, `sonnet` for worker. |
| OpenCode | `delegate-scout`, `delegate-runner`, `delegate-worker` from the agents directory | Installer uses a model name hint from `opencode models` for tier 1 or inherits. |
| Antigravity | `delegate-scout`, `delegate-runner`, `delegate-worker` | Plugin defaults to `flash_lite` and `flash`. |

If only a generic subagent tool exists, describe the role and scope in the brief. If the host has no subagents, use available tools directly. Do not assume a cheaper model or claim savings from a role name.

Treat role descriptions as instructions. Actual tool permissions and isolation come from the host. A scout reads only, a runner can execute the requested checks, and a worker edits only its assigned files.
