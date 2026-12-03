#!/usr/bin/env python3
"""Performance scan: look for common, checkable performance problems and add `perf_*` findings.

Pattern-based leads with file:line, not profiling. Each finding says what to check.
  perf_n_plus_one        a database or HTTP call inside a loop (JS for/while/forEach/map, Python for/while).
                         Detail says whether calls run "one at a time" or "all at once".
  perf_unbounded_query   a Supabase `.from('t').select()` with no filter, limit, range or single(): reads the whole table
  perf_missing_fk_index  a foreign key column that no index (or primary key / unique constraint) starts with (needs SQL files)
  perf_blocking_call     synchronous file/process calls inside a route handler or serverless file;
                         time.sleep / requests.* inside Python `async def`
  perf_heavy_import      whole-library imports in client code: lodash (default/namespace), moment, `import *` from icon packs
  perf_effect_no_deps    React useEffect with no dependency array that fetches or sets state (runs on every render)
Tests, fixtures and one-off folders (scripts/, tools/, bin/ ...) are skipped for loops and whole-table reads.

Usage:
  find_performance.py MODEL.json --root REPO [-o OUT.json]
Re-running replaces earlier perf_* findings. Python stdlib only.
"""
import argparse
import ast
import json
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from stamp import stamp  # noqa: E402
import scan_symbols as sc  # noqa: E402
import find_db  # noqa: E402

SEVERITY = {"perf_n_plus_one": "medium", "perf_unbounded_query": "medium", "perf_missing_fk_index": "medium",
            "perf_blocking_call": "medium", "perf_effect_no_deps": "medium", "perf_heavy_import": "low"}
ORDER = list(SEVERITY)
ONE_OFF = ("scripts/", "script/", "marketing/", "tools/", "bin/", "seed/", "migrations/")
NOT_DB_RECEIVER = {"Array", "Buffer", "Object", "Set", "Map", "String", "Observable", "Number", "Uint8Array", "Promise", "JSON"}
DB_CALL = re.compile(r"(?<![\w$])(\w+)\s*\.from\(\s*(?=[,)])|\.rpc\(|(?<![\w.])fetch\(|\baxios\s*\.\s*\w+\(|\.(?:query|execute)\(|\.(?:findMany|findUnique|findFirst)\(")
LOOP_HEAD = re.compile(r"(?<![\w$.])(for|while)\s*(?:await\s*)?\(")
CB_LOOP = re.compile(r"\.(forEach|map|flatMap|filter|reduce|some|every)\(")
FILTERS = {"eq", "in", "neq", "gt", "gte", "lt", "lte", "like", "ilike", "match", "is", "filter", "or", "contains", "not",
           "textSearch", "limit", "range", "single", "maybeSingle", "containedBy", "overlaps"}
WRITES = {"insert", "update", "delete", "upsert"}
ROUTE = re.compile(r"(?<![\w$])(?:router|app|server|api)\s*\.\s*(?:get|post|put|patch|delete|all|use)\(")
SYNC_CALL = re.compile(r"(?<![\w$])(?:\w+\.)?((?:readFile|writeFile|appendFile|readdir|mkdir|rmdir|rm|unlink|copyFile|rename|stat|lstat|exec|execFile|spawn|pbkdf2|scrypt|randomBytes|gzip|gunzip|deflate|inflate|brotliCompress)Sync)\(")
SERVERLESS = re.compile(r"(^|/)(netlify/functions|supabase/functions|pages/api|api)/")
HEAVY = [
    (re.compile(r"""import\s+(?:\w+|\*\s+as\s+\w+)\s+from\s+['"]lodash['"]|require\(\s*['"]lodash['"]\s*\)|import\s*\{[^}]*\}\s*from\s*['"]lodash['"]"""), "whole lodash library"),
    (re.compile(r"""import\s+[^;]*?from\s+['"]moment['"]|require\(\s*['"]moment['"]\s*\)"""), "moment (large, with all locales)"),
    (re.compile(r"""import\s+\*\s+as\s+\w+\s+from\s+['"](?:lucide-react|react-icons[^'"]*|@mui/icons-material|@heroicons/[^'"]+)['"]"""), "every icon in the pack"),
]
EFFECT_BODY = re.compile(r"(?<![\w$.])fetch\(|\baxios\b|supabase|\.from\(|(?<![\w$])set[A-Z]\w*\(|\.rpc\(")


def match_close(s, i, open_c="(", close_c=")"):
    """Index of the bracket closing the one at s[i], or -1."""
    depth = 0
    for j in range(i, len(s)):
        c = s[j]
        if c == open_c:
            depth += 1
        elif c == close_c:
            depth -= 1
            if depth == 0:
                return j
    return -1


def statement_end(s, i):
    """End of the statement starting at i: a matching {...} block or up to the next ';' at depth 0."""
    while i < len(s) and s[i].isspace():
        i += 1
    if i < len(s) and s[i] == "{":
        j = match_close(s, i, "{", "}")
        return j if j > 0 else len(s)
    depth = 0
    for j in range(i, len(s)):
        c = s[j]
        if c in "({[":
            depth += 1
        elif c in ")}]":
            depth -= 1
            if depth < 0:
                return j
        elif c == ";" and depth == 0:
            return j
    return len(s)


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def js_loops(s):
    """[(start, end, mode)] for loop bodies; mode 'one at a time' or 'all at once'."""
    out = []
    for m in LOOP_HEAD.finditer(s):
        close = match_close(s, m.end() - 1)
        if close > 0:
            out.append((close, statement_end(s, close + 1), "one at a time"))
    for m in CB_LOOP.finditer(s):
        close = match_close(s, m.end() - 1)
        if close > 0:
            out.append((m.end(), close, "all at once"))
    return out


def py_loops(lines):
    """[(first_body_line, last_body_line)] (1-based) for `for`/`while` blocks."""
    out = []
    for i, l in enumerate(lines):
        st = l.lstrip()
        if re.match(r"(async\s+)?(for|while)\b.*:\s*(#.*)?$", st):
            ind = len(l) - len(st)
            j = i + 1
            last = i
            while j < len(lines):
                if lines[j].strip() and len(lines[j]) - len(lines[j].lstrip()) <= ind:
                    break
                if lines[j].strip():
                    last = j
                j += 1
            out.append((i + 2, last + 1))
    return out


def chain(s, pos):
    """Method names (and argument text) chained after pos, e.g. .select(..).eq(..)."""
    names = []
    while True:
        m = re.compile(r"\s*\.\s*(\w+)\s*\(").match(s, pos)
        if not m:
            break
        close = match_close(s, m.end() - 1)
        if close < 0:
            break
        names.append((m.group(1), s[m.end():close]))
        pos = close + 1
    return names


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)
    model["findings"] = [f for f in model.get("findings", []) if not f["kind"].startswith("perf_")]

    hits = defaultdict(list)

    def hit(kind, rel, line, detail):
        if kind in ("perf_n_plus_one", "perf_unbounded_query") and rel.startswith(ONE_OFF):
            return   # one-off maintenance scripts are not hot paths
        if len(hits[kind]) < 400:
            hits[kind].append((rel, line, detail))

    for full in sc.walk([root], root, False):
        rel = os.path.relpath(full, root).replace(os.sep, "/")
        if "/fixtures/" in rel or "/__mocks__/" in rel or os.path.getsize(full) > sc.MAX_BYTES:
            continue
        lang = sc.EXTS.get(os.path.splitext(full)[1].lower())
        try:
            with open(full, encoding="utf-8", errors="replace") as f:
                raw = f.read()
        except OSError:
            continue
        if lang == "js":
            s = sc.strip_noise(raw, "js")
            seen = set()
            for st, en, mode in js_loops(s):
                for m in DB_CALL.finditer(s, st, en):
                    if m.group(1) in NOT_DB_RECEIVER or m.start() in seen:
                        continue
                    seen.add(m.start())
                    what = "HTTP request" if m.group(0).startswith(("fetch", "axios")) or "axios" in m.group(0) else "database call"
                    hit("perf_n_plus_one", rel, line_of(s, m.start()), f"{what} inside a loop, runs {mode}")
            for m in re.finditer(r"(?<![\w$])(\w+)\s*\.from\(\s*(?=[,)])", s):
                if m.group(1) in NOT_DB_RECEIVER:
                    continue
                names = chain(s, s.index(")", m.end()) + 1)
                ns = [n for n, _ in names]
                if not ns or ns[0] != "select" or WRITES & set(ns) or FILTERS & set(ns):
                    continue
                if re.search(r"\bhead\b", names[0][1]):
                    continue
                hit("perf_unbounded_query", rel, line_of(s, m.start()), "select with no filter, limit or single()")
            routes = []
            for m in ROUTE.finditer(s):
                close = match_close(s, m.end() - 1)
                if close > 0:
                    routes.append((m.end(), close))
            serverless = bool(SERVERLESS.search(rel))
            for m in SYNC_CALL.finditer(s):
                if m.group(1) == "existsSync":
                    continue
                if serverless or any(a_ <= m.start() < b_ for a_, b_ in routes):
                    hit("perf_blocking_call", rel, line_of(s, m.start()), f"{m.group(1)} blocks the server while it runs")
            if not serverless and not rel.startswith(("server/", "supabase/")):
                for rx, label in HEAVY:
                    for m in rx.finditer(raw):
                        hit("perf_heavy_import", rel, line_of(raw, m.start()), label)
            for m in re.finditer(r"(?<![\w$.])useEffect\(", s):
                close = match_close(s, m.end() - 1)
                if close < 0:
                    continue
                args = s[m.end():close].rstrip()
                if args.endswith("]"):
                    continue
                if EFFECT_BODY.search(args):
                    hit("perf_effect_no_deps", rel, line_of(s, m.start()), "effect with no dependency array runs after every render")
        elif lang == "py":
            lines = raw.split("\n")
            sl = sc.strip_noise(raw, "py").split("\n")
            py_call = re.compile(r"\b(?:execute|executemany|fetchone|fetchall|query)\(|\brequests\.(?:get|post|put|delete|patch)\(|\bhttpx\.(?:get|post|put|delete|patch)\(|\.objects\.(?:get|filter)\(")
            seen = set()
            for a_, b_ in py_loops(sl):
                for n in range(a_, b_ + 1):
                    if n not in seen and py_call.search(sl[n - 1]):
                        seen.add(n)
                        hit("perf_n_plus_one", rel, n, "database or HTTP call inside a loop, runs one at a time")
            try:
                tree = ast.parse(raw)
            except (SyntaxError, ValueError):
                continue
            for fn in ast.walk(tree):
                if isinstance(fn, ast.AsyncFunctionDef):
                    for node in ast.walk(fn):
                        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                            base, attr = node.func.value.id, node.func.attr
                            if (base == "time" and attr == "sleep") or (base == "requests" and attr in ("get", "post", "put", "delete", "patch", "head")):
                                hit("perf_blocking_call", rel, node.lineno, f"{base}.{attr} blocks the event loop inside async code")

    # foreign keys without an index
    try:
        schema, nfiles = find_db.read_schema(root, "")
    except Exception:
        schema, nfiles = None, 0
    if schema and nfiles:
        for key, t in schema.tables.items():
            if t.get("kind") not in (None, "table"):
                continue
            for cols, ref, file, line in t["fks"]:
                lead = cols[0]
                if any(ix and ix[0] == lead for _, ix in t.get("indexes", [])):
                    continue
                sn = t.get("sn", key)
                name = (sn[-1] if isinstance(sn, (tuple, list)) else str(sn).split(".")[-1]).strip('"')
                hit("perf_missing_fk_index", file, line, f"{name}.{lead}")

    notes = {
        "perf_n_plus_one": "One query or request per item gets slow as the list grows. Batch it (an `in` filter, a join, Promise.all with a limit) or move the lookup out of the loop.",
        "perf_unbounded_query": "Reads every row. Fine for small lookup tables; add a limit, a filter or pagination for anything that grows.",
        "perf_missing_fk_index": "Postgres does not index foreign keys on its own. Joins and deletes of the parent table scan the whole child table.",
        "perf_blocking_call": "Blocking calls stop the server from handling other requests while they run. Use the async version.",
        "perf_heavy_import": "These imports pull a large library into the browser bundle. Import the single function or icon instead.",
        "perf_effect_no_deps": "With no dependency array the effect runs after every render; fetching or setting state there can loop. Add the array.",
    }
    summaries = {
        "perf_n_plus_one": ("call inside a loop", "calls inside loops"), "perf_unbounded_query": ("query that reads a whole table", "queries that read a whole table"),
        "perf_missing_fk_index": ("foreign key without an index", "foreign keys without an index"), "perf_blocking_call": ("blocking call", "blocking calls"),
        "perf_heavy_import": ("heavy import", "heavy imports"), "perf_effect_no_deps": ("effect without a dependency array", "effects without a dependency array"),
    }
    findings = []
    for kind in ORDER:
        hs = hits.get(kind)
        if not hs:
            continue
        seen, uniq = set(), []
        for h in hs:
            if h[:2] not in seen:
                seen.add(h[:2])
                uniq.append(h)
        nfiles_k = len({h[0] for h in uniq})
        top = ", ".join(f"{n}× {k}" for k, n in Counter(h[2] for h in uniq).most_common(3))
        findings.append({"kind": kind, "severity": SEVERITY[kind], "score": 1.0, "elements": [], "count": len(uniq),
                         "summary": f"{len(uniq)} {summaries[kind][0 if len(uniq) == 1 else 1]} in {nfiles_k} file{'s' if nfiles_k != 1 else ''} ({top})"[:300],
                         "examples": [{"file": f_, "line": l_, "detail": d_} for f_, l_, d_ in uniq[:60]],
                         "evidence": [{"file": f_, "line": l_} for f_, l_, _ in uniq[:10]], "note": notes[kind]})
    for i, f in enumerate(findings, 1):
        f["id"] = f"perf{i}"
    model["findings"] += findings
    stamp(model, "find_performance", root)
    out = a.out or a.model
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"{sum(f['count'] for f in findings)} performance leads in {len(findings)} groups")
    for f in findings:
        print(f"  [{f['kind']}] ({f['severity']}) {f['summary']}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
