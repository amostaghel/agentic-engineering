#!/usr/bin/env python3
"""List the code-level symbols (functions, classes, types, routes) in source files, with exact line numbers.

Usage:
  scan_symbols.py PATH [PATH ...] [--root DIR] [--json] [--summary] [--include-tests] [--exported-only]

PATH is a file or directory. Output lines look like:
  src/services/loans.ts:31  function  createLoan  exported
  api/routes.py:12          route     POST /chat   -> chat

Use it to build the code level of a model: every line number you cite should come from here.
Languages: Python (ast), TypeScript/JavaScript, Go, Java/Kotlin, Ruby, Rust, C#. Others are skipped.
Python stdlib only.
"""
import argparse
import ast
import json
import os
import re
import sys

SKIP_DIRS = {".git", "node_modules", "dist", "build", "out", ".next", "__pycache__", "venv", ".venv", "env", "vendor",
             "target", ".idea", ".vscode", "coverage", ".turbo", ".cache", "site-packages", ".mypy_cache", ".pytest_cache"}
EXTS = {".py": "py", ".ts": "js", ".tsx": "js", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js", ".go": "go",
        ".java": "java", ".kt": "java", ".rb": "rb", ".rs": "rs", ".cs": "cs"}
TEST_RE = re.compile(r"(^|/)(tests?|__tests__|spec|e2e)(/|$)|\.(test|spec)\.[a-z]+$|(^|/)test_[^/]*\.py$|_test\.(go|py)$", re.I)
MAX_BYTES = 1_500_000

JS = [
    ("function", re.compile(r"^\s*export\s+(?:default\s+)?(?:async\s+)?function\s*\*?\s*(\w+)"), True),
    ("function", re.compile(r"^\s*(?:async\s+)?function\s*\*?\s*(\w+)\s*\("), False),
    ("class", re.compile(r"^\s*export\s+(?:default\s+)?(?:abstract\s+)?class\s+(\w+)"), True),
    ("class", re.compile(r"^\s*(?:abstract\s+)?class\s+(\w+)"), False),
    ("type", re.compile(r"^\s*export\s+(?:declare\s+)?(?:interface|type|enum)\s+(\w+)"), True),
    ("function", re.compile(r"^\s*export\s+const\s+(\w+)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::[^=]+)?=>"), True),
    ("function", re.compile(r"^\s*const\s+(\w+)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::[^=]+)?=>"), False),
]
JS_ROUTE = re.compile(r"\b(?:router|app|server|api)\.(get|post|put|patch|delete|all)\(\s*['\"`]([^'\"`]+)['\"`]")
GO = [("function", re.compile(r"^func\s+(?:\([^)]*\)\s*)?(\w+)\s*\(")), ("type", re.compile(r"^type\s+(\w+)\s+(?:struct|interface)"))]
JAVA = [("class", re.compile(r"^\s*(?:public\s+|private\s+|protected\s+|abstract\s+|final\s+|data\s+|open\s+|sealed\s+)*(?:class|interface|enum|object|record)\s+(\w+)")),
        ("function", re.compile(r"^\s*(?:public|protected)\s+(?:static\s+)?(?:final\s+)?[\w<>\[\],? ]+\s+(\w+)\s*\([^;]*$")),
        ("function", re.compile(r"^\s*(?:public\s+|override\s+|suspend\s+)*fun\s+(?:<[^>]+>\s*)?(?:\w+\.)?(\w+)\s*\("))]
RB = [("class", re.compile(r"^\s*(?:class|module)\s+([\w:]+)")), ("function", re.compile(r"^\s*def\s+(?:self\.)?(\w+[?!]?)"))]
RS = [("function", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+(\w+)")),
      ("type", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait)\s+(\w+)"))]
CS = [("class", re.compile(r"^\s*(?:public\s+|internal\s+|static\s+|abstract\s+|sealed\s+|partial\s+)*(?:class|interface|record|struct|enum)\s+(\w+)")),
      ("function", re.compile(r"^\s*public\s+(?:static\s+|async\s+|virtual\s+|override\s+)*[\w<>\[\],?]+\s+(\w+)\s*\("))]
ROUTE_METHODS = {"get", "post", "put", "patch", "delete", "route", "websocket", "head", "options"}


def first_line(text):
    for ln in (text or "").strip().splitlines():
        ln = ln.strip().strip("/*#").strip()
        if ln and not ln.startswith("@"):
            return ln[:160]
    return ""


def doc_before(lines, i):
    """First line of the comment block directly above 1-based line i (JSDoc /** */ or // lines), else ''."""
    j = i - 2
    if j < 0:
        return ""
    cur = lines[j].strip()
    if cur.endswith("*/"):
        k = j
        while k >= 0 and "/*" not in lines[k]:
            k -= 1
        return first_line("\n".join(lines[max(k, 0):j + 1])) if k >= 0 else ""
    if cur.startswith("//") or cur.startswith("#"):
        k = j
        while k - 1 >= 0 and lines[k - 1].strip().startswith(cur[:1]):
            k -= 1
        return first_line(lines[k])
    return ""


def scan_py(path, text):
    out = []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return out

    def route_of(dec):
        if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr in ROUTE_METHODS and dec.args:
            a = dec.args[0]
            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                return dec.func.attr.upper(), a.value
        return None

    def visit(body, prefix=""):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = prefix + n.name
                doc = first_line(ast.get_docstring(n))
                out.append((n.lineno, "method" if prefix else "function", name, not n.name.startswith("_"), "", doc))
                for d in n.decorator_list:
                    r = route_of(d)
                    if r:
                        out.append((d.lineno, "route", f"{r[0]} {r[1]}", True, f"-> {n.name}", doc))
            elif isinstance(n, ast.ClassDef):
                out.append((n.lineno, "class", prefix + n.name, not n.name.startswith("_"), "", first_line(ast.get_docstring(n))))
                visit(n.body, prefix + n.name + ".")
            elif isinstance(n, ast.Assign) and not prefix and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and n.targets[0].id.isupper():
                out.append((n.lineno, "const", n.targets[0].id, not n.targets[0].id.startswith("_"), "", ""))
    visit(tree.body)
    return out


def scan_regex(patterns, text, js=False):
    out, seen = [], set()
    lines = text.split("\n")
    for i, line in enumerate(lines, 1):
        if len(line) > 400:
            continue
        for p in patterns:
            kind, rx = p[0], p[1]
            exported = p[2] if len(p) > 2 else not line.lstrip().startswith(("private", "_"))
            m = rx.match(line)
            if m and (i, m.group(1)) not in seen:
                seen.add((i, m.group(1)))
                out.append((i, kind, m.group(1), exported, "", doc_before(lines, i)))
                break
        if js:
            for m in JS_ROUTE.finditer(line):
                out.append((i, "route", f"{m.group(1).upper()} {m.group(2)}", True, "", doc_before(lines, i)))
    return out


def scan_file(path, root):
    ext = os.path.splitext(path)[1].lower()
    lang = EXTS.get(ext)
    if not lang or os.path.getsize(path) > MAX_BYTES:
        return []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return []
    if lang == "py":
        syms = scan_py(path, text)
    elif lang == "js":
        syms = scan_regex(JS, text, js=True)
    else:
        syms = scan_regex({"go": GO, "java": JAVA, "rb": RB, "rs": RS, "cs": CS}[lang], text)
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    return [{"file": rel, "line": s[0], "kind": s[1], "name": s[2], "exported": s[3], "note": s[4], "doc": s[5] if len(s) > 5 else ""} for s in sorted(syms, key=lambda t: (t[0], t[1], t[2]))]


def walk(paths, root, include_tests):
    for p in paths:
        if os.path.isfile(p):
            yield p
            continue
        for d, dirs, files in os.walk(p):
            dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not x.startswith(".git"))
            for fn in sorted(files):
                full = os.path.join(d, fn)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if os.path.splitext(fn)[1].lower() in EXTS and (include_tests or not TEST_RE.search(rel)):
                    yield full


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--root", default=os.getcwd(), help="paths in the output are relative to this (default: cwd)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--summary", action="store_true", help="one line per file with symbol counts")
    ap.add_argument("--include-tests", action="store_true")
    ap.add_argument("--exported-only", action="store_true")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    results = []
    for f in walk([os.path.abspath(p) for p in a.paths], root, a.include_tests):
        syms = scan_file(f, root)
        if a.exported_only:
            syms = [s for s in syms if s["exported"]]
        results.extend(syms)
    if a.json:
        print(json.dumps(results, indent=1))
        return 0
    if a.summary:
        counts = {}
        for s in results:
            counts[s["file"]] = counts.get(s["file"], 0) + 1
        for f, n in counts.items():
            print(f"{n:4d}  {f}")
        print(f"{len(results)} symbols in {len(counts)} files")
        return 0
    cur = None
    for s in results:
        if s["file"] != cur:
            cur = s["file"]
            print(f"\n# {cur}")
        flag = "exported" if s["exported"] else "private"
        print(f"{s['file']}:{s['line']}  {s['kind']:<8} {s['name']}  {flag}" + (f"  {s['note']}" if s["note"] else ""))
    print(f"\n{len(results)} symbols")
    return 0


if __name__ == "__main__":
    sys.exit(main())
