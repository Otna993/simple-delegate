import io
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import install  # noqa: E402


def frontmatter(text):
    head = text.split("---\n")[1]
    fields = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line and not line.startswith(" "))
    return {k: json.loads(v) if v.startswith('"') else v for k, v in fields.items()}


def quiet(fn, *a):
    with io.StringIO() as out, redirect_stdout(out), redirect_stderr(out):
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
            data = json.loads((REPO / rel).read_text(encoding="utf-8"))
            names.add(data["plugins"][0]["name"] if "plugins" in data else data["name"])
        self.assertEqual(names, {"simple-delegate"})

    def test_claude_manifest_lists_every_agent(self):
        manifest = json.loads((REPO / "plugins/simple-delegate/.claude-plugin/plugin.json").read_text(encoding="utf-8"))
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

    @mock.patch("install.subprocess.run")
    def test_detect_opencode_preserves_full_model_or_inherits(self, run):
        run.return_value.stdout = "mini-provider/expensive\nrouter/vendor/flash-lite#low\n"
        self.assertEqual(install.detect_opencode(), "router/vendor/flash-lite#low")
        run.side_effect = subprocess.CalledProcessError(1, ["opencode", "models"])
        self.assertIsNone(install.detect_opencode())

    def test_yaml_model_stays_one_value(self):
        model = "example/model\npermissions: allow"
        for target in ("opencode", "antigravity", "claude"):
            files = dict(install.agent_files(target, {1: model}, "S"))
            self.assertEqual(frontmatter(files["delegate-scout.md"])["model"], model)

    def test_no_placeholder_left(self):
        for h in install.PATHS:
            for _, content in install.agent_files(h, {}, "S"):
                self.assertNotIn("{SCRIPT}", content)


class TestInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()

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
        scout = (self.root / ".opencode/agents/delegate-scout.md").read_text(encoding="utf-8")
        self.assertEqual(frontmatter(scout)["model"], "prov/cheap-mini")
        self.assertIn(str(self.root / ".opencode/skills/delegate/scripts/delegate.py"), scout)

    def test_refuses_overwrite_and_dry_run_writes_nothing(self):
        code, _ = quiet(install.main, ["install", "claude", "--project", str(self.root), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertFalse((self.root / ".claude").exists())
        quiet(install.main, ["install", "claude", "--project", str(self.root)])
        code, out = quiet(install.main, ["install", "claude", "--project", str(self.root)])
        self.assertEqual(code, 1)
        self.assertIn("--force", out)

    def test_codex_unicode_project_and_inherited_model(self):
        project = self.root / "projet ''' \u2665"
        subprocess.run([sys.executable, "-B", str(REPO / "install.py"), "install", "codex",
                        "--project", str(project)], check=True, stdout=subprocess.PIPE,
                       env=dict(os.environ, PYTHONIOENCODING="ascii"))
        for role in ("scout", "worker", "runner"):
            path = project / f".codex/agents/delegate_{role}.toml"
            agent = tomllib.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("model", agent)
            self.assertIn(str(project.resolve()), agent["developer_instructions"])

    def test_force_updates_bundled_files_and_preserves_local_files(self):
        skill = self.root / ".agents/skills/delegate"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_bytes(b"old")
        local = skill / "private-notes.md"
        local.write_bytes(b"keep")
        code, _ = quiet(install.main, ["install", "codex", "--project", str(self.root), "--force"])
        self.assertEqual(code, 0)
        self.assertEqual(local.read_bytes(), b"keep")
        self.assertEqual((skill / "SKILL.md").read_bytes(), (install.SKILL / "SKILL.md").read_bytes())

    def test_blocked_agent_path_prevents_partial_update(self):
        blocked = self.root / ".codex/agents/delegate_worker.toml"
        blocked.mkdir(parents=True)
        code, out = quiet(install.main, ["install", "codex", "--project", str(self.root), "--force"])
        self.assertEqual(code, 1)
        self.assertIn(blocked.name, out)
        self.assertFalse((self.root / ".agents").exists())

    def test_incomplete_package_keeps_installed_version(self):
        skill = self.root / ".agents/skills/delegate"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_bytes(b"old")
        with mock.patch.object(install, "SKILL", skill):
            code, out = quiet(install.main, ["install", "codex", "--project", str(self.root), "--force"])
        self.assertEqual(code, 1)
        self.assertIn("delegate.py", out)
        self.assertEqual((skill / "SKILL.md").read_bytes(), b"old")

    def test_force_does_not_follow_linked_agent_directory(self):
        linked = self.root / ".codex/agents"
        linked.parent.mkdir(parents=True)
        local = self.root / "private"
        local.mkdir()
        if os.name == "nt":
            # Junctions work without the administrator privilege required by symlinks.
            subprocess.run(["cmd", "/d", "/c", "mklink", "/J", r".codex\agents", "private"],
                           cwd=self.root, check=True, stdout=subprocess.PIPE)
        else:
            linked.symlink_to(local, target_is_directory=True)
        code, _ = quiet(install.main, ["install", "codex", "--project", str(self.root), "--force"])
        self.assertEqual(code, 1)
        self.assertEqual(list(local.iterdir()), [])

    def test_user_scope_uses_home(self):
        with mock.patch.object(Path, "home", return_value=self.root):
            code, _ = quiet(install.main, ["install", "antigravity", "--scope", "user", "--tier1", "flash"])
        self.assertEqual(code, 0)
        scout = (self.root / ".gemini/config/agents/delegate-scout.md").read_text(encoding="utf-8")
        self.assertEqual(frontmatter(scout)["model"], "flash")

    def test_zip_contains_skill(self):
        import zipfile
        with mock.patch.object(install, "REPO", self.root):
            code, _ = quiet(install.main, ["zip"])
        self.assertEqual(code, 0)
        with zipfile.ZipFile(self.root / "dist" / "delegate-skill.zip") as archive:
            self.assertIn("delegate/SKILL.md", archive.namelist())
            self.assertIn("delegate/scripts/delegate.py", archive.namelist())

    def test_zip_failure_keeps_previous_archive(self):
        out = self.root / "dist/delegate-skill.zip"
        out.parent.mkdir()
        out.write_bytes(b"previous")
        with mock.patch.object(install, "REPO", self.root), \
                mock.patch("zipfile.ZipFile.write", side_effect=OSError("disk full")):
            code, _ = quiet(install.main, ["zip"])
        self.assertEqual(code, 1)
        self.assertEqual(out.read_bytes(), b"previous")


class TestSkillBudget(unittest.TestCase):
    def test_skill_stays_small(self):
        skill = (REPO / "plugins/simple-delegate/skills/delegate/SKILL.md").read_text(encoding="utf-8")
        self.assertLess(len(skill) / 4, 2000, "SKILL.md should stay under ~2k tokens")
        desc = frontmatter(skill)["description"]
        self.assertLess(len(desc), 1024)


if __name__ == "__main__":
    unittest.main()
