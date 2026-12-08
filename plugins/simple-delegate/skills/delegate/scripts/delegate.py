#!/usr/bin/env python3
"""Delegate tier-0 toolkit: deterministic helpers that keep raw data out of an agent's context.

Commands: size, outline, digest, pick, cache. Standard library only.
"""
import argparse
import ast
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import Counter

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".delegate", "dist", "build", ".next", "target"}


def tokens(n_bytes):
    # shortcut: ~4 bytes per token, good enough to decide; use a real tokenizer for billing-grade numbers
    return math.ceil(n_bytes / 4)


def read_text(path):
    if path in (None, "-"):
        return sys.stdin.read()
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


# ---------------------------------------------------------------- size
def iter_files(path):
    if os.path.isfile(path):
        yield path
        return
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            yield os.path.join(root, name)


def cmd_size(args):
    rows = []
    for p in args.paths:
        if not os.path.exists(p):
            print(f"missing\t{p}", file=sys.stderr)
            continue
        rows += [(os.path.getsize(f), f) for f in iter_files(p) if not os.path.islink(f)]
    rows.sort(reverse=True)
    for size, f in rows[: args.limit]:
        print(f"~{tokens(size)}\t{f}")
    if len(rows) > args.limit:
        print(f"... {len(rows) - args.limit} more files")
    print(f"~{tokens(sum(s for s, _ in rows))}\tTOTAL ({len(rows)} files)")


# ---------------------------------------------------------------- outline
GENERIC = re.compile(
    r"^\s*(export\s+)?(default\s+)?(pub(\(\w+\))?\s+)?(public|private|protected|internal|static|abstract|final|async|\s)*"
    r"(function\*?|class|interface|type|enum|struct|trait|impl|fn|func|def|module|namespace|object|record)\s+[\w$<]"
)
ARROW = re.compile(r"^\s*(export\s+)?(const|let|var)\s+[\w$]+\s*=\s*(async\s+)?(\([^)]*\)|[\w$]+)\s*=>")
GO_METHOD = re.compile(r"^func\s+\(")


def outline_python(text):
    out = []

    def walk(node, depth):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "class" if isinstance(child, ast.ClassDef) else "def"
                end = getattr(child, "end_lineno", child.lineno)
                out.append(f"{child.lineno}-{end}: {'  ' * depth}{kind} {child.name}")
                walk(child, depth + 1)

    walk(ast.parse(text), 0)
    return out


def outline_markdown(text):
    out, fence = [], False
    for i, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fence = not fence
        elif not fence and re.match(r"#{1,6}\s", line):
            out.append(f"{i}: {line.strip()}")
    return out


def outline_json(text):
    data = json.loads(text)
    return [f"{k}: {v}" for k, v in shape(data, 2).items()]


def outline_generic(text):
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        if GENERIC.match(line) or ARROW.match(line) or GO_METHOD.match(line):
            out.append(f"{i}: {line.strip()[:120]}")
    return out


def cmd_outline(args):
    text = read_text(args.file)
    ext = os.path.splitext(args.file)[1].lower()
    try:
        if ext in (".py", ".pyi"):
            lines = outline_python(text)
        elif ext in (".md", ".markdown", ".mdx"):
            lines = outline_markdown(text)
        elif ext == ".json":
            lines = outline_json(text)
        else:
            lines = outline_generic(text)
    except (SyntaxError, ValueError):
        lines = outline_generic(text)
    print(f"# {args.file}: {len(text.splitlines())} lines, ~{tokens(len(text.encode()))} tokens")
    print("\n".join(lines) if lines else "(no symbols found: read with offsets or use digest)")


# ---------------------------------------------------------------- digest
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
NOISE = re.compile(r"0x[0-9a-fA-F]+|\d+(\.\d+)?")
SIGNAL = re.compile(r"error|fail|exception|traceback|fatal|panic|assert|denied|refused|timeout|warn|E\d{3,}", re.I)


def cmd_digest(args):
    lines = [ANSI.sub("", l).rstrip() for l in read_text(args.file).splitlines()]
    hits, first = Counter(), {}
    for i, line in enumerate(lines):
        if SIGNAL.search(line):
            key = NOISE.sub("#", line.strip())
            hits[key] += 1
            first.setdefault(key, i)
    print(f"# {len(lines)} lines, {len(set(lines))} distinct, {sum(hits.values())} signal lines ({len(hits)} distinct)")
    shown = sorted(first, key=first.get)[: args.max]
    for key in shown:
        i = first[key]
        count = f" (x{hits[key]})" if hits[key] > 1 else ""
        print(f"L{i + 1}{count}: {lines[i][:300]}")
        for extra in lines[i + 1 : i + 1 + args.context]:
            if extra.strip():
                print(f"    {extra[:300]}")
    if len(hits) > args.max:
        print(f"... {len(hits) - args.max} more distinct signal lines")
    print(f"# last {args.tail} lines")
    for line in lines[-args.tail :]:
        print(line[:300])


# ---------------------------------------------------------------- pick
def shape(data, depth):
    """Map of path -> type/size, to discover what to pick."""
    out = {}

    def walk(v, path, d):
        if isinstance(v, dict):
            out[path or "."] = f"object({len(v)})"
            if d < depth:
                for k, c in v.items():
                    walk(c, f"{path}.{k}" if path else str(k), d + 1)
        elif isinstance(v, list):
            out[path or "."] = f"array({len(v)})"
            if v and d < depth:
                walk(v[0], f"{path}.*" if path else "*", d + 1)
        else:
            out[path or "."] = type(v).__name__

    walk(data, "", 0)
    return out


def resolve(data, parts):
    if not parts:
        return data
    head, rest = parts[0], parts[1:]
    if head == "*":
        items = data.values() if isinstance(data, dict) else data if isinstance(data, list) else []
        return [resolve(v, rest) for v in items]
    if isinstance(data, list):
        return resolve(data[int(head)], rest)
    if isinstance(data, dict):
        return resolve(data[head], rest)
    raise KeyError(head)


def clip(v, n):
    if isinstance(v, str) and len(v) > n:
        return v[:n] + f"...(+{len(v) - n} chars)"
    if isinstance(v, list):
        return [clip(x, n) for x in v]
    if isinstance(v, dict):
        return {k: clip(x, n) for k, x in v.items()}
    return v


def cmd_pick(args):
    data = json.loads(read_text(args.file))
    if args.keys or not args.paths:
        for k, v in shape(data, args.depth).items():
            print(f"{k}\t{v}")
        return
    out = {}
    for p in args.paths:
        try:
            out[p] = clip(resolve(data, [x for x in p.split(".") if x]), args.max_str)
        except (KeyError, IndexError, ValueError, TypeError):
            out[p] = None
    print(json.dumps(out, ensure_ascii=False, indent=None if args.compact else 1))


# ---------------------------------------------------------------- cache
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9_-]{20,}"
    r"|xox[abposr]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}"
    r"|(api[_-]?key|secret|token|passw(or)?d)[\"']?\s*[:=]\s*[\"']?[^\s\"']{8,}",
    re.I,
)


def project_root(explicit):
    if explicit:
        return os.path.abspath(explicit)
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return os.getcwd()


def cache_dir(root):
    d = os.path.join(root, ".delegate", "cache")
    os.makedirs(d, mode=0o700, exist_ok=True)
    ignore = os.path.join(root, ".delegate", ".gitignore")
    if not os.path.exists(ignore):
        with open(ignore, "w") as f:
            f.write("*\n")
    return d


def file_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def entry_path(root, key):
    return os.path.join(cache_dir(root), hashlib.sha256(key.encode()).hexdigest()[:32] + ".json")


def cmd_cache(args):
    root = project_root(args.root)
    if args.action == "clear":
        d = cache_dir(root)
        removed = 0
        for name in os.listdir(d):
            if name.endswith(".json"):
                os.remove(os.path.join(d, name))
                removed += 1
        print(f"cleared {removed} entries")
        return 0
    if not args.key:
        sys.exit("cache get/put needs a KEY")
    path = entry_path(root, args.key)
    if args.action == "put":
        value = read_text(None)
        if SECRET.search(value):
            print("REFUSED: value looks like it contains a secret; not cached", file=sys.stderr)
            return 2
        sources = {}
        for s in args.src or []:
            if not os.path.isfile(s):
                sys.exit(f"--src not a file: {s}")
            sources[os.path.relpath(os.path.abspath(s), root)] = file_hash(s)
        entry = {"key": args.key, "created": time.time(), "ttl": args.ttl, "sources": sources, "value": value}
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(entry, f)
        print(f"cached {args.key} ({len(sources)} sources)")
        return 0
    # get
    if not os.path.exists(path):
        print("MISS: absent", file=sys.stderr)
        return 1
    with open(path) as f:
        entry = json.load(f)
    if entry.get("ttl") and time.time() - entry["created"] > entry["ttl"]:
        print("MISS: expired", file=sys.stderr)
        return 1
    for rel, digest in entry["sources"].items():
        full = os.path.join(root, rel)
        if not os.path.isfile(full) or file_hash(full) != digest:
            print(f"MISS: stale ({rel} changed)", file=sys.stderr)
            return 1
    sys.stdout.write(entry["value"])
    return 0


# ---------------------------------------------------------------- cli
def main(argv=None):
    ap = argparse.ArgumentParser(prog="delegate.py", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("size", help="estimate tokens of files or directories")
    p.add_argument("paths", nargs="+")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(fn=cmd_size)

    p = sub.add_parser("outline", help="symbols or headings with line numbers")
    p.add_argument("file")
    p.set_defaults(fn=cmd_outline)

    p = sub.add_parser("digest", help="compress logs and test output")
    p.add_argument("file", nargs="?", default="-")
    p.add_argument("--max", type=int, default=40, help="max distinct signal lines")
    p.add_argument("--context", type=int, default=2, help="lines shown after each signal line")
    p.add_argument("--tail", type=int, default=10)
    p.set_defaults(fn=cmd_digest)

    p = sub.add_parser("pick", help="extract fields from JSON (a.b.0.c, * for every item)")
    p.add_argument("file", help="JSON file or - for stdin")
    p.add_argument("paths", nargs="*")
    p.add_argument("--keys", action="store_true", help="show the JSON shape instead")
    p.add_argument("--depth", type=int, default=3)
    p.add_argument("--max-str", type=int, default=300)
    p.add_argument("--compact", action="store_true")
    p.set_defaults(fn=cmd_pick)

    p = sub.add_parser("cache", help="per-project result cache")
    p.add_argument("action", choices=["get", "put", "clear"])
    p.add_argument("key", nargs="?")
    p.add_argument("--src", nargs="*", help="files whose change invalidates the entry")
    p.add_argument("--ttl", type=int, default=0, help="seconds; 0 = no expiry")
    p.add_argument("--root", help="project root (default: git top level or cwd)")
    p.set_defaults(fn=cmd_cache)

    args = ap.parse_args(argv)
    return args.fn(args) or 0


if __name__ == "__main__":
    sys.exit(main())
