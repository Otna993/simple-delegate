#!/usr/bin/env python3
"""Benchmarks: with vs without Delegate.

  python3 bench/bench.py fixture DIR                  build the deterministic test repo
  python3 bench/bench.py tier0                        offline: raw read vs T0 output, tokens and answer kept
  python3 bench/bench.py run --harness claude|codex   live: runs every scenario with and without Delegate
  python3 bench/bench.py report RESULTS.jsonl         markdown table from live runs

Live runs use the CLI's configured credentials and can consume quota or incur charges.
"""
import argparse
import json
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PLUGIN = REPO / "plugins" / "simple-delegate"
SCRIPT = PLUGIN / "skills" / "delegate" / "scripts" / "delegate.py"
SCENARIOS = json.loads((HERE / "scenarios.json").read_text())


def tok(text):
    return -(-len(text.encode()) // 4)


# ---------------------------------------------------------------- fixture
def source_files(rnd):
    modules = ["auth", "billing", "catalog", "orders", "search", "shipping", "users", "reports"]
    for mod in modules:
        for i in range(8):
            lines = [f'"""{mod} module {i}."""', "", "from decimal import Decimal", ""]
            for j in range(12):
                lines += [f"def {mod}_helper_{i}_{j}(value, rate=Decimal('0.{rnd.randint(10, 99)}')):",
                          f'    """Helper {j} for {mod}."""',
                          "    total = value * rate",
                          "    # TODO: handle rounding" if (i + j) % 7 == 0 else "    total = round(total, 2)",
                          "    return total", ""]
            if mod == "billing" and i < 5:
                lines += ["legacy_tax_rate = Decimal('0.2')", "", f"def apply_tax_{i}(amount):",
                          "    return amount * (1 + legacy_tax_rate)", ""]
            if mod == "billing" and i == 3:
                lines += ["def compute_refund(order, ratio):", '    """Refund part of an order."""',
                          "    return round(order.total * ratio, 2)", ""]
            yield Path(mod) / f"{mod}_{i}.py", "\n".join(lines) + "\n"


def build_fixture(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ValueError(f"Fixture needs an empty directory: {root}")
    rnd = random.Random(42)
    for relative, content in source_files(rnd):
        path = root / "src" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    log = []
    for i in range(6000):
        log.append(f"2026-12-08T10:{i // 600:02d}:{i % 60:02d} INFO test_{i % 300} PASSED in {rnd.random():.3f}s")
        if i % 500 == 250:
            log.append("2026-12-08T10:00:00 WARNING DeprecationWarning: datetime.utcnow() is deprecated")
    log.insert(4321, "FAILED tests/test_refunds.py::test_partial_refund - AssertionError: expected 42.5, got 40.0")
    log.append("=========== 1 failed, 5999 passed in 61.2s ===========")
    (root / "logs").mkdir()
    (root / "logs" / "test.log").write_text("\n".join(log) + "\n")
    services = {f"svc_{i}": {"timeout_ms": rnd.randint(100, 9000), "retries": rnd.randint(0, 5),
                             "owners": [f"team-{rnd.randint(1, 40)}" for _ in range(3)],
                             "notes": "x" * rnd.randint(50, 200)} for i in range(600)}
    services["payment"] = {"timeout_ms": 7500, "retries": 3, "owners": ["team-pay"], "notes": "critical"}
    (root / "config").mkdir()
    (root / "config" / "services.json").write_text(json.dumps({"version": 7, "services": services}, indent=2))
    if shutil.which("git"):
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


# ---------------------------------------------------------------- tier0 (offline)
def t0(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, encoding="utf-8", check=True).stdout


def cmd_tier0(args):
    with tempfile.TemporaryDirectory() as d:
        root = build_fixture(Path(d) / "fx")
        cases = [
            ("find compute_refund (outline vs full file)", root / "src/billing/billing_3.py",
             lambda p: t0("outline", str(p)), r"(?m)^82-\d+: def compute_refund$"),
            ("failing test in a 6k-line log (digest vs log)", root / "logs/test.log",
             lambda p: t0("digest", str(p)), r"test_partial_refund - AssertionError: expected 42\.5, got 40\.0"),
            ("one value in a big JSON (pick vs file)", root / "config/services.json",
             lambda p: t0("pick", str(p), "services.payment.timeout_ms"), r'"services\.payment\.timeout_ms":\s*7500\b'),
        ]
        rows = ["| Case | Raw tokens | T0 tokens | Saved | Answer kept | T0 time |", "|---|---:|---:|---:|:-:|---:|"]
        passed = True
        for name, path, fn, check in cases:
            raw = path.read_text()
            start = time.perf_counter()
            out = fn(path)
            ms = (time.perf_counter() - start) * 1000
            kept = bool(re.search(check, out))
            passed &= kept
            rows.append(f"| {name} | {tok(raw):,} | {tok(out):,} | {1 - tok(out) / tok(raw):.2%} | "
                        f"{'yes' if kept else 'NO'} | {ms:.0f} ms |")
        print("\n".join(rows))
        skill = (PLUGIN / "skills/delegate/SKILL.md").read_text(encoding="utf-8")
        notes = (PLUGIN / "skills/delegate/references/harnesses.md").read_text(encoding="utf-8")
        print(f"\nEstimated at 4 bytes/token. SKILL.md ~{tok(skill):,} tokens, "
              f"references/harnesses.md ~{tok(notes):,} more on demand.")
    return 0 if passed else 1


# ---------------------------------------------------------------- live runs
class RuntimeUnavailable(RuntimeError):
    """Further runs cannot start local commands in this environment."""


def check_scenario(sc, answer, workdir):
    if "answer_regex" in sc and not re.search(sc["answer_regex"], answer or "", re.I | re.S):
        return False
    if sc["id"] == "rename":
        src = Path(workdir) / "src"
        expected = {p: text.replace("legacy_tax_rate", "tax_rate") for p, text in source_files(random.Random(42))}
        return {p.relative_to(src): p.read_text(encoding="utf-8") for p in src.rglob("*") if p.is_file()} == expected
    return True


def run_claude(prompt, workdir, delegate, nudge, edit=False):
    cmd = ["claude", "-p", prompt, "--output-format", "json",
           "--allowedTools", "Read,Grep,Glob,Bash,Agent" + (",Edit,Write" if edit else "")]
    if delegate:
        cmd += ["--plugin-dir", str(PLUGIN)]
        if nudge:
            cmd += ["--append-system-prompt", "Apply the simple-delegate:delegate skill to this task."]
    out = subprocess.run(cmd, cwd=workdir, capture_output=True, encoding="utf-8", timeout=1800)
    if out.returncode:
        raise RuntimeError(f"Claude exited with status {out.returncode}: {out.stderr[-400:]}")
    data = json.loads(out.stdout)
    if data.get("is_error"):
        raise RuntimeError(data.get("result"))
    models = {m: {k: v for k, v in u.items() if isinstance(v, (int, float))}
              for m, u in (data.get("modelUsage") or {}).items()}
    return {"answer": data.get("result", ""), "cost_usd": data.get("total_cost_usd"),
            "duration_ms": data.get("duration_ms"), "turns": data.get("num_turns"), "models": models}


def run_codex(prompt, workdir, delegate, nudge, edit=False):
    if delegate:
        subprocess.run([sys.executable, str(REPO / "install.py"), "install", "codex", "--project", str(workdir),
                        "--force"], check=True, capture_output=True)
        if nudge:
            prompt = "Use the local delegate skill at .agents/skills/delegate/SKILL.md. " + prompt
    prompt += " Work only in this project. If local commands cannot start, report the error and stop."
    start = time.time()
    sandbox = "workspace-write" if edit else "read-only"
    out = subprocess.run(["codex", "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--sandbox", sandbox, prompt],
                         cwd=workdir, capture_output=True, encoding="utf-8", timeout=1800)
    if out.returncode:
        raise RuntimeError(f"Codex exited with status {out.returncode}: {out.stderr[-400:]}")
    usage, answer = {}, ""
    failed_to_start = False
    ran_command = False
    for line in out.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "turn.failed":
            raise RuntimeError(ev.get("error"))
        if ev.get("type") == "turn.completed":
            for k, v in (ev.get("usage") or {}).items():
                if isinstance(v, (int, float)):
                    usage[k] = usage.get(k, 0) + v
        item = ev.get("item") or {}
        if item.get("type") == "command_execution" and ev.get("type") == "item.completed":
            if item.get("exit_code") in (None, -1) and item.get("status") == "failed":
                failed_to_start = True
            else:
                ran_command = True
        if item.get("type") == "agent_message" and item.get("phase") != "commentary":
            answer = item.get("text", answer)
    if failed_to_start and not ran_command:
        raise RuntimeUnavailable(f"Codex could not start project commands. {answer[:400]}")
    return {"answer": answer, "cost_usd": None, "duration_ms": int((time.time() - start) * 1000),
            "turns": None, "models": {"(all)": usage}}


def cmd_run(args):
    runner = {"claude": run_claude, "codex": run_codex}[args.harness]
    out = Path(args.out)
    picked = [s for s in SCENARIOS if not args.only or s["id"] in args.only]
    if args.runs < 1:
        raise ValueError("--runs must be positive")
    out.parent.mkdir(parents=True, exist_ok=True)
    passed = True
    with out.open("a") as f, tempfile.TemporaryDirectory() as d:
        for sc in picked:
            for rep in range(args.runs):
                for delegate in (False, True):
                    work = build_fixture(Path(d) / f"{sc['id']}-{rep}-{delegate}")
                    try:
                        rec = runner(sc["prompt"], work, delegate, args.nudge, edit=sc["kind"] == "edit")
                        rec["passed"] = check_scenario(sc, rec["answer"], work)
                    except (FileNotFoundError, RuntimeUnavailable) as e:
                        rec = {"error": str(e), "passed": False, "blocked": True}
                    except Exception as e:  # keep individual failures as data
                        rec = {"error": repr(e), "passed": False}
                    passed &= rec["passed"]
                    rec.update(harness=args.harness, scenario=sc["id"], delegate=delegate, rep=rep,
                               nudged=delegate and args.nudge)
                    if "answer" in rec:
                        rec["answer"] = rec["answer"][:1000]
                    f.write(json.dumps(rec) + "\n")
                    f.flush()
                    print(f"{sc['id']} rep{rep} {'delegate' if delegate else 'baseline'}: "
                          f"{'pass' if rec['passed'] else 'FAIL'} {rec.get('cost_usd') or ''} {rec.get('error', '')}")
                    if rec.get("blocked"):
                        return 1
    print(f"results appended to {out}")
    return 0 if passed else 1


def total_tokens(rec):
    # Codex cached input and reasoning are subsets. Claude reports cache usage separately.
    keys = {"input_tokens", "output_tokens", "inputTokens", "outputTokens",
            "cacheReadInputTokens", "cacheCreationInputTokens"}
    counts = [v for u in rec.get("models", {}).values() for k, v in u.items() if k in keys]
    return sum(counts) if counts else None


def mean(values, fmt):
    samples = [v for v in values if v is not None]
    return format(statistics.mean(samples), fmt) if samples else "n/a"


def cmd_report(args):
    recs = [json.loads(l) for l in Path(args.results).read_text().splitlines() if l.strip()]
    rows = ["| Harness | Scenario | Mode | Runs | Pass | Tokens (mean) | Cost USD (mean) | Time s (mean) | Models used |",
            "|---|---|---|---:|---:|---:|---:|---:|---|"]
    groups = {}
    for r in recs:
        mode = "nudged" if r.get("nudged") else "delegate" if r["delegate"] else "baseline"
        groups.setdefault((r["harness"], r["scenario"], mode), []).append(r)
    for (harness, sid, mode), rs in sorted(groups.items()):
        ok = [r for r in rs if "error" not in r]
        models = sorted({m for r in ok for m in r.get("models", {})})
        costs = mean([r.get("cost_usd") for r in ok], ".4f")
        seconds = mean([r["duration_ms"] / 1000 for r in ok if r.get("duration_ms") is not None], ".1f")
        rows.append(f"| {harness} | {sid} | {mode} | {len(rs)} | "
                    f"{sum(r['passed'] for r in rs)}/{len(rs)} | {mean([total_tokens(r) for r in ok], ',.0f')} | "
                    f"{costs} | {seconds} | {', '.join(models)} |")
    print("\n".join(rows))
    print("\nCost USD uses Claude Code's API price estimate. Subscription quota usage is unknown.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fixture")
    p.add_argument("dir")
    p.set_defaults(fn=lambda a: print(build_fixture(a.dir)) or 0)
    sub.add_parser("tier0").set_defaults(fn=cmd_tier0)
    p = sub.add_parser("run")
    p.add_argument("--harness", choices=["claude", "codex"], required=True)
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--only", nargs="+", choices=[s["id"] for s in SCENARIOS], help="scenario ids")
    p.add_argument("--nudge", action="store_true", help="tell the agent to use the skill (default: it must trigger itself)")
    p.add_argument("--out", default=str(HERE / "results" / "results.jsonl"))
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("report")
    p.add_argument("results")
    p.set_defaults(fn=cmd_report)
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except (OSError, ValueError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
