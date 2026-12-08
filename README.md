# Simple Delegate

A skill and plugin that makes coding agents cheaper to run without making their results worse. For each operation the agent picks the cheapest resource that can do the job:

| Tier | Resource | Used for |
|---|---|---|
| T0 | scripts, native tools | anything that needs no judgment: searching, counting, extracting, compressing logs |
| T1 | light subagent (`delegate-scout`, `delegate-runner`) | reading and searching code, running tests, returning a digest |
| T2 | mid subagent (`delegate-worker`) | scoped edits, moderate analysis |
| T3 | the main agent | architecture, ambiguous decisions, final synthesis |

The agent also keeps raw data out of its own context, runs independent work in parallel, caches results that only depend on their inputs, and escalates to a stronger tier when a cheap one reports `INSUFFICIENT`.

It runs in Claude Code, Codex, OpenCode and Antigravity, and in reduced form in chat apps (see [Compatibility](#compatibility)).

## What's inside

```
plugins/simple-delegate/
  skills/delegate/SKILL.md            the policy (~1.2k tokens, loaded only when the skill triggers)
  skills/delegate/references/         per-harness details, loaded on demand
  skills/delegate/scripts/delegate.py T0 toolkit: size, outline, digest, pick, cache
  claude-agents/                      Claude Code subagents (haiku / sonnet)
  agents/                             Antigravity subagents (flash_lite / flash)
  .claude-plugin/ .codex-plugin/ .antigravity-plugin/   one manifest per harness
src/agents.json                       single source for every subagent; `install.py build` generates the files
install.py                            installs for Codex, OpenCode, Antigravity or Claude Code without a marketplace
bench/                                offline and live benchmarks
```

No dependencies: Python 3.8+ standard library (the tests use 3.11+).

## Install

### Claude Code (plugin marketplace)

```
/plugin marketplace add Otna993/simple-delegate
/plugin install simple-delegate@simple-delegate
```

Measured with `claude plugin details`: about 244 tokens are added to every session (the skill and agent descriptions). The skill body costs about 1.1k tokens each time it triggers.

### Codex

```
codex plugin marketplace add Otna993/simple-delegate
```

Then install **Simple Delegate** from the plugin directory in the Codex or ChatGPT desktop app. Codex plugins don't document shipping custom agents, so add the subagents with the installer:

```
git clone https://github.com/Otna993/simple-delegate && cd simple-delegate
python3 install.py install codex --scope user                 # tier 1 defaults to gpt-6-luna
python3 install.py install codex --scope user --tier1 <model> --tier2 <model> --force
```

Without `--tier2`, the worker inherits your main model.

### OpenCode

```
python3 install.py install opencode --scope user
```

The installer reads `opencode models` and gives the scout and runner the cheapest-looking model you have (haiku, luna, flash-lite, flash, mini). If none is found, the subagents inherit your model and the installer says so. Override with `--tier1 provider/model`.

### Antigravity

```
agy plugin install https://github.com/Otna993/simple-delegate/plugins/simple-delegate
```

Or without the plugin system: `python3 install.py install antigravity --scope user`.

### ChatGPT and Claude.ai chats

`python3 install.py zip` writes `dist/delegate-skill.zip`; upload it as a skill. Chats have no subagents, so only T0 (when code execution is on) and context discipline apply.

### Make it always on

A skill loads only when its description matches the task. To apply Delegate to every task, add this line to your `CLAUDE.md` or `AGENTS.md`:

```
For any multi-step task, apply the `delegate` skill: cheapest capable resource per operation, raw data kept out of the main context.
```

## T0 toolkit

```
python3 delegate.py size src/                        # ~tokens per file, biggest first
python3 delegate.py outline src/app.py               # symbols with line ranges
python3 delegate.py digest build.log                 # errors with counts, plus the tail
python3 delegate.py pick out.json data.items.*.id    # fields from large JSON; --keys shows its shape
cmd | python3 delegate.py cache put repo-map --src a.py b.py --ttl 3600
python3 delegate.py cache get repo-map               # exit 1 with the reason on a miss or a stale entry
```

The cache lives in `.delegate/cache/` at the project root. It ignores itself in git, stores files with mode 600, invalidates an entry when one of its source files changes, and refuses values that look like secrets.

## Compatibility

✅ supported · ⚠️ partial · ❌ unsupported

| Feature | Claude Code | Codex | OpenCode | Antigravity | ChatGPT / Claude.ai chat |
|---|:-:|:-:|:-:|:-:|:-:|
| Skill loading | ✅ | ✅ | ✅ | ✅ | ⚠️ upload the zip |
| Marketplace / plugin install | ✅ tested | ✅ manifest, not tested here | ❌ use `install.py` | ⚠️ manifest, not tested here | ❌ |
| Subagents shipped by the plugin | ✅ | ❌ use `install.py` | ❌ use `install.py` | ✅ | ❌ |
| Cheaper model per subagent | ✅ haiku / sonnet | ✅ set by `install.py` | ✅ detected or `--tier1` | ✅ flash_lite / flash | ❌ |
| Parallel subagents | ✅ | ✅ `max_threads` | ⚠️ background child sessions | ✅ | ❌ |
| T0 scripts | ✅ | ✅ | ✅ | ✅ | ⚠️ needs code execution |
| Project cache | ✅ | ✅ | ✅ | ✅ | ❌ no project folder |
| Live benchmark runner | ✅ | ⚠️ no per-model split | ❌ | ❌ | ❌ |

## Benchmarks

### Offline: T0 against reading the raw input

`python3 bench/bench.py tier0` builds a deterministic test repo and compares what an agent would read raw with what the T0 command returns, checking that the answer survives:

| Case | Raw tokens | T0 tokens | Saved | Answer kept |
|---|---:|---:|---:|:-:|
| find `compute_refund` (outline vs full file) | 536 | 120 | 77.6% | yes |
| failing test in a 6k-line log (digest vs log) | 76,227 | 266 | 99.7% | yes |
| one value in a big JSON (pick vs file) | 44,750 | 11 | ~100% | yes |

Tokens are estimated at 4 bytes per token. Each command runs in under 100 ms.

### Live: whole tasks with and without Delegate

```
python3 bench/bench.py run --harness claude --runs 3     # or --harness codex
python3 bench/bench.py report bench/results/results.jsonl
```

Six scenarios (`bench/scenarios.json`): a symbol search, a failing test in a log, a count across files, a value in large JSON, three parallel lookups, and a rename across files. Each runs on a fresh copy of the test repo, with and without the plugin, and is checked automatically for a correct answer. The report gives the pass rate, tokens, cost, time and which models ran, so you can see whether delegation actually happened.

Runs use your own CLI login, so they count against your subscription. By default the prompt doesn't mention the skill, so it must trigger on its own; `--nudge` tells the agent to use it. Disable an already installed copy of the plugin before measuring the baseline.

No live results are published yet. Aggressive delegation is the default; any delegation pattern the benchmarks show to cost more than it saves will be cut.

## Limitations

- **Guidance, not enforcement.** The skill tells the agent when to delegate; nothing blocks it from reading a large file itself. Hooks could enforce this but were left out on purpose.
- **Quota is estimated.** No harness exposes exact quota use. The benchmark uses Claude Code's cost estimate at API prices, which weights models roughly the way subscription quotas do. Codex only reports total tokens.
- **Model names are defaults.** Claude Code and Antigravity use aliases that resolve to current models. For Codex, `gpt-6-luna` may not be available on every account; use `--tier1`. OpenCode detection is a name heuristic.
- **Codex read-only is an instruction.** `sandbox_mode` in a custom agent file doesn't override the parent session.
- **Antigravity script path.** The plugin's subagents assume the default plugin location `~/.gemini/config/plugins/simple-delegate/`.
- **T0 is approximate where it says so.** Token counts are estimates; `outline` uses Python's parser for `.py` and patterns for other languages; secret detection in the cache is pattern-based and not exhaustive.
- **Delegation has a startup cost.** Each subagent starts with its own system prompt and brief, often 3–15k tokens. On small tasks, delegating can cost more than doing the work directly.

## Development

```
python3 -m unittest discover -s tests
python3 install.py build          # after editing src/agents.json
claude plugin validate .          # Claude Code manifests
```

## License

MIT
