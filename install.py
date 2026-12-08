#!/usr/bin/env python3
"""Build and install Delegate for each harness.

  python3 install.py build [--check]          regenerate the plugin's agent files from src/agents.json
  python3 install.py install TARGET [opts]    copy the skill and write subagents (claude, codex, opencode, antigravity)
  python3 install.py zip                      dist/delegate-skill.zip, for chat apps that accept skill uploads

Standard library only.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent
PLUGIN = REPO / "plugins" / "simple-delegate"
SKILL = PLUGIN / "skills" / "delegate"
AGENTS = json.loads((REPO / "src" / "agents.json").read_text())

DEFAULT_MODELS = {
    "claude": {1: "haiku", 2: "sonnet"},
    "antigravity": {1: "flash_lite", 2: "flash"},
    "codex": {1: "gpt-6-luna", 2: None},  # tier 2 inherits unless --tier2 is given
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
    # shortcut: Antigravity has no plugin-root variable; this is where `agy plugin install` puts user plugins
    "antigravity": "~/.gemini/config/plugins/simple-delegate/skills/delegate/scripts/delegate.py",
}


# ---------------------------------------------------------------- renderers
def yaml_str(s):
    return json.dumps(s, ensure_ascii=False)  # JSON strings are valid YAML scalars


def render(harness, name, spec, model, script):
    body = spec["prompt"].replace("{SCRIPT}", script) + "\n"
    desc, access = spec["description"], spec["access"]
    if harness == "claude":
        head = [f"name: {name}", f"description: {yaml_str(desc)}"]
        if access != "edit":
            head += ["tools: Read, Grep, Glob, Bash", "disallowedTools: Edit, Write, NotebookEdit"]
        if model:
            head.append(f"model: {model}")
        return f"{name}.md", "---\n" + "\n".join(head) + "\n---\n\n" + body
    if harness == "antigravity":
        tools = ["read_file", "run_command"] + (["edit_file", "write_file"] if access == "edit" else [])
        head = [f"name: {name}", f"description: {yaml_str(desc)}", "tools:"] + [f"  - {t}" for t in tools]
        head += ["mainAgent: false", "subagent: true", f"model: {model or 'inherit'}"]
        return f"{name}.md", "---\n" + "\n".join(head) + "\n---\n\n" + body
    if harness == "opencode":
        head = [f"description: {yaml_str(desc)}", "mode: subagent"]
        if model:
            head.append(f"model: {model}")
        if access != "edit":
            head += ["permissions:", "  - action: edit", '    resource: "*"', "    effect: deny"]
        return f"{name}.md", "---\n" + "\n".join(head) + "\n---\n\n" + body
    if harness == "codex":
        lines = [
            f"name = {json.dumps(name.replace('-', '_'))}",
            f"description = {json.dumps(desc)}",
            f"developer_instructions = '''\n{body}'''",
            f"model_reasoning_effort = {json.dumps('low' if spec['tier'] == 1 else 'medium')}",
        ]
        if model:
            lines.append(f"model = {json.dumps(model)}")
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
                if not path.exists() or path.read_text() != content:
                    stale.append(str(path.relative_to(REPO)))
            else:
                folder.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
                print(f"wrote {path.relative_to(REPO)}")
    if stale:
        print("out of date, run `python3 install.py build`:\n  " + "\n  ".join(stale))
        return 1
    return 0


# ---------------------------------------------------------------- install
def detect_opencode():
    """Pick the cheapest-looking model the user's OpenCode actually lists."""
    try:
        out = subprocess.run(["opencode", "models"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    models = re.findall(r"^\s*([\w.-]+/[\w.:@-]+)", out, re.M)
    for hint in ("haiku", "luna", "flash-lite", "flash", "mini", "nano"):
        for m in models:
            if hint in m.lower():
                return m
    return None


def cmd_install(args):
    target, scope = args.target, args.scope
    base = Path(args.project).resolve() if scope == "project" else Path.home()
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

    plan = [f"skill  -> {skill_dest}"] + [f"agent  -> {agents_dest / f}" for f, _ in files]
    print("\n".join(plan))
    for tier in (1, 2):
        print(f"tier {tier} model: {models.get(tier) or 'inherit (no cheaper model configured)'}")
    if args.dry_run:
        return 0

    if skill_dest.exists():
        shutil.rmtree(skill_dest)
    shutil.copytree(SKILL, skill_dest, ignore=shutil.ignore_patterns("__pycache__"))
    agents_dest.mkdir(parents=True, exist_ok=True)
    for fname, content in files:
        (agents_dest / fname).write_text(content)
    print("done")
    return 0


# ---------------------------------------------------------------- zip
def cmd_zip(args):
    out = REPO / "dist" / "delegate-skill.zip"
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(SKILL.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                z.write(f, Path("delegate") / f.relative_to(SKILL))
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
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_install)
    p = sub.add_parser("zip")
    p.set_defaults(fn=cmd_zip)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
