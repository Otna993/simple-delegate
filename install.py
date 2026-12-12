#!/usr/bin/env python3
"""Build and install Delegate for each harness.

  python3 install.py build [--check]          regenerate the plugin's agent files from src/agents.json
  python3 install.py install TARGET [opts]    copy the skill and write subagents (claude, codex, opencode, antigravity)
  python3 install.py zip                      dist/delegate-skill.zip, for chat apps that accept skill uploads

Standard library only.
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent
PLUGIN = REPO / "plugins" / "simple-delegate"
SKILL = PLUGIN / "skills" / "delegate"
AGENTS = json.loads((REPO / "src" / "agents.json").read_text(encoding="utf-8"))

DEFAULT_MODELS = {
    "claude": {1: "haiku", 2: "sonnet"},
    "antigravity": {1: "flash_lite", 2: "flash"},
    "codex": {1: None, 2: None},  # inherit unless explicitly configured
    "opencode": {1: None, 2: None},  # detected from `opencode models`, see detect_opencode()
}

# (skills dir, agents dir) relative to the project root or to $HOME
PATHS = {
    "claude": {"project": (".claude/skills", ".claude/agents"), "user": (".claude/skills", ".claude/agents")},
    "codex": {"project": (".agents/skills", ".codex/agents"), "user": (".agents/skills", ".codex/agents")},
    "opencode": {"project": (".opencode/skills", ".opencode/agents"), "user": (".config/opencode/skills", ".config/opencode/agents")},
    "antigravity": {"project": (".agents/skills", ".agents/agents"), "user": (".gemini/config/skills", ".gemini/config/agents")},
}

PLUGIN_SCRIPT = {
    "claude": "${CLAUDE_PLUGIN_ROOT}/skills/delegate/scripts/delegate.py",
    # shortcut: default Antigravity user install only, use a plugin-root variable when available
    "antigravity": "${HOME}/.gemini/config/plugins/simple-delegate/skills/delegate/scripts/delegate.py",
}


# ---------------------------------------------------------------- renderers
def quoted(s):
    return json.dumps(s, ensure_ascii=False)  # YAML and TOML accept JSON-style strings


def render(harness, name, spec, model, script):
    body = spec["prompt"].replace("{SCRIPT}", script) + "\n"
    desc, access = spec["description"], spec["access"]
    if harness == "claude":
        head = [f"name: {name}", f"description: {quoted(desc)}"]
        if access != "edit":
            head += ["tools: Read, Grep, Glob, Bash", "disallowedTools: Edit, Write, NotebookEdit"]
        if model:
            head.append(f"model: {quoted(model)}")
        return f"{name}.md", "---\n" + "\n".join(head) + "\n---\n\n" + body
    if harness == "antigravity":
        tools = ["read_file", "run_command"] + (["edit_file", "write_file"] if access == "edit" else [])
        head = [f"name: {name}", f"description: {quoted(desc)}", "tools:"] + [f"  - {t}" for t in tools]
        head += ["mainAgent: false", "subagent: true", f"model: {quoted(model or 'inherit')}"]
        return f"{name}.md", "---\n" + "\n".join(head) + "\n---\n\n" + body
    if harness == "opencode":
        head = [f"description: {quoted(desc)}", "mode: subagent"]
        if model:
            head.append(f"model: {quoted(model)}")
        if access != "edit":
            head += ["permissions:", "  - action: edit", '    resource: "*"', "    effect: deny"]
        return f"{name}.md", "---\n" + "\n".join(head) + "\n---\n\n" + body
    if harness == "codex":
        if sys.platform == "win32":
            body += '\nIn Codex Desktop PowerShell, if python3 is unavailable, check for the bundled interpreter ' \
                    'and use `& "$PSHOME/../../python/python.exe"` when present.\n'
        lines = [
            f"name = {quoted(name.replace('-', '_'))}",
            f"description = {quoted(desc)}",
            f"developer_instructions = {quoted(body)}",
            f"model_reasoning_effort = {quoted('low' if spec['tier'] == 1 else 'medium')}",
        ]
        if model:
            lines.append(f"model = {quoted(model)}")
        if access == "read":
            lines.append('sandbox_mode = "read-only"')
        return f"{name.replace('-', '_')}.toml", "\n".join(lines) + "\n"
    raise ValueError(harness)


def agent_files(harness, models, script):
    return [render(harness, name, spec, models.get(spec["tier"]), script) for name, spec in AGENTS.items()]


# ---------------------------------------------------------------- build
def build_targets():
    return {
        PLUGIN / "claude-agents": agent_files("claude", DEFAULT_MODELS["claude"], PLUGIN_SCRIPT["claude"]),
        PLUGIN / "agents": agent_files("antigravity", DEFAULT_MODELS["antigravity"], PLUGIN_SCRIPT["antigravity"]),
    }


def cmd_build(args):
    stale = []
    for folder, files in build_targets().items():
        for fname, content in files:
            path = folder / fname
            if args.check:
                if not path.exists() or path.read_text(encoding="utf-8") != content:
                    stale.append(str(path.relative_to(REPO)))
            else:
                folder.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
                print(f"wrote {path.relative_to(REPO)}")
    if stale:
        print("out of date, run `python3 install.py build`:\n  " + "\n  ".join(stale))
        return 1
    return 0


# ---------------------------------------------------------------- install
def detect_opencode():
    """Pick the cheapest-looking model the user's OpenCode actually lists."""
    try:
        out = subprocess.run(["opencode", "models"], capture_output=True, encoding="utf-8",
                             errors="replace", timeout=30, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    models = re.findall(r"^\s*([\w.-]+/[\w.:@#/-]+)\s*$", out, re.M)
    for hint in ("haiku", "luna", "flash-lite", "flash", "mini", "nano"):
        for m in models:
            if hint in m.split("/", 1)[1].lower():
                return m
    return None


def skill_files():
    files = [p for p in sorted(SKILL.rglob("*")) if p.is_file() and "__pycache__" not in p.parts]
    for required in ("SKILL.md", "scripts/delegate.py"):
        if SKILL / required not in files:
            raise FileNotFoundError(f"missing skill file: {SKILL / required}")
    return files


def cmd_install(args):
    target, scope = args.target, args.scope
    base = (Path(args.project).expanduser() if scope == "project" else Path.home()).resolve()
    skills_rel, agents_rel = PATHS[target][scope]
    skill_dest = base / skills_rel / "delegate"
    agents_dest = base / agents_rel

    models = dict(DEFAULT_MODELS[target])
    if target == "opencode" and not args.tier1:
        models[1] = detect_opencode()
    if args.tier1:
        models[1] = args.tier1
    if args.tier2:
        models[2] = args.tier2

    files = agent_files(target, models, str(skill_dest / "scripts" / "delegate.py"))
    clashes = [p for p in [skill_dest] + [agents_dest / f for f, _ in files] if p.exists()]
    if clashes and not args.force:
        print("already exists (use --force to overwrite):\n  " + "\n  ".join(map(str, clashes)))
        return 1

    updates = {skill_dest / f.relative_to(SKILL): f.read_bytes() for f in skill_files()}
    updates.update({agents_dest / name: content.encode("utf-8") for name, content in files})
    for path in updates:
        if path.resolve() != path or (path.exists() and not path.is_file()):
            raise OSError(f"refusing linked or non-file destination: {path}")
        for parent in path.parents:
            if parent.exists() and not parent.is_dir():
                raise NotADirectoryError(str(parent))

    plan = [f"skill  -> {skill_dest}"] + [f"agent  -> {agents_dest / f}" for f, _ in files]
    print("\n".join(plan))
    for tier in (1, 2):
        print(f"tier {tier} model: {models.get(tier) or 'inherit (no cheaper model configured)'}")
    if args.dry_run:
        return 0

    # Replace only packaged files, keeping local additions and avoiding truncated updates.
    for path, data in updates.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            staged = Path(tmp) / "new"
            staged.write_bytes(data)
            staged.replace(path)
    print("done")
    return 0


# ---------------------------------------------------------------- zip
def cmd_zip(args):
    out = REPO / "dist" / "delegate-skill.zip"
    files = skill_files()
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        staged = Path(tmp) / out.name
        with zipfile.ZipFile(staged, "w", zipfile.ZIP_DEFLATED) as z:
            for f in files:
                z.write(f, Path("delegate") / f.relative_to(SKILL))
        staged.replace(out)
    print(f"wrote {out.relative_to(REPO)}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    p.add_argument("--check", action="store_true", help="fail if generated files are out of date")
    p.set_defaults(fn=cmd_build)
    p = sub.add_parser("install")
    p.add_argument("target", choices=sorted(PATHS))
    p.add_argument("--scope", choices=["project", "user"], default="project")
    p.add_argument("--project", default=".", help="project root for --scope project")
    p.add_argument("--tier1", help="model for scout and runner")
    p.add_argument("--tier2", help="model for worker")
    p.add_argument("--force", action="store_true", help="replace bundled files, keep unrelated files")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_install)
    p = sub.add_parser("zip")
    p.set_defaults(fn=cmd_zip)
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except OSError as exc:
        print(f"{args.cmd} failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.exit(main())
