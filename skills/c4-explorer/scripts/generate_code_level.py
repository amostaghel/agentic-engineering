#!/usr/bin/env python3
"""Generate the COMPLETE code level of a c4-model.json from the files each component owns.

The agent decides which files belong to which component (a `files` list of paths/globs on the
component). This script then scans those files and creates one `code` element for every function,
method, class, type, route and exported constant, with the exact file:line. No cap, no sampling.
It also reports coverage: which source files are not owned by any component yet.

Usage:
  generate_code_level.py MODEL.json --root REPO [--scan PATH ...] [--include-tests]
                         [--kinds function,method,class,type,route,const] [-o OUT.json] [--dry-run]

Component fields used:
  "files":         ["src/services/**", "src/routes/api/stripe.ts"]   (globs relative to --root, ** allowed)
  "files_exclude": ["src/services/legacy/**"]                         (optional)

Re-running replaces earlier generated elements (tag "generated"); hand-written code elements are kept.
Python stdlib only.
"""
import argparse
import fnmatch
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from stamp import stamp  # noqa: E402
import scan_symbols as sc  # noqa: E402

DEFAULT_KINDS = "function,method,class,type,route,const"


def to_regex(glob):
    """Translate a glob with ** support into a regex over '/'-separated relative paths."""
    glob = glob.strip().lstrip("./")
    if glob.endswith("/"):
        glob += "**"
    out, i = "", 0
    while i < len(glob):
        c = glob[i]
        if glob[i:i + 3] == "**/":
            out += "(?:.*/)?"
            i += 3
            continue
        if glob[i:i + 2] == "**":
            out += ".*"
            i += 2
            continue
        if c == "*":
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        else:
            out += re.escape(c)
        i += 1
    return re.compile("^" + out + "$")


def matcher(globs):
    rxs = [to_regex(g) for g in globs or []]
    # a plain directory name ("src/services") also means everything under it
    dirs = [g.strip().strip("/").lstrip("./") + "/" for g in globs or [] if not any(ch in g for ch in "*?")]
    return lambda rel: any(r.match(rel) for r in rxs) or any(rel.startswith(d) for d in dirs)


CONFIG_EXT = {".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf", ".env", ".md", ".txt", ".lock", ".csv", ".xml"}
CONFIG_NAME = re.compile(r"(^|/)(\.eslintrc[^/]*|\.prettierrc[^/]*|dockerfile[^/]*|makefile|[^/]*\.config\.(js|ts|cjs|mjs)|jest\.setup\.[a-z]+|vitest\.setup\.[a-z]+|conftest\.py|pytest\.ini|setup\.cfg)$", re.I)


def file_kind(rel):
    if os.path.basename(rel) == "__init__.py":
        return "neutral"   # package marker, says nothing about what the component is
    ext = os.path.splitext(rel)[1].lower()
    if ext == ".sql":
        return "sql"
    if sc.TEST_RE.search(rel):
        return "tests"
    if ext in CONFIG_EXT or CONFIG_NAME.search(rel):
        return "config"
    return "code"


def all_repo_files(root):
    out = []
    for d, dirs, fs in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in sc.SKIP_DIRS and not x.startswith("."))
        out += [os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/") for f in sorted(fs)]
    return out


def thin_kind(files):
    """'tests' / 'sql' / 'config' when every file in a component is that kind of thing, else None."""
    kinds = {file_kind(f) for f in files} - {"neutral"}
    if not kinds or "code" in kinds:
        return None
    if "tests" in kinds:
        return "tests"
    if "sql" in kinds:
        return "sql"
    return "config"


def slug(text, n=36):
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return (s or "x")[:n].strip("_") or "x"


def source_files(scan_paths, root, include_tests):
    seen = []
    for full in sc.walk([os.path.abspath(p) for p in scan_paths], root, include_tests):
        seen.append(os.path.relpath(full, root).replace(os.sep, "/"))
    return sorted(set(seen))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--scan", nargs="*", help="folders that count as 'the codebase' for coverage (default: --root)")
    ap.add_argument("--include-tests", action="store_true")
    ap.add_argument("--kinds", default=DEFAULT_KINDS)
    ap.add_argument("-o", "--out")
    ap.add_argument("--dry-run", action="store_true", help="report coverage only; do not write")
    a = ap.parse_args()

    root = os.path.abspath(a.root)
    kinds = set(k.strip() for k in a.kinds.split(",") if k.strip())
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)

    scan_paths = [p if os.path.isabs(p) else os.path.join(root, p) for p in (a.scan or [root])]
    universe = source_files(scan_paths, root, a.include_tests)
    if not universe:
        print(f"ERROR: no source files found under {scan_paths}. Check --root / --scan.", file=sys.stderr)
        return 1
    comps = [e for e in model["elements"] if e.get("type") == "component"]

    # drop earlier generated code elements (and relationships hanging off them)
    removed = {e["id"] for e in model["elements"] if e.get("type") == "code" and "generated" in (e.get("tags") or [])}
    keep = [e for e in model["elements"] if e["id"] not in removed]
    dropped_rels = [r for r in model["relationships"] if r["from"] in removed or r["to"] in removed]
    rels = [r for r in model["relationships"] if r["from"] not in removed and r["to"] not in removed]

    # a hand-written code element at the same file:line is kept as is, no generated twin
    hand = {(e["evidence"][0].get("file"), e["evidence"][0].get("line")) for e in keep
            if e.get("type") == "code" and e.get("evidence")}
    new, owner, problems = [], {}, []
    used_ids = {e["id"] for e in keep}
    for c in comps:
        if not c.get("files"):
            continue
        inc, exc = matcher(c["files"]), matcher(c.get("files_exclude"))
        files = [f for f in universe if inc(f) and not exc(f)]
        if not files:
            problems.append(f"component '{c['id']}': files {c['files']} matched no source files")
        for rel in files:
            if rel in owner and owner[rel] != c["id"]:
                problems.append(f"{rel} is claimed by both '{owner[rel]}' and '{c['id']}' (kept the first)")
                continue
            owner[rel] = c["id"]
            for s in sc.scan_file(os.path.join(root, rel), root):
                if s["kind"] not in kinds:
                    continue
                if s["kind"] == "const" and not s["exported"]:
                    continue
                if (rel, s["line"]) in hand:
                    continue
                base = f"{c['id']}__{slug(s['name'])}_{s['line']}"
                eid, n = base, 2
                while eid in used_ids:
                    eid, n = f"{base}_{n}", n + 1
                used_ids.add(eid)
                name = s["name"] + "()" if s["kind"] in ("function", "method") else s["name"]
                kind_word = {"function": "function", "method": "method", "class": "class", "type": "type", "route": "route", "const": "constant"}[s["kind"]]
                desc = s["doc"] or f"{'Exported ' if s['exported'] else ''}{kind_word} in {os.path.basename(rel)}" + (f" ({s['note'].lstrip('-> ').strip()})" if s["note"] else "")
                new.append({"id": eid, "type": "code", "parent": c["id"], "name": name, "description": desc, "status": "observed",
                            "tags": ["generated", s["kind"]], "group": rel, "exported": s["exported"], "evidence": [{"file": rel, "line": s["line"]}]})

    # evidence that points at line 1 of a file the component owns: move it to the first symbol there
    first_line = {}
    for e in new:
        k = (e["parent"], e["group"])
        first_line[k] = min(first_line.get(k, 10**9), e["evidence"][0]["line"])
    for c in comps:
        for ev in c.get("evidence") or []:
            if ev.get("line") == 1 and (c["id"], ev.get("file")) in first_line:
                ev["line"] = first_line[(c["id"], ev["file"])]

    # tag components that are only tests, SQL or config: a thin code level is normal for them (the validator skips them)
    everything = all_repo_files(root)
    for c in comps:
        c["tags"] = [t for t in (c.get("tags") or []) if not t.startswith("kind:")]
        if c.get("files"):
            inc, exc = matcher(c["files"]), matcher(c.get("files_exclude"))
            mine = [f for f in everything if inc(f) and not exc(f)]
        else:
            ev = (c.get("evidence") or [{}])[0].get("file", "").strip("/")
            mine = [f for f in everything if ev and (f == ev or f.startswith(ev + "/"))] if ev and os.path.isdir(os.path.join(root, ev)) else []
        k = thin_kind(mine)
        if k:
            c["tags"].append("kind:" + k)
        if not c["tags"]:
            c.pop("tags")

    unassigned = [f for f in universe if f not in owner]
    by_dir = {}
    for f in unassigned:
        d = f.rsplit("/", 1)[0] if "/" in f else "."
        by_dir[d] = by_dir.get(d, 0) + 1
    model["coverage"] = {
        "files_total": len(universe), "files_assigned": len(owner),
        "percent": round(100 * len(owner) / max(len(universe), 1), 1),
        "code_elements": len(new),
        "unassigned_by_folder": dict(sorted(by_dir.items(), key=lambda kv: -kv[1])[:25]),
    }
    model["elements"] = keep + new
    model["relationships"] = rels

    cov = model["coverage"]
    print(f"{len(new)} code elements generated in {len(owner)} files across {sum(1 for c in comps if c.get('files'))} components")
    print(f"coverage: {len(owner)}/{len(universe)} source files owned by a component ({cov['percent']}%)")
    if dropped_rels:
        print(f"removed {len(dropped_rels)} relationship(s) that referenced regenerated code elements; re-add them (or run the call finder)")
    for p in problems:
        print("WARN", p)
    if unassigned:
        print(f"unassigned: {len(unassigned)} files; biggest folders:")
        for d, n in list(cov["unassigned_by_folder"].items())[:10]:
            print(f"  {n:4d}  {d}")
    if a.dry_run:
        return 0
    stamp(model, "generate_code_level", root)
    out = a.out or a.model
    with open(out, "w", encoding="utf-8") as f:
        json.dump(model, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
