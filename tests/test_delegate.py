import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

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
        p.write_text(text, encoding="utf-8")
        return str(p)


class TestSize(Tmp):
    def test_totals_and_skips_vendor_dirs(self):
        self.write("a.txt", "x" * 400)
        self.write("node_modules/big.js", "x" * 40000)
        code, out, _ = run("size", str(self.root))
        self.assertEqual(code, 0)
        self.assertIn("~100\tTOTAL (1 files)", out)
        self.assertNotIn("node_modules", out)

    def test_missing_input_marks_partial_results(self):
        code, out, err = run("size", self.write("ok", "abcd"), str(self.root / "absent"))
        self.assertEqual(code, 1)
        self.assertIn("~1\tTOTAL", out)
        self.assertIn("absent", err)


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
        f = self.write("x.ts", "export async function load() {}\nconst add = (a, b) => a + b\n"
                       "class Foo {}\nlet x = 1\n  public static class Baz {}\npublicclass Fake {}\n")
        _, out, _ = run("outline", f)
        self.assertIn("1: export async function load", out)
        self.assertIn("2: const add", out)
        self.assertIn("3: class Foo", out)
        self.assertIn("5: public static class Baz", out)
        self.assertNotIn("Fake", out)
        self.assertNotIn("let x", out)

    def test_broken_python_falls_back(self):
        f = self.write("bad.py", "def ok():\n  pass\ndef broken(:\n")
        code, out, _ = run("outline", f)
        self.assertEqual(code, 0)
        self.assertIn("1: def ok", out)

    def test_conditional_definitions_and_bom(self):
        f = self.write("m.py", "\ufeffif active:\n    class A:\n        def go(self): pass\n")
        _, out, _ = run("outline", f)
        self.assertIn("2-3: class A", out)
        self.assertIn("3-3:   def go", out)

    def test_long_and_tilde_fences(self):
        f = self.write("r.md", "````md\n```\n# hidden\n````\n~~~\n## hidden\n~~~\n  ## Visible\n")
        _, out, _ = run("outline", f)
        self.assertNotIn("hidden", out)
        self.assertIn("8: ## Visible", out)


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

    def test_budget_favors_distinct_failures_and_zero_tail_omits_noise(self):
        log = "WARNING minor\nERROR E429\nERROR E401\nINFO private\n"
        _, out, _ = run("digest", "--max", "2", "--tail", "0", "--context", "0", stdin=log)
        self.assertIn("L2: ERROR E429", out)
        self.assertIn("L3: ERROR E401", out)
        self.assertNotIn("WARNING", out)
        self.assertNotIn("private", out)

    def test_negative_bounds_are_rejected(self):
        with self.assertRaises(SystemExit) as exc:
            run("digest", "--tail", "-1", stdin="")
        self.assertEqual(exc.exception.code, 2)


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

    def test_sparse_wildcards_preserve_order_and_report_only_absences(self):
        rows = '[{"x":[1]}, {}, {"x":[null]}, {"x":[]}, {"x":[5]}]'
        code, out, err = run("pick", "-", "*.x.0", stdin=rows)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["*.x.0"], [1, None, None, None, 5])
        self.assertIn("*.x.0: 2 missing", err)

    def test_invalid_json_is_a_cli_error(self):
        code, out, err = run("pick", "-", "id", stdin="{")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("line 1", err)

    def test_pipe_roundtrips_utf8(self):
        name = "été 漢字"
        proc = subprocess.run([sys.executable, delegate.__file__, "pick", "-", "name"],
                              input=json.dumps({"name": name}, ensure_ascii=False).encode(),
                              capture_output=True, check=True)
        self.assertEqual(json.loads(proc.stdout), {"name": name})


class TestCache(Tmp):
    def cache(self, *args, stdin=None):
        return run("cache", *args, "--root", str(self.root), stdin=stdin)

    def test_roundtrip_and_invalidation(self):
        src = self.write("src.py", "v1")
        other = self.write("other.py", "v1")
        self.assertEqual(self.cache("put", "map", "--src", src, "--src", other, stdin="RESULT")[0], 0)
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
        for secret in ("api_key = 'abcd1234efgh5678'", "ghp_" + "a" * 36, "-----BEGIN RSA PRIVATE KEY-----",
                       "Authorization: Bearer " + "x" * 24, "github_pat_" + "x" * 48):
            code, _, err = self.cache("put", "s", stdin=secret)
            self.assertEqual(code, 2, secret)
            self.assertIn("REFUSED", err)
        self.assertEqual(list((self.root / ".delegate" / "cache").glob("*.json")), [])

    def test_private_and_gitignored(self):
        self.cache("put", "k", stdin="v")
        entry = next((self.root / ".delegate" / "cache").glob("*.json"))
        self.assertTrue(entry.is_file())
        if os.name == "posix":  # Windows uses inherited ACLs.
            self.assertEqual(entry.stat().st_mode & 0o077, 0)
        self.assertEqual((self.root / ".delegate" / ".gitignore").read_text(), "*\n")

    def test_clear(self):
        unrelated = self.write(".delegate/cache/other.json", "{}")
        self.cache("put", "k", stdin="v")
        self.assertNotEqual(self.cache("clear", "k")[0], 0)
        self.assertNotEqual(self.cache("clear", "--src", unrelated)[0], 0)
        self.assertNotEqual(self.cache("clear", "--ttl", "0")[0], 0)
        self.assertIn("cleared 1", self.cache("clear")[1])
        self.assertTrue(Path(unrelated).is_file())

    def test_miss_and_refusal_do_not_write_or_echo_secret(self):
        self.assertEqual(self.cache("get", "missing")[0], 1)
        key = "ghp_" + "x" * 36
        code, out, err = self.cache("put", key, stdin="v")
        self.assertEqual(code, 2)
        self.assertNotIn(key, out + err)
        self.assertFalse((self.root / ".delegate").exists())

    def test_interrupted_write_keeps_previous_entry(self):
        self.cache("put", "k", stdin="original")
        with patch("os.replace", side_effect=OSError("interrupted")):
            self.assertNotEqual(self.cache("put", "k", stdin="next")[0], 0)
        self.assertEqual(self.cache("get", "k"), (0, "original", ""))
        self.assertEqual(len(list((self.root / ".delegate/cache").iterdir())), 1)

    def test_corrupt_entry_is_a_miss(self):
        self.cache("put", "k", stdin="v")
        path = next((self.root / ".delegate/cache").glob("*.json"))
        for invalid in ("{", "[]", "{}", '{"key":"other"}'):
            path.write_text(invalid)
            code, out, err = self.cache("get", "k")
            self.assertEqual((code, out), (1, ""))
            self.assertIn("MISS", err)


if __name__ == "__main__":
    unittest.main()
