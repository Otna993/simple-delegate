import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "plugins" / "simple-delegate" / "skills" / "delegate" / "scripts"))
import delegate  # noqa: E402


def run(*argv, stdin=None):
    out, err = io.StringIO(), io.StringIO()
    old = sys.stdin
    if stdin is not None:
        sys.stdin = io.StringIO(stdin)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = delegate.main(list(argv))
    finally:
        sys.stdin = old
    return code, out.getvalue(), err.getvalue()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)

    def tearDown(self):
        self.dir.cleanup()

    def write(self, name, text):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return str(p)


class TestSize(Tmp):
    def test_totals_and_skips_vendor_dirs(self):
        self.write("a.txt", "x" * 400)
        self.write("node_modules/big.js", "x" * 40000)
        code, out, _ = run("size", str(self.root))
        self.assertEqual(code, 0)
        self.assertIn("~100\tTOTAL (1 files)", out)
        self.assertNotIn("node_modules", out)


class TestOutline(Tmp):
    def test_python_uses_ast_ranges(self):
        f = self.write("m.py", "import os\n\nclass A:\n    def run(self):\n        pass\n\nasync def go():\n    return 1\n")
        _, out, _ = run("outline", f)
        self.assertIn("3-5: class A", out)
        self.assertIn("4-5:   def run", out)
        self.assertIn("7-8: def go", out)

    def test_markdown_ignores_code_fences(self):
        f = self.write("r.md", "# Title\ntext\n```\n# not a heading\n```\n## Sub\n")
        _, out, _ = run("outline", f)
        self.assertIn("1: # Title", out)
        self.assertIn("6: ## Sub", out)
        self.assertNotIn("not a heading", out)

    def test_generic_languages(self):
        f = self.write("x.ts", "export async function load() {}\nconst add = (a, b) => a + b\nclass Foo {}\nlet x = 1\n")
        _, out, _ = run("outline", f)
        self.assertIn("1: export async function load", out)
        self.assertIn("2: const add", out)
        self.assertIn("3: class Foo", out)
        self.assertNotIn("let x", out)

    def test_broken_python_falls_back(self):
        f = self.write("bad.py", "def ok():\n  pass\ndef broken(:\n")
        code, out, _ = run("outline", f)
        self.assertEqual(code, 0)
        self.assertIn("1: def ok", out)


class TestDigest(Tmp):
    def test_groups_repeated_errors_and_keeps_tail(self):
        log = "\n".join([f"INFO step {i}" for i in range(500)] + ["ERROR timeout after 30s"] * 3
                        + ["ERROR timeout after 31s", "FAILED tests/test_pay.py::test_refund - AssertionError", "done"])
        _, out, _ = run("digest", "-", stdin=log)
        self.assertIn("(x4): ERROR timeout after 30s", out)
        self.assertIn("test_refund", out)
        self.assertIn("done", out)
        self.assertLess(len(out), len(log) / 5)

    def test_strips_ansi(self):
        _, out, _ = run("digest", "-", "--tail", "0", stdin="\x1b[31mError: boom\x1b[0m\n")
        self.assertIn("Error: boom", out)
        self.assertNotIn("\x1b", out)


class TestPick(Tmp):
    def setUp(self):
        super().setUp()
        self.f = self.write("d.json", json.dumps({"a": {"b": [{"c": 1, "d": "x" * 500}, {"c": 2}]}, "z": True}))

    def test_paths_and_wildcards(self):
        _, out, _ = run("pick", self.f, "a.b.0.c", "a.b.*.c", "missing.key", "--compact")
        self.assertEqual(json.loads(out), {"a.b.0.c": 1, "a.b.*.c": [1, 2], "missing.key": None})

    def test_long_strings_are_clipped(self):
        _, out, _ = run("pick", self.f, "a.b.0.d", "--max-str", "10")
        self.assertIn("(+490 chars)", out)

    def test_keys_shows_shape(self):
        _, out, _ = run("pick", self.f, "--keys")
        self.assertIn("a.b\tarray(2)", out)
        self.assertIn("z\tbool", out)


class TestCache(Tmp):
    def cache(self, *args, stdin=None):
        return run("cache", *args, "--root", str(self.root), stdin=stdin)

    def test_roundtrip_and_invalidation(self):
        src = self.write("src.py", "v1")
        self.assertEqual(self.cache("put", "map", "--src", src, stdin="RESULT")[0], 0)
        self.assertEqual(self.cache("get", "map"), (0, "RESULT", ""))
        Path(src).write_text("v2")
        code, _, err = self.cache("get", "map")
        self.assertEqual(code, 1)
        self.assertIn("stale (src.py changed)", err)

    def test_miss_and_ttl(self):
        self.assertIn("absent", self.cache("get", "nope")[2])
        self.cache("put", "t", "--ttl", "1", stdin="v")
        entry = next((self.root / ".delegate" / "cache").glob("*.json"))
        data = json.loads(entry.read_text())
        data["created"] -= 10
        entry.write_text(json.dumps(data))
        self.assertIn("expired", self.cache("get", "t")[2])

    def test_refuses_secrets(self):
        for secret in ("api_key = 'abcd1234efgh5678'", "ghp_" + "a" * 36, "-----BEGIN RSA PRIVATE KEY-----"):
            code, _, err = self.cache("put", "s", stdin=secret)
            self.assertEqual(code, 2, secret)
            self.assertIn("REFUSED", err)
        self.assertEqual(list((self.root / ".delegate" / "cache").glob("*.json")), [])

    def test_private_and_gitignored(self):
        self.cache("put", "k", stdin="v")
        entry = next((self.root / ".delegate" / "cache").glob("*.json"))
        self.assertEqual(entry.stat().st_mode & 0o077, 0)
        self.assertEqual((self.root / ".delegate" / ".gitignore").read_text(), "*\n")

    def test_clear(self):
        self.cache("put", "k", stdin="v")
        self.assertIn("cleared 1", self.cache("clear")[1])


if __name__ == "__main__":
    unittest.main()
