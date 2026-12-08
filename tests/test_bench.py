import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

    def test_counts(self):
        todos = sum(f.read_text().count("TODO") for f in (self.root / "src").rglob("*.py"))
        self.assertTrue(self.answer("todo-count", f"There are {todos}."))
        files = len(list((self.root / "src").rglob("*.py")))
        log_lines = len((self.root / "logs/test.log").read_text().splitlines())
        self.assertTrue(self.answer("multi-lookup", f"(a) {files} (b) 601 (c) {log_lines}"))
        self.assertFalse(self.answer("multi-lookup", "(a) 64 (b) 600 (c) 6014"))

    def test_log_and_json(self):
        self.assertTrue(self.answer("failing-test", "tests/test_refunds.py::test_partial_refund: expected 42.5, got 40.0"))
        self.assertTrue(self.answer("json-value", "7500 ms"))

    def test_rename_check(self):
        sc = next(s for s in bench.SCENARIOS if s["id"] == "rename")
        self.assertFalse(bench.check_scenario(sc, "", self.root))  # not renamed yet
        for f in (self.root / "src").rglob("*.py"):
            f.write_text(f.read_text().replace("legacy_tax_rate", "tax_rate"))
        self.assertTrue(bench.check_scenario(sc, "", self.root))

    def test_tier0_keeps_answers(self):
        out = subprocess.run([sys.executable, str(REPO / "bench/bench.py"), "tier0"],
                             capture_output=True, text=True, check=True).stdout
        self.assertNotIn("| NO |", out)


if __name__ == "__main__":
    unittest.main()
