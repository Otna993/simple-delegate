import io
import json
import os
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import install  # noqa: E402


def frontmatter(text):
    head = text.split("---\n")[1]
    return dict(line.split(": ", 1) for line in head.splitlines() if ": " in line and not line.startswith(" "))


def quiet(fn, *a):
    with redirect_stdout(io.StringIO()) as out:
        code = fn(*a)
    return code, out.getvalue()


class TestBuild(unittest.TestCase):
    def test_generated_plugin_files_are_in_sync(self):
        self.assertEqual(quiet(install.main, ["build", "--check"])[0], 0)

    def test_manifests_are_valid_json_with_one_name(self):
        names = set()
        for rel in [".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json",
                    "plugins/simple-delegate/.claude-plugin/plugin.json",
                    "plugins/simple-delegate/.codex-plugin/plugin.json",
                    "plugins/simple-delegate/.antigravity-plugin/plugin.json"]:
            data = json.loads((REPO / rel).read_text())
            names.add(data["plugins"][0]["name"] if "plugins" in data else data["name"])
        self.assertEqual(names, {"simple-delegate"})

    def test_claude_manifest_lists_every_agent(self):
        manifest = json.loads((REPO / "plugins/simple-delegate/.claude-plugin/plugin.json").read_text())
        listed = {Path(p).stem for p in manifest["agents"]}
        self.assertEqual(listed, set(install.AGENTS))


class TestRender(unittest.TestCase):
    def test_claude_tiers_and_tool_limits(self):
        files = dict(install.agent_files("claude", install.DEFAULT_MODELS["claude"], "S"))
        scout = frontmatter(files["delegate-scout.md"])
        self.assertEqual(scout["model"], "haiku")
        self.assertIn("Edit", scout["disallowedTools"])
        worker = frontmatter(files["delegate-worker.md"])
        self.assertEqual(worker["model"], "sonnet")
        self.assertNotIn("tools", worker)

    def test_antigravity_tiers(self):
        files = dict(install.agent_files("antigravity", install.DEFAULT_MODELS["antigravity"], "S"))
        self.assertEqual(frontmatter(files["delegate-runner.md"])["model"], "flash_lite")
        self.assertIn("edit_file", files["delegate-worker.md"])
        self.assertNotIn("edit_file", files["delegate-scout.md"])

    def test_codex_toml_parses(self):
        files = dict(install.agent_files("codex", {1: "gpt-6-luna", 2: None}, "/x/delegate.py"))
        scout = tomllib.loads(files["delegate_scout.toml"])
        self.assertEqual(scout["name"], "delegate_scout")
        self.assertEqual(scout["model"], "gpt-6-luna")
        self.assertIn("/x/delegate.py", scout["developer_instructions"])
        self.assertNotIn("model", tomllib.loads(files["delegate_worker.toml"]))

    def test_opencode_omits_model_when_unknown(self):
        files = dict(install.agent_files("opencode", {1: None, 2: None}, "S"))
        self.assertNotIn("model:", files["delegate-scout.md"])
        self.assertIn("effect: deny", files["delegate-scout.md"])
        self.assertNotIn("effect: deny", files["delegate-worker.md"])

    def test_no_placeholder_left(self):
        for h in install.PATHS:
            for _, content in install.agent_files(h, {}, "S"):
                self.assertNotIn("{SCRIPT}", content)


class TestInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_project_install_all_targets(self):
        for target in install.PATHS:
            with mock.patch.object(install, "detect_opencode", return_value="prov/cheap-mini"):
                code, _ = quiet(install.main, ["install", target, "--project", str(self.root), "--force"])
            self.assertEqual(code, 0, target)
            skills, agents = install.PATHS[target]["project"]
            self.assertTrue((self.root / skills / "delegate" / "SKILL.md").exists(), target)
            self.assertEqual(len(list((self.root / agents).glob("delegate*"))), 3, target)
        scout = (self.root / ".opencode/agents/delegate-scout.md").read_text()
        self.assertIn("model: prov/cheap-mini", scout)
        self.assertIn(str(self.root / ".opencode/skills/delegate/scripts/delegate.py"), scout)

    def test_refuses_overwrite_and_dry_run_writes_nothing(self):
        code, _ = quiet(install.main, ["install", "claude", "--project", str(self.root), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertFalse((self.root / ".claude").exists())
        quiet(install.main, ["install", "claude", "--project", str(self.root)])
        code, out = quiet(install.main, ["install", "claude", "--project", str(self.root)])
        self.assertEqual(code, 1)
        self.assertIn("--force", out)

    def test_user_scope_uses_home(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.root)}):
            quiet(install.main, ["install", "antigravity", "--scope", "user", "--tier1", "flash"])
        self.assertIn("model: flash\n", (self.root / ".gemini/config/agents/delegate-scout.md").read_text())

    def test_zip_contains_skill(self):
        import zipfile
        quiet(install.main, ["zip"])
        names = zipfile.ZipFile(REPO / "dist" / "delegate-skill.zip").namelist()
        self.assertIn("delegate/SKILL.md", names)
        self.assertIn("delegate/scripts/delegate.py", names)


class TestSkillBudget(unittest.TestCase):
    def test_skill_stays_small(self):
        skill = (REPO / "plugins/simple-delegate/skills/delegate/SKILL.md").read_text()
        self.assertLess(len(skill) / 4, 2000, "SKILL.md should stay under ~2k tokens")
        desc = frontmatter(skill)["description"]
        self.assertLess(len(desc), 1024)


if __name__ == "__main__":
    unittest.main()
