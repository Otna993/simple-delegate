import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bench"))
import bench  # noqa: E402


class TestFixtureGroundTruth(unittest.TestCase):
    """The scenario answers must match what the fixture really contains."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = bench.build_fixture(Path(cls.tmp.name) / "fx")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def answer(self, sid, text):
        sc = next(s for s in bench.SCENARIOS if s["id"] == sid)
        return bench.check_scenario(sc, text, self.root)

    def test_find_def(self):
        lines = (self.root / "src/billing/billing_3.py").read_text().splitlines()
        line = next(i for i, l in enumerate(lines, 1) if l.startswith("def compute_refund"))
        self.assertTrue(self.answer("find-def", f"src/billing/billing_3.py:{line}"))
        self.assertTrue(self.answer("find-def", rf"src\billing\billing_3.py:{line}"))
        self.assertFalse(self.answer("find-def", f"src/billing/billing_3.py:{line + 1}"))

    def test_fixture_refuses_to_delete_existing_data(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "notes"
            file.write_text("keep")
            with self.assertRaises(ValueError):
                bench.build_fixture(d)
            self.assertEqual(file.read_text(), "keep")

    def test_counts(self):
        todos = sum(f.read_text().count("TODO") for f in (self.root / "src").rglob("*.py"))
        self.assertTrue(self.answer("todo-count", f"There are {todos}."))
        files = len(list((self.root / "src").rglob("*.py")))
        log_lines = len((self.root / "logs/test.log").read_text().splitlines())
        self.assertTrue(self.answer("multi-lookup", f"(a) {files} (b) 601 (c) {log_lines}"))
        self.assertFalse(self.answer("multi-lookup", "(a) 64 (b) 600 (c) 6014"))
        self.assertFalse(self.answer("multi-lookup", "(a) 601 (b) 64 (c) 6014"))

    def test_log_and_json(self):
        self.assertTrue(self.answer("failing-test", "tests/test_refunds.py::test_partial_refund: expected 42.5, got 40.0"))
        self.assertTrue(self.answer("json-value", "7500 ms"))
        self.assertFalse(self.answer("json-value", "17500 ms"))
        self.assertFalse(self.answer("failing-test", "test_partial_refund expected 42.5, got 41.0"))

    def test_rename_check(self):
        sc = next(s for s in bench.SCENARIOS if s["id"] == "rename")
        self.assertFalse(bench.check_scenario(sc, "", self.root))  # not renamed yet
        for f in (self.root / "src").rglob("*.py"):
            f.write_text(f.read_text().replace("legacy_tax_rate", "tax_rate"))
        self.assertTrue(bench.check_scenario(sc, "", self.root))
        f.write_text(f.read_text() + "# extra change\n")
        self.assertFalse(bench.check_scenario(sc, "", self.root))

    def test_tier0_keeps_answers(self):
        out = subprocess.run([sys.executable, str(REPO / "bench/bench.py"), "tier0"],
                             capture_output=True, text=True, check=True).stdout
        self.assertNotIn("| NO |", out)

    def test_lost_answer_fails_benchmark(self):
        with mock.patch.object(bench, "t0", return_value=""), mock.patch("builtins.print"):
            self.assertEqual(bench.main(["tier0"]), 1)

    def test_count_tokens_without_double_counting_or_guessing_missing_usage(self):
        codex = {"input_tokens": 700, "cached_input_tokens": 500, "output_tokens": 75, "reasoning_output_tokens": 50}
        claude = {"inputTokens": 100, "cacheReadInputTokens": 500, "cacheCreationInputTokens": 100, "outputTokens": 75}
        for usage in (codex, claude):
            self.assertEqual(bench.total_tokens({"models": {"model": usage}}), 775)
        self.assertIsNone(bench.total_tokens({"models": {}}))

    def test_failed_cli_does_not_pass_for_a_completed_answer(self):
        with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", "error")):
            for fn in (bench.run_claude, bench.run_codex):
                with self.assertRaises(RuntimeError):
                    fn("prompt", self.root, False, False)

    def test_codex_sandbox_error_is_not_a_wrong_answer(self):
        events = [
            {"type": "item.completed", "item": {"type": "command_execution", "status": "failed", "exit_code": -1}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "No runtime available"}},
            {"type": "turn.completed", "usage": {"input_tokens": 10}},
        ]
        stdout = "\n".join(map(json.dumps, events))
        with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout, "")):
            with self.assertRaisesRegex(RuntimeError, "No runtime available"):
                bench.run_codex("prompt", self.root, False, False)

    def test_unavailable_runtime_stops_after_first_attempt(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print"):
            out = Path(d) / "results.jsonl"
            with mock.patch.object(bench, "run_codex", side_effect=bench.RuntimeUnavailable("offline")) as run:
                status = bench.main(["run", "--harness", "codex", "--runs", "3", "--out", str(out)])
            self.assertEqual(status, 1)
            self.assertEqual(run.call_count, 1)
            self.assertTrue(json.loads(out.read_text())["blocked"])

    def test_report_separates_harnesses_and_nudges(self):
        records = [dict(harness=h, scenario="search", delegate=True, nudged=n, passed=True)
                   for h, n in [("claude", False), ("codex", False), ("codex", True)]]
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print") as output:
            path = Path(d) / "results.jsonl"
            path.write_text("\n".join(map(json.dumps, records)))
            self.assertEqual(bench.main(["report", str(path)]), 0)
        table = output.call_args_list[0].args[0]
        for harness, mode in [("claude", "delegate"), ("codex", "delegate"), ("codex", "nudged")]:
            self.assertIn(f"| {harness} | search | {mode} | 1 | 1/1 | n/a | n/a | n/a |", table)


if __name__ == "__main__":
    unittest.main()
