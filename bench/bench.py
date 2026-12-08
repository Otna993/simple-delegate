#!/usr/bin/env python3
"""Benchmarks: with vs without Delegate.

  python3 bench/bench.py fixture DIR                  build the deterministic test repo
  python3 bench/bench.py tier0                        offline: raw read vs T0 output, tokens and answer kept
  python3 bench/bench.py run --harness claude|codex   live: runs every scenario with and without Delegate
  python3 bench/bench.py report RESULTS.jsonl         markdown table from live runs

Live runs use your own CLI login (subscription), not a paid API key.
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
def build_fixture(root):
    rnd = random.Random(42)
    root = Path(root)
    if root.exists():
        shutil.rmtree(root)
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
            path = root / "src" / mod / f"{mod}_{i}.py"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(lines) + "\n")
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
    subprocess.run(["git", "init", "-q"], cwd=root, check=False)
    return root


# ---------------------------------------------------------------- tier0 (offline)
def t0(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, check=True).stdout


def cmd_tier0(args):
    with tempfile.TemporaryDirectory() as d:
        root = build_fixture(Path(d) / "fx")
        cases = [
            ("find compute_refund (outline vs full file)", root / "src/billing/billing_3.py",
             lambda p: t0("outline", str(p)), r"def compute_refund"),
            ("failing test in a 6k-line log (digest vs log)", root / "logs/test.log",
             lambda p: t0("digest", str(p)), r"test_partial_refund"),
            ("one value in a big JSON (pick vs file)", root / "config/services.json",
             lambda p: t0("pick", str(p), "services.payment.timeout_ms"), r"7500"),
        ]
        rows = ["| Case | Raw tokens | T0 tokens | Saved | Answer kept | T0 time |", "|---|---:|---:|---:|:-:|---:|"]
        for name, path, fn, check in cases:
            raw = path.read_text()
            start = time.perf_counter()
            out = fn(path)
            ms = (time.perf_counter() - start) * 1000
            kept = bool(re.search(check, out)) and bool(re.search(check, raw))
            rows.append(f"| {name} | {tok(raw):,} | {tok(out):,} | {1 - tok(out) / tok(raw):.1%} | "
                        f"{'yes' if kept else 'NO'} | {ms:.0f} ms |")
        print("\n".join(rows))
        skill = (PLUGIN / "skills/delegate/SKILL.md").read_text()
        print(f"\nSkill cost when loaded: SKILL.md ~{tok(skill):,} tokens "
              f"(references/harnesses.md ~{tok((PLUGIN / 'skills/delegate/references/harnesses.md').read_text()):,} more, only on demand).")
    return 0


# ---------------------------------------------------------------- live runs
def check_scenario(sc, answer, workdir):
    if "answer_regex" in sc and not re.search(sc["answer_regex"], answer or "", re.I | re.S):
        return False
    if "check_cmd" in sc:
        return subprocess.run(sc["check_cmd"], shell=True, cwd=workdir).returncode == 0
    return True


def run_claude(prompt, workdir, delegate, nudge):
    cmd = ["claude", "-p", prompt, "--output-format", "json",
           "--allowedTools", "Read,Grep,Glob,Bash,Edit,Write,Agent"]
    if delegate:
        cmd += ["--plugin-dir", str(PLUGIN)]
        if nudge:
            cmd += ["--append-system-prompt", "Apply the simple-delegate:delegate skill to this task."]
    out = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, timeout=1800)
    data = json.loads(out.stdout)
    if data.get("is_error"):
        raise RuntimeError(data.get("result"))
    models = {m: {k: v for k, v in u.items() if isinstance(v, (int, float))}
              for m, u in (data.get("modelUsage") or {}).items()}
    return {"answer": data.get("result", ""), "cost_usd": data.get("total_cost_usd"),
            "duration_ms": data.get("duration_ms"), "turns": data.get("num_turns"), "models": models}


def run_codex(prompt, workdir, delegate, nudge):
    if delegate:
        subprocess.run([sys.executable, str(REPO / "install.py"), "install", "codex", "--project", str(workdir),
                        "--force"], check=True, capture_output=True)
        if nudge:
            prompt = "Use the delegate skill. " + prompt
    start = time.time()
    out = subprocess.run(["codex", "exec", "--json", "--skip-git-repo-check", "--sandbox", "workspace-write", prompt],
                         cwd=workdir, capture_output=True, text=True, timeout=1800)
    usage, answer = {}, ""
    for line in out.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "turn.completed":
            for k, v in (ev.get("usage") or {}).items():
                usage[k] = usage.get(k, 0) + v
        item = ev.get("item") or {}
        if item.get("type") == "agent_message":
            answer = item.get("text", answer)
    return {"answer": answer, "cost_usd": None, "duration_ms": int((time.time() - start) * 1000),
            "turns": None, "models": {"(all)": usage}}


def cmd_run(args):
    runner = {"claude": run_claude, "codex": run_codex}[args.harness]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    picked = [s for s in SCENARIOS if not args.only or s["id"] in args.only]
    with out.open("a") as f, tempfile.TemporaryDirectory() as d:
        for sc in picked:
            for rep in range(args.runs):
                for delegate in (False, True):
                    work = build_fixture(Path(d) / "fx")
                    try:
                        rec = runner(sc["prompt"], work, delegate, args.nudge)
                        rec["passed"] = check_scenario(sc, rec["answer"], work)
                    except Exception as e:  # keep going; a failed run is data too
                        rec = {"error": repr(e), "passed": False}
                    rec.update(harness=args.harness, scenario=sc["id"], delegate=delegate, rep=rep)
                    rec.pop("answer", None)
                    f.write(json.dumps(rec) + "\n")
                    f.flush()
                    print(f"{sc['id']} rep{rep} {'delegate' if delegate else 'baseline'}: "
                          f"{'pass' if rec['passed'] else 'FAIL'} {rec.get('cost_usd') or ''} {rec.get('error', '')}")
    print(f"results appended to {out}")
    return 0


def total_tokens(rec):
    return sum(v for u in rec.get("models", {}).values() for k, v in u.items()
               if "token" in k.lower() and "cost" not in k.lower())


def cmd_report(args):
    recs = [json.loads(l) for l in Path(args.results).read_text().splitlines() if l.strip()]
    rows = ["| Scenario | Mode | Runs | Pass | Tokens (mean) | Cost USD (mean) | Time s (mean) | Models used |",
            "|---|---|---:|---:|---:|---:|---:|---|"]
    for sid in sorted({r["scenario"] for r in recs}):
        for delegate in (False, True):
            rs = [r for r in recs if r["scenario"] == sid and r["delegate"] == delegate]
            if not rs:
                continue
            ok = [r for r in rs if "error" not in r]
            mean = lambda xs: statistics.mean(xs) if xs else float("nan")  # noqa: E731
            costs = [r["cost_usd"] for r in ok if r.get("cost_usd") is not None]
            models = sorted({m for r in ok for m in r.get("models", {})})
            rows.append(f"| {sid} | {'delegate' if delegate else 'baseline'} | {len(rs)} | "
                        f"{sum(r['passed'] for r in rs)}/{len(rs)} | {mean([total_tokens(r) for r in ok]):,.0f} | "
                        f"{mean(costs):.4f} | {mean([r['duration_ms'] / 1000 for r in ok if r.get('duration_ms')]):.1f} | "
                        f"{', '.join(models)} |")
    print("\n".join(rows))
    print("\nCost USD is Claude Code's own estimate at API prices; with a subscription it is the best "
          "available proxy for quota use, since quota is weighted by model the same way.")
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
    p.add_argument("--only", nargs="*", help="scenario ids")
    p.add_argument("--nudge", action="store_true", help="tell the agent to use the skill (default: it must trigger itself)")
    p.add_argument("--out", default=str(HERE / "results" / "results.jsonl"))
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("report")
    p.add_argument("results")
    p.set_defaults(fn=cmd_report)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
