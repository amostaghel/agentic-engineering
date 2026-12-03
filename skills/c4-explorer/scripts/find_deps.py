#!/usr/bin/env python3
"""Dependency checks: compare what manifests declare with what the code actually imports.

Reads every package.json (JavaScript/TypeScript) and requirements*.txt (Python) in the repo and writes
`dep_*` findings into a c4-model.json:
  dep_unused         declared but never imported, never named in scripts or tool configs
  dep_missing        imported but not declared (in this package.json or any parent one)
  dep_overlap        two or more libraries for the same job are declared (moment + dayjs, jest + vitest...)
  dep_version_drift  the same package declared with different versions in different manifests

Node built-ins, relative paths, `@/` and tsconfig path aliases, and Deno URL imports are not packages.
These are candidates to check: a package can be loaded by a tool that reads names from config we cannot see.

Usage:
  find_deps.py MODEL.json --root REPO [-o OUT.json]
Re-running replaces earlier dep_* findings. Python stdlib only.
"""
import argparse
import ast
import json
import os
import posixpath
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from stamp import stamp  # noqa: E402
import scan_symbols as sc  # noqa: E402

NODE_BUILTINS = set("""assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns domain events fs
http http2 https inspector module net os path perf_hooks process punycode querystring readline repl stream string_decoder sys timers tls
trace_events tty url util v8 vm wasi worker_threads zlib test""".split())
BIN_NAMES = {"typescript": ["tsc"], "ts-node": ["ts-node"], "tsx": ["tsx"], "vite": ["vite"], "next": ["next"], "eslint": ["eslint"],
             "prettier": ["prettier"], "nodemon": ["nodemon"], "concurrently": ["concurrently"], "rimraf": ["rimraf"], "cross-env": ["cross-env"],
             "playwright": ["playwright"], "@playwright/test": ["playwright"], "husky": ["husky"], "lint-staged": ["lint-staged"],
             "tailwindcss": ["tailwindcss"], "postcss": ["postcss"], "esbuild": ["esbuild"], "tsup": ["tsup"], "supabase": ["supabase"]}
CATEGORIES = {
    "dates": {"moment", "dayjs", "date-fns", "luxon"},
    "HTTP client": {"axios", "node-fetch", "got", "ky", "superagent", "request", "undici", "cross-fetch"},
    "testing": {"jest", "vitest", "mocha", "ava", "jasmine", "tap"},
    "utility belt": {"lodash", "underscore", "ramda"},
    "validation": {"zod", "yup", "joi", "ajv", "class-validator", "superstruct", "valibot"},
    "state": {"redux", "zustand", "mobx", "recoil", "jotai", "xstate"},
    "logging": {"winston", "pino", "bunyan", "log4js"},
    "ids": {"uuid", "nanoid", "cuid", "shortid"},
    "database access": {"prisma", "typeorm", "sequelize", "drizzle-orm", "knex", "mongoose"},
}
FAMILY = {"@reduxjs/toolkit": "redux", "react-redux": "redux", "lodash-es": "lodash", "@prisma/client": "prisma", "moment-timezone": "moment"}
PY_ALIAS = {"pyyaml": "yaml", "pillow": "PIL", "scikit_learn": "sklearn", "beautifulsoup4": "bs4", "opencv_python": "cv2", "python_dotenv": "dotenv",
            "pyjwt": "jwt", "python_dateutil": "dateutil", "psycopg2_binary": "psycopg2", "protobuf": "google", "attrs": "attr", "pymongo": "pymongo"}
CONFIG_RX = re.compile(r"(\.config\.|^\.eslintrc|^\.babelrc|^\.prettierrc|^tsconfig.*\.json$|^jest\.|^vitest\.|^vite\.|^babel\.|^\.env)")
IMPORT_RXS = [re.compile(r"""\bfrom\s*['"]([^'"]+)['"]"""), re.compile(r"""\brequire\(\s*['"]([^'"]+)['"]\s*\)"""),
              re.compile(r"""^\s*import\s*['"]([^'"]+)['"]"""), re.compile(r"""\bimport\(\s*['"]([^'"]+)['"]\s*\)""")]


VALID_NAME = re.compile(r"^(@[a-z0-9~-][a-z0-9._~-]*/)?[a-z0-9~-][a-z0-9._~-]*$")


def pkg_of(spec):
    if spec.startswith(("@/", "~/", "#", ".", "/", "node:", "http:", "https:", "npm:", "jsr:", "data:", "file:")):
        return None
    parts = spec.split("/")
    name = "/".join(parts[:2]) if spec.startswith("@") else parts[0]
    if name in NODE_BUILTINS or not VALID_NAME.match(name):
        return None  # prose or template text that merely contains the word "from"
    return name


def norm_py(name):
    return re.sub(r"[-.]+", "_", name).lower()


STDLIB_FALLBACK = frozenset("""
abc aifc antigravity argparse array ast asynchat asyncio asyncore atexit audioop base64 bdb binascii
binhex bisect builtins bz2 cProfile calendar cgi cgitb chunk cmath cmd code codecs codeop
collections colorsys compileall concurrent configparser contextlib contextvars copy copyreg crypt
csv ctypes curses dataclasses datetime dbm decimal difflib dis distutils doctest email encodings
ensurepip enum errno faulthandler fcntl filecmp fileinput fnmatch formatter fractions ftplib
functools gc genericpath getopt getpass gettext glob graphlib grp gzip hashlib heapq hmac html http
idlelib imaplib imghdr imp importlib inspect io ipaddress itertools json keyword lib2to3 linecache
locale logging lzma macpath mailbox mailcap marshal math mimetypes mmap modulefinder msilib msvcrt
multiprocessing netrc nis nntplib nt ntpath nturl2path numbers opcode operator optparse os
ossaudiodev parser pathlib pdb pickle pickletools pipes pkgutil platform plistlib poplib posix
posixpath pprint profile pstats pty pwd py_compile pyclbr pydoc pydoc_data pyexpat queue quopri
random re readline reprlib resource rlcompleter runpy sched secrets select selectors shelve shlex
shutil signal site smtpd smtplib sndhdr socket socketserver spwd sqlite3 sre_compile sre_constants
sre_parse ssl stat statistics string stringprep struct subprocess sunau symbol symtable sys
sysconfig syslog tabnanny tarfile telnetlib tempfile termios textwrap this threading time timeit
tkinter token tokenize tomllib trace traceback tracemalloc tty turtle turtledemo types typing
unicodedata unittest urllib uu uuid venv warnings wave weakref webbrowser winreg winsound wsgiref
xdrlib xml xmlrpc zipapp zipfile zipimport zlib zoneinfo
""".split())   # for Python < 3.10, which has no sys.stdlib_module_names


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)

    manifests, reqs, js_files, py_files, cfg_files, ts_aliases = {}, [], [], [], [], set()
    for d, dirs, fs in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in sc.SKIP_DIRS and not x.startswith("."))
        for fn in sorted(fs):
            full = os.path.join(d, fn)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if fn == "package.json":
                try:
                    with open(full, encoding="utf-8") as fh:
                        text = fh.read()
                    manifests[rel] = (json.loads(text), text)
                except (OSError, ValueError):
                    pass
            elif re.match(r"requirements.*\.txt$", fn):
                reqs.append(rel)
            ext = os.path.splitext(fn)[1].lower()
            if sc.EXTS.get(ext) == "js":
                js_files.append(rel)
            elif ext == ".py":
                py_files.append(rel)
            if CONFIG_RX.search(fn):
                cfg_files.append(rel)
            if fn.startswith("tsconfig") and fn.endswith(".json"):
                try:
                    with open(full, encoding="utf-8") as fh:
                        cfg = json.loads(re.sub(r"^\s*//.*$|/\*.*?\*/", "", fh.read(), flags=re.M | re.S))
                    for k in (cfg.get("compilerOptions", {}).get("paths") or {}):
                        ts_aliases.add(k.rstrip("*/").split("/")[0])
                except (OSError, ValueError):
                    pass
    for top in ("", "src"):
        try:
            ts_aliases |= {x for x in os.listdir(os.path.join(root, top)) if os.path.isdir(os.path.join(root, top, x))}
        except OSError:
            pass
    ts_aliases.discard("node_modules")
    workspace_names = {m.get("name") for m, _ in manifests.values() if m.get("name")}

    def owner(rel, candidates):
        best = None
        for c in candidates:
            base = posixpath.dirname(c)
            if (base == "" or rel.startswith(base + "/")) and (best is None or len(posixpath.dirname(best)) < len(base)):
                best = c
        return best

    imports = defaultdict(lambda: defaultdict(list))  # manifest -> package -> [(file, line)]
    for rel in js_files:
        own = owner(rel, manifests)
        if not own:
            continue
        try:
            with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as fh:
                lines = fh.read().split("\n")
        except OSError:
            continue
        for i, line in enumerate(lines, 1):
            if line.lstrip().startswith(("//", "*", "/*")) or len(line) > 600:
                continue
            for rx in IMPORT_RXS:
                for m in rx.finditer(line):
                    p = pkg_of(m.group(1))
                    if p:
                        imports[own][p].append((rel, i))

    def line_of(text, name):
        for i, ln in enumerate(text.split("\n"), 1):
            if f'"{name}"' in ln:
                return i
        return 1

    findings = []

    def add(kind, summary, evidence, **extra):
        findings.append({"kind": kind, "score": 1.0, "summary": summary, "elements": [], "evidence": evidence, **extra})

    declared_of = {}
    for mf, (m, text) in manifests.items():
        deps = {}
        for sect in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
            for k, v in (m.get(sect) or {}).items():
                deps.setdefault(k, (sect, v))
        declared_of[mf] = deps

    for mf, (m, text) in sorted(manifests.items()):
        base = posixpath.dirname(mf)
        under = [x for x in imports if base == "" or x == mf or x.startswith(base + "/")]
        imported = {p for x in under for p in imports[x]}
        scripts = " ".join((m.get("scripts") or {}).values()) + " " + json.dumps({k: v for k, v in m.items() if k in ("eslintConfig", "babel", "jest", "prettier", "lint-staged", "husky", "browserslist", "postcss", "stylelint")})
        cfg_text = ""
        for c in cfg_files:
            if base == "" or c.startswith(base + "/"):
                try:
                    with open(os.path.join(root, c), encoding="utf-8", errors="replace") as fh:
                        cfg_text += fh.read() + "\n"
                except OSError:
                    pass
        unused = []
        for name, (sect, _) in declared_of[mf].items():
            if sect == "peerDependencies" or name.startswith("@types/") or name in imported:
                continue
            words = [name] + BIN_NAMES.get(name, []) + ([name.split("/")[-1]] if name.startswith("@") else [])
            if any(re.search(r"(?<![\w@/.-])" + re.escape(w) + r"(?![\w-])", scripts) or w in cfg_text for w in words):
                continue
            unused.append(name)
        if unused:
            add("dep_unused", f"{mf}: {len(unused)} declared package{'s are' if len(unused) != 1 else ' is'} never imported or used by scripts/configs: " + ", ".join(unused[:15]) + (" ..." if len(unused) > 15 else ""),
                [{"file": mf, "line": line_of(text, n)} for n in unused[:10]], packages=sorted(unused), manifest=mf,
                note="Candidates only: a tool that reads package names from a file we do not scan would look unused here.")
        chain = [c for c in manifests if posixpath.dirname(c) == "" or mf == c or mf.startswith(posixpath.dirname(c) + "/")]
        known = set()
        for c in chain:
            known |= set(declared_of[c])
        missing = {}
        for p, sites in imports.get(mf, {}).items():
            if p in known or p in workspace_names or p in ts_aliases or p.startswith("@types/") or p.startswith("virtual:"):
                continue
            missing[p] = sites[0]
        if missing:
            add("dep_missing", f"{mf}: {len(missing)} imported package{'s are' if len(missing) != 1 else ' is'} not declared: " + ", ".join(sorted(missing)[:15]),
                [{"file": f, "line": ln} for f, ln in [missing[k] for k in sorted(missing)[:10]]], packages=sorted(missing), manifest=mf,
                note="Works only if something else installs it (hoisting, a transitive dependency). Declare what you import.")

    # python
    try:
        stdlib = set(sys.stdlib_module_names)
    except AttributeError:
        stdlib = set(STDLIB_FALLBACK)
    for rq in reqs:
        base = posixpath.dirname(rq)
        with open(os.path.join(root, rq), encoding="utf-8", errors="replace") as fh:
            lines = fh.read().split("\n")
        names = {}
        for i, ln in enumerate(lines, 1):
            ln = ln.split("#")[0].strip()
            if not ln or ln.startswith(("-", "git+", "http")):
                continue
            nm = re.split(r"[=<>~!\[;@ ]", ln)[0]
            if nm:
                names[norm_py(nm)] = (nm, i)
        local = set()
        mods = defaultdict(list)
        for rel in py_files:
            if base and not rel.startswith(base + "/"):
                continue
            local.add(os.path.splitext(posixpath.basename(rel))[0])
            local |= set(rel.split("/")[:-1])
            try:
                with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as fh:
                    tree = ast.parse(fh.read())
            except (OSError, SyntaxError):
                continue
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    for al in n.names:
                        mods[al.name.split(".")[0]].append((rel, n.lineno))
                elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                    mods[n.module.split(".")[0]].append((rel, n.lineno))
        provided = {norm_py(PY_ALIAS.get(k, k)): k for k in names}
        used_mods = {norm_py(m) for m in mods}
        unused = [names[k][0] for k in names if norm_py(PY_ALIAS.get(k, k)) not in used_mods and k not in used_mods]
        if unused:
            add("dep_unused", f"{rq}: {len(unused)} requirement{'s are' if len(unused) != 1 else ' is'} never imported: " + ", ".join(unused[:15]),
                [{"file": rq, "line": names[norm_py(u)][1]} for u in unused[:10]], packages=sorted(unused), manifest=rq,
                note="Candidates only: plugins and command-line tools are never imported.")
        if stdlib is not None:
            miss = {m: sites[0] for m, sites in mods.items() if m not in stdlib and m not in local and norm_py(m) not in provided and m != "__future__"}
            if miss:
                add("dep_missing", f"{rq}: {len(miss)} imported module{'s are' if len(miss) != 1 else ' is'} not in the requirements: " + ", ".join(sorted(miss)[:15]),
                    [{"file": f, "line": ln} for f, ln in [miss[k] for k in sorted(miss)[:10]]], packages=sorted(miss), manifest=rq,
                    note="The import name can differ from the package name (yaml = PyYAML); check before adding.")

    # overlap and drift (JavaScript manifests)
    declared_anywhere = defaultdict(list)
    for mf, deps in declared_of.items():
        for name, (sect, ver) in deps.items():
            if sect != "peerDependencies":
                declared_anywhere[FAMILY.get(name, name)].append((mf, name))
    for cat, members in CATEGORIES.items():
        present = sorted(m for m in members if m in declared_anywhere)
        if len(present) >= 2:
            ev = [{"file": declared_anywhere[p][0][0], "line": line_of(manifests[declared_anywhere[p][0][0]][1], declared_anywhere[p][0][1])} for p in present]
            add("dep_overlap", f"{len(present)} libraries for {cat} are declared: " + ", ".join(present), ev, category=cat, packages=present)
    versions = defaultdict(dict)
    for mf, deps in declared_of.items():
        for name, (sect, ver) in deps.items():
            versions[name].setdefault(ver.strip(), mf)
    def major(v):
        m = re.search(r"(\d+)", v)
        return int(m.group(1)) if m else None

    minor_only = []
    for name, vs in sorted(versions.items()):
        if len(vs) < 2 or any(v.startswith(("workspace:", "file:", "link:", "git", "http", "npm:")) for v in vs):
            continue
        ev = [{"file": mf, "line": line_of(manifests[mf][1], name)} for mf in vs.values()]
        if len({major(v) for v in vs}) > 1:
            add("dep_version_drift", f"{name} is declared with different major versions: " + ", ".join(f"{v} in {mf}" for v, mf in sorted(vs.items())),
                ev, package=name, versions=sorted(vs), level="major",
                note="Different majors can mean two copies installed or incompatible APIs between packages.")
        else:
            minor_only.append((name, vs, ev))
    if minor_only:
        add("dep_version_drift", f"{len(minor_only)} package{'s differ' if len(minor_only) != 1 else ' differs'} only in minor/patch version between manifests: " + ", ".join(n for n, _, _ in minor_only[:20]) + (" ..." if len(minor_only) > 20 else ""),
            [e[0] for _, _, e in minor_only[:10]], packages=[n for n, _, _ in minor_only], level="minor",
            note="Usually harmless, but it makes installs differ between packages; aligning them is a quick tidy-up.")

    for i, f in enumerate(findings, 1):
        f["id"] = f"dep{i}"
    model["findings"] = [f for f in model.get("findings", []) if not f["kind"].startswith("dep_")] + findings
    stamp(model, "find_deps", root)
    out = a.out or a.model
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    from collections import Counter
    c = Counter(f["kind"] for f in findings)
    print(f"{len(manifests)} package.json, {len(reqs)} requirements files: {c['dep_unused']} unused, {c['dep_missing']} missing, {c['dep_overlap']} overlapping libraries, {c['dep_version_drift']} version drifts")
    for f in findings:
        print(f"  [{f['kind']}] {f['summary'][:240]}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
