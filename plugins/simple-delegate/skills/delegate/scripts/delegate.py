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
import tempfile
import time
from collections import Counter
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".delegate", "dist", "build", ".next", "target"}


def tokens(n_bytes):
    # shortcut: ~4 bytes per token, good enough to decide; use a real tokenizer for billing-grade numbers
    return math.ceil(n_bytes / 4)


def read_text(path):
    if path in (None, "-"):
        return sys.stdin.read()
    with open(path, encoding="utf-8-sig", errors="replace") as f:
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
    status = 0
    for p in args.paths:
        if not os.path.exists(p):
            print(f"missing\t{p}", file=sys.stderr)
            status = 1
            continue
        rows += [(os.path.getsize(f), f) for f in iter_files(p) if not os.path.islink(f)]
    rows.sort(reverse=True)
    for size, f in rows[: args.limit]:
        print(f"~{tokens(size)}\t{f}")
    if len(rows) > args.limit:
        print(f"... {len(rows) - args.limit} more files")
    print(f"~{tokens(sum(s for s, _ in rows))}\tTOTAL ({len(rows)} files)")
    return status


# ---------------------------------------------------------------- outline
GENERIC = re.compile(
    r"^\s*(export\s+)?(default\s+)?(pub(\(\w+\))?\s+)?"
    r"(?:(?:public|private|protected|internal|static|abstract|final|async)\s+)*"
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
            elif not isinstance(child, ast.expr):
                walk(child, depth)

    walk(ast.parse(text), 0)
    return out


def outline_markdown(text):
    out, fence = [], None
    for i, line in enumerate(text.splitlines(), 1):
        if fence:
            if fence.fullmatch(line):
                fence = None
        elif match := re.match(r" {0,3}(`{3,}|~{3,})", line):
            marker = match[1]
            fence = re.compile(r" {0,3}" + marker + marker[0] + r"*\s*")
        elif re.match(r" {0,3}#{1,6}(?:\s|$)", line):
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
NOISE = re.compile(r"\b(?:0x[0-9a-fA-F]+|\d+(\.\d+)?)")
FAILURE = re.compile(r"error|fail|exception|traceback|fatal|panic|assert|denied|refused|timeout|\bE\d{3,}", re.I)


def cmd_digest(args):
    lines = [ANSI.sub("", l).rstrip() for l in read_text(args.file).splitlines()]
    hits, first = Counter(), {}
    for i, line in enumerate(lines):
        failure = FAILURE.search(line)
        if failure or "warn" in line.lower():
            key = NOISE.sub("#", line.strip())
            hits[key] += 1
            first.setdefault(key, (not failure, i))
    print(f"# {len(lines)} lines, {len(set(lines))} distinct, {sum(hits.values())} signal lines ({len(hits)} distinct)")
    shown = sorted(first, key=first.get)[: args.max]
    for key in shown:
        _, i = first[key]
        count = f" (x{hits[key]})" if hits[key] > 1 else ""
        print(f"L{i + 1}{count}: {lines[i][:300]}")
        for extra in lines[i + 1 : i + 1 + args.context]:
            if extra.strip():
                print(f"    {extra[:300]}")
    if len(hits) > args.max:
        print(f"... {len(hits) - args.max} more distinct signal lines")
    if args.tail:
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


def resolve(data, parts, missing):
    if not parts:
        return data
    head, rest = parts[0], parts[1:]
    if head == "*" and isinstance(data, (dict, list)):
        items = data.values() if isinstance(data, dict) else data
        return [resolve(v, rest, missing) for v in items]
    try:
        child = data[int(head)] if isinstance(data, list) else data[head]
    except (KeyError, IndexError, ValueError, TypeError):
        missing[head] += 1
        return None
    return resolve(child, rest, missing)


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
        missing = Counter()
        out[p] = clip(resolve(data, [x for x in p.split(".") if x], missing), args.max_str)
        if missing:
            print(f"{p}: {sum(missing.values())} missing, represented as null", file=sys.stderr)
    print(json.dumps(out, ensure_ascii=False, indent=None if args.compact else 1))


# ---------------------------------------------------------------- cache
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9_-]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}|\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/-]{12,}"
    r"|xox[abposr]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}"
    r"|(api[_-]?key|secret|token|passw(or)?d)[\"']?\s*[:=]\s*[\"']?[^\s\"']{8,}",
    re.I,
)


def project_root(explicit):
    if explicit:
        return os.path.abspath(explicit)
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, encoding="utf-8", timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return os.getcwd()


def file_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_entry(path, entry):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    try:
        with (path.parent.parent / ".gitignore").open("x") as f:
            f.write("*\n")
    except FileExistsError:
        pass
    # A reader must see either the previous complete entry or the new one.
    tmp = tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False)
    try:
        with tmp:
            json.dump(entry, tmp)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def cmd_cache(args):
    if args.action != "put" and (args.src or args.ttl is not None):
        raise ValueError("--src and --ttl are only valid for cache put")
    # Keep the caller's spelling for relative source paths, including Windows 8.3 aliases.
    root = Path(project_root(args.root))
    directory = root.resolve() / ".delegate" / "cache"
    if directory.resolve() != directory:
        raise ValueError("refusing a linked cache directory")
    if args.action == "clear":
        if args.key is not None:
            raise ValueError("cache clear removes all entries and does not take a key")
        removed = 0
        for path in directory.glob("*.json"):
            if re.fullmatch(r"[a-f0-9]{32}\.json", path.name) and path.is_file() and not path.is_symlink():
                path.unlink()
                removed += 1
        print(f"cleared {removed} entries")
        return 0
    if not args.key:
        raise ValueError("cache get/put needs a KEY")
    path = directory / (hashlib.sha256(args.key.encode()).hexdigest()[:32] + ".json")
    if args.action == "put":
        value = read_text(None)
        if SECRET.search(args.key) or SECRET.search(value):
            print("REFUSED: possible secret in cache key or value", file=sys.stderr)
            return 2
        sources = {}
        for s in args.src or []:
            if not os.path.isfile(s):
                raise ValueError(f"--src not a file: {s}")
            sources[os.path.relpath(os.path.abspath(s), root)] = file_hash(s)
        entry = {"key": args.key, "created": time.time(), "ttl": args.ttl or 0, "sources": sources, "value": value}
        write_entry(path, entry)
        print(f"cached {args.key} ({len(sources)} sources)")
        return 0
    # get
    if not path.is_file() or path.is_symlink():
        print("MISS: absent", file=sys.stderr)
        return 1
    try:
        entry = json.loads(path.read_text(encoding="utf-8"))
        if (entry["key"] != args.key or not isinstance(entry["sources"], dict)
                or not isinstance(entry["value"], str) or not isinstance(entry["ttl"], int)
                or entry["ttl"] < 0 or not math.isfinite(entry["created"])):
            raise ValueError
    except (ValueError, KeyError, TypeError, OverflowError):
        print("MISS: invalid entry", file=sys.stderr)
        return 1
    if entry["ttl"] and time.time() - entry["created"] > entry["ttl"]:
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
def nonnegative(value):
    n = int(value)
    if n < 0:
        raise argparse.ArgumentTypeError("expected a non-negative integer")
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(prog="delegate.py", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("size", help="estimate tokens of files or directories")
    p.add_argument("paths", nargs="+")
    p.add_argument("--limit", type=nonnegative, default=20)
    p.set_defaults(fn=cmd_size)

    p = sub.add_parser("outline", help="symbols or headings with line numbers")
    p.add_argument("file")
    p.set_defaults(fn=cmd_outline)

    p = sub.add_parser("digest", help="compress logs and test output")
    p.add_argument("file", nargs="?", default="-")
    p.add_argument("--max", type=nonnegative, default=40, help="max distinct signal lines, errors first")
    p.add_argument("--context", type=nonnegative, default=2, help="lines shown after each signal line")
    p.add_argument("--tail", type=nonnegative, default=10, help="final lines to include, 0 to omit")
    p.set_defaults(fn=cmd_digest)

    p = sub.add_parser("pick", help="extract fields from JSON (a.b.0.c, * for every item)")
    p.add_argument("file", help="JSON file or - for stdin")
    p.add_argument("paths", nargs="*")
    p.add_argument("--keys", action="store_true", help="show the JSON shape instead")
    p.add_argument("--depth", type=nonnegative, default=3)
    p.add_argument("--max-str", type=nonnegative, default=300)
    p.add_argument("--compact", action="store_true")
    p.set_defaults(fn=cmd_pick)

    p = sub.add_parser("cache", help="per-project result cache")
    p.add_argument("action", choices=["get", "put", "clear"])
    p.add_argument("key", nargs="?")
    p.add_argument("--src", nargs="+", action="extend", help="files whose change invalidates the entry")
    p.add_argument("--ttl", type=nonnegative, help="seconds; 0 = no expiry (default)")
    p.add_argument("--root", help="project root (default: git top level or cwd)")
    p.set_defaults(fn=cmd_cache)

    args = ap.parse_args(argv)
    try:
        return args.fn(args) or 0
    except (OSError, ValueError) as exc:
        print(f"{args.cmd}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if os.name == "nt" and not os.getenv("PYTHONIOENCODING"):
        sys.stdin.reconfigure(encoding="utf-8-sig", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
