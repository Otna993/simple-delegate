# Simple Delegate

[Delegate](plugins/simple-delegate/skills/delegate/SKILL.md) helps an agent decide when to filter data locally and when to hand off a task. It includes a Python toolkit and three optional subagent roles.

| Tier | Resource | Use |
|---|---|---|
| T0 | Native tools or `delegate.py` | Search, count, extract fields, outline files and summarize logs |
| T1 | Scout or runner | Independent investigations or diagnostics with a short report |
| T2 | Worker | An isolated edit with a clear check |
| T3 | Main agent | Judgment, integration and final verification |

Direct operations usually make sense for small tasks. Starting another agent adds its own context and latency. Each host controls permissions, available roles and model selection.

## Try it in Codex

From this checkout, install the skill and the three roles for the current user. The toolkit and installer need Python 3.8+ and use the standard library.

```sh
python3 install.py install codex --scope user --dry-run
python3 install.py install codex --scope user
```

On Windows use `py -3` or a working Python executable. In Codex Desktop PowerShell, check `Test-Path "$PSHOME/../../python/python.exe"` and, when available, use `& "$PSHOME/../../python/python.exe" install.py install codex --scope user`.

Codex user installs write to `~/.agents/skills/delegate` and `~/.codex/agents/`. Both tiers inherit the parent model by default. Choose available models with `--tier1 MODEL` and `--tier2 MODEL`. For one project use `--project PATH` without `--scope user`. Updates require `--force`, which replaces bundled files and keeps unrelated files. Review any local edits to bundled files first.

For a skill-only installation from this checkout, use the local marketplace instead.

```sh
codex plugin marketplace add .
codex plugin add simple-delegate@simple-delegate
```

The published marketplace is `Otna993/simple-delegate`. To try the skill, open a new turn in a project with a build log.

> Use $delegate to identify the first failing test in build.log. Give me the exact assertion and its line number. Keep the project read-only.

## Other hosts

| Host | Installation |
|---|---|
| Claude Code | `/plugin marketplace add Otna993/simple-delegate` then `/plugin install simple-delegate@simple-delegate`, or `python3 install.py install claude --scope user` |
| [OpenCode](https://opencode.ai/docs/agents/) | `python3 install.py install opencode --scope user`. Tier 1 uses a name-based hint from `opencode models` or inherits. Override with `--tier1 provider/model`. |
| Antigravity | `agy plugin install ./plugins/simple-delegate` or `python3 install.py install antigravity --scope user` |
| Chat apps accepting skill archives | Run `python3 install.py zip` and upload `dist/delegate-skill.zip`. Scripts need code execution. |

See [role names and model defaults](plugins/simple-delegate/skills/delegate/references/harnesses.md). Without subagents the skill can still use available native tools. Antigravity plugin agents assume installation under `~/.gemini/config/plugins/simple-delegate/`.

## Local toolkit

From the repository root in a POSIX shell, set the path once. Replace the sample inputs with your own paths.

```sh
tool=plugins/simple-delegate/skills/delegate/scripts/delegate.py
python3 "$tool" size src/ --limit 10
python3 "$tool" outline src/app.py
python3 "$tool" digest build.log --max 8 --context 1 --tail 0
python3 "$tool" pick out.json --keys --depth 1
python3 "$tool" pick out.json 'data.items.*.id' --compact
python3 "$tool" cache put repo-map --src src/app.py --ttl 3600 < verified-map.txt
python3 "$tool" cache get repo-map
```

- `outline` uses Python's parser, Markdown headings, JSON shape or approximate patterns for other languages.
- `digest` shows errors before warnings. It groups similar lines and truncates long ones. Save the original command's exit code before summarizing. Inspect the source log to verify important details.
- `pick` preserves positions across missing fields, writes null placeholders and reports missing counts on stderr. A literal JSON null can also occur. The default string limit is 300 characters.
- `cache get` exits 1 for missing, expired, changed or invalid data. Cache only successful non-sensitive results. The secret detector is heuristic. The cache uses `.delegate/cache/` under the Git root or current directory, writes files atomically and checks listed source hashes. File privacy relies on mode 0600 on POSIX and directory ACLs on Windows.

## Benchmarks

`python3 bench/bench.py tier0` builds deterministic inputs and checks that the output retains the exact line, assertion and timeout. A missing answer fails the command. The following example used Python 3.13 on Windows. The outline includes a temporary path so its size varies.

| Case | Raw estimated tokens | Output estimated tokens | Reduction |
|---|---:|---:|---:|
| Locate `compute_refund` | 536 | 127 | 76.31% |
| Find the failed assertion in 6,014 lines | 76,227 | 266 | 99.65% |
| Extract the payment timeout among 601 services | 44,750 | 11 | 99.98% |

Estimates use four bytes per token. These ratios compare a full file with filtered output. They cannot establish changes in billing or subscription usage.

For a live comparison, use a CLI profile without an existing copy of the skill. Verify the CLI can run project commands unattended first. Each scenario runs in fresh directories twice per repetition and uses your configured CLI credentials. Usage may incur charges.

```sh
python3 bench/bench.py run --harness codex --runs 1 --only failing-test --nudge
python3 bench/bench.py report bench/results/results.jsonl
```

Omit `--only` for all six [scenarios](bench/scenarios.json), or select `--harness claude`. By default the prompt leaves skill selection to the agent. With `--nudge`, the second run explicitly requests Delegate. The report separates CLI and mode, lists pass counts and averages available metrics. Codex reports aggregate usage. Claude's dollar estimate uses API prices. A passing run alone cannot prove delegation.

The JSONL file includes a short answer or error for auditing. Review it before sharing. `fixture DIR` accepts an empty or new directory and refuses to replace existing data.

## Development

Edit [src/agents.json](src/agents.json) and run `python3 install.py build` to regenerate the Claude and Antigravity agents. With Python 3.11+ run the checks below.

```sh
python3 install.py build --check
python3 -m unittest discover -s tests -v
python3 bench/bench.py tier0
```

## License

[MIT](LICENSE)
