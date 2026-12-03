#!/usr/bin/env python3
"""Git churn: how often each file changes, how many of those changes are fixes, and who touches it.

Reads `git log` and writes into a c4-model.json:
  * top-level `churn`: window, commit count and per-file stats (commits, fixes, authors, lines added/deleted,
    first/last change). Renames are followed, so history is kept across a move. Files that no longer exist
    are dropped.
  * `churn` on every component: commits, fixes, files changed, hottest file
  * findings
      churn_hotspot     the most-changed source files
      churn_fix_heavy   files where at least half of the changes are fixes (patched again and again)
      churn_compound    heavily changed files that other findings (cycles, duplicates, missing RLS...) also name

A "fix" is a commit whose message says fix, bug, hotfix, patch, revert, regression or broken. That is a
heuristic on commit messages, so read the counts as a signal, not a measurement. Shallow clones and
squash-merged history undercount.

Usage:
  find_churn.py MODEL.json --root REPO [--since "12 months ago"] [--top 10] [-o OUT.json]
Re-running replaces earlier churn findings. Python stdlib only.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from stamp import stamp  # noqa: E402
import scan_symbols as sc  # noqa: E402
from generate_code_level import matcher  # noqa: E402

FIX_RX = re.compile(r"\b(fix(?:es|ed|ing)?|bug(?:s|fix)?|hotfix|patch(?:es|ed)?|revert(?:s|ed)?|regression|broken)\b", re.I)
NOISE = re.compile(r"(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?|Cargo\.lock|poetry\.lock|CHANGELOG[^/]*)$|\.snap$|\.min\.(js|css)$")
CODEISH = set(sc.EXTS) | {".sql"}


def parse_path(p):
    """numstat path -> (old, new) handling `a/{b => c}/d` and `a => b`."""
    m = re.match(r"^(.*)\{(.*) => (.*)\}(.*)$", p)
    if m:
        pre, old, new, post = m.groups()
        return (re.sub(r"//+", "/", pre + old + post), re.sub(r"//+", "/", pre + new + post))
    if " => " in p:
        old, new = p.split(" => ", 1)
        return old, new
    return p, p


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--since", help='only commits after this (anything git accepts: "2025-01-01", "12 months ago")')
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)

    cmd = ["git", "-C", root, "log", "--no-merges", "-M", "--numstat", "--format=%x01%H%x02%an%x02%aI%x02%s"]
    if a.since:
        cmd.append(f"--since={a.since}")
    cmd += ["--", "."]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    except FileNotFoundError:
        print("ERROR: git is not installed or not on PATH.", file=sys.stderr)
        return 1
    if r.returncode != 0:
        print(f"ERROR: git log failed in {root}: {r.stderr.strip() or 'not a git repository?'}", file=sys.stderr)
        return 1

    alias = {}  # path at an older commit -> its current name (log runs newest first)
    stats = defaultdict(lambda: {"commits": 0, "fixes": 0, "authors": set(), "added": 0, "deleted": 0, "first": None, "last": None})
    total, dates = 0, []
    for rec in r.stdout.split("\x01")[1:]:
        head, _, body = rec.partition("\n")
        parts = head.split("\x02")
        if len(parts) < 4:
            continue
        _, author, date, subject = parts[0], parts[1], parts[2], "\x02".join(parts[3:])
        total += 1
        dates.append(date)
        is_fix = bool(FIX_RX.search(subject))
        seen = set()
        for line in body.strip().split("\n"):
            cols = line.split("\t")
            if len(cols) != 3:
                continue
            add, dele, path = cols
            old, new = parse_path(path)
            cur = alias.get(new, new)
            if old != new:
                alias[old] = cur
            if cur in seen:
                continue
            seen.add(cur)
            s = stats[cur]
            s["commits"] += 1
            s["fixes"] += is_fix
            s["authors"].add(author)
            s["added"] += int(add) if add.isdigit() else 0
            s["deleted"] += int(dele) if dele.isdigit() else 0
            s["last"] = s["last"] or date
            s["first"] = date

    files = {}
    for p, s in stats.items():
        if os.path.isfile(os.path.join(root, p)) and not NOISE.search(p):
            files[p] = {"commits": s["commits"], "fixes": s["fixes"], "authors": len(s["authors"]), "added": s["added"],
                        "deleted": s["deleted"], "first": s["first"], "last": s["last"]}
    model["churn"] = {"since": a.since, "commits": total, "range": [min(dates)[:10], max(dates)[:10]] if dates else None,
                      "files": dict(sorted(files.items(), key=lambda kv: -kv[1]["commits"])[:4000])}
    model["findings"] = [f for f in model.get("findings", []) if not f["kind"].startswith("churn_")]

    # components
    by = {e["id"]: e for e in model["elements"]}
    comp_files, claimed = defaultdict(set), set()
    for e in model["elements"]:
        if e.get("type") == "component" and e.get("files"):
            inc, exc = matcher(e["files"]), matcher(e.get("files_exclude"))
            for p in files:
                if p not in claimed and inc(p) and not exc(p):
                    claimed.add(p)
                    comp_files[e["id"]].add(p)
    for e in model["elements"]:  # components without globs: fall back to the files their code elements live in
        if e.get("type") == "code" and e.get("evidence") and e.get("parent") in by and not by[e["parent"]].get("files"):
            comp_files[e["parent"]].add(e["evidence"][0]["file"])
    for cid, fs in comp_files.items():
        have = [f for f in fs if f in files]
        if have:
            hot = max(have, key=lambda f: files[f]["commits"])
            by[cid]["churn"] = {"commits": sum(files[f]["commits"] for f in have), "fixes": sum(files[f]["fixes"] for f in have),
                                "files": len(have), "hottest": hot}

    findings = []
    code = sorted(((p, s) for p, s in files.items() if os.path.splitext(p)[1].lower() in CODEISH), key=lambda kv: (-kv[1]["commits"], kv[0]))

    def row(p, s, **extra):
        return {"file": p, "commits": s["commits"], "fixes": s["fixes"], "authors": s["authors"], "last": s["last"], **extra}

    window = f"since {a.since}" if a.since else (f"{model['churn']['range'][0]} to {model['churn']['range'][1]}" if dates else "no history")
    hot = [(p, s) for p, s in code if s["commits"] >= 2][:a.top]
    if hot:
        findings.append({"kind": "churn_hotspot", "score": 1.0, "elements": [], "files": [row(p, s) for p, s in hot],
                         "summary": f"Most-changed source files ({window}): " + ", ".join(f"{p} ({s['commits']} commits, {s['fixes']} fixes, {s['authors']} author{'s' if s['authors'] != 1 else ''})" for p, s in hot[:6]) + (" ..." if len(hot) > 6 else ""),
                         "evidence": [{"file": p, "line": 1} for p, _ in hot[:10]]})
    heavy = [(p, s) for p, s in code if s["commits"] >= 5 and s["fixes"] * 2 >= s["commits"]][:a.top]
    if heavy:
        findings.append({"kind": "churn_fix_heavy", "score": 1.0, "elements": [], "files": [row(p, s, fix_ratio=round(s["fixes"] / s["commits"], 2)) for p, s in heavy],
                         "summary": f"{len(heavy)} file{'s are' if len(heavy) != 1 else ' is'} mostly changed by fixes (patched again and again): " + ", ".join(f"{p} ({s['fixes']} of {s['commits']})" for p, s in heavy[:6]),
                         "evidence": [{"file": p, "line": 1} for p, _ in heavy[:10]],
                         "note": "A fix is a commit message that says fix, bug, hotfix, patch, revert, regression or broken."})
    # compound: top-quartile churn that other findings also name
    named = defaultdict(set)
    for f in model["findings"]:
        for e in f.get("evidence") or []:
            if e.get("file"):
                named[e["file"]].add(f["kind"])
        for x in f.get("files") or []:
            for p in (x if isinstance(x, list) else [x.get("file") if isinstance(x, dict) else x]):
                if isinstance(p, str) and "/" in p or (isinstance(p, str) and "." in p):
                    named[p].add(f["kind"])
    if code:
        counts = sorted(s["commits"] for _, s in code)
        cut = max(5, counts[int(len(counts) * 0.75)])
        both = [(p, s) for p, s in code if s["commits"] >= cut and named.get(p)]
        if both:
            findings.append({"kind": "churn_compound", "score": 1.0, "elements": [],
                             "files": [row(p, s, kinds=sorted(named[p])) for p, s in both[:a.top]],
                             "summary": f"{len(both)} heavily changed file{'s also have' if len(both) != 1 else ' also has'} other findings: " + ", ".join(f"{p} ({s['commits']} commits; {', '.join(sorted(named[p]))})" for p, s in both[:4]),
                             "evidence": [{"file": p, "line": 1} for p, _ in both[:10]],
                             "note": "Code that keeps changing and also has structural problems is where the next bug is most likely."})
    for i, f in enumerate(findings, 1):
        f["id"] = f"ch{i}"
    model["findings"] += findings

    stamp(model, "find_churn", root)
    out = a.out or a.model
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"{total} commits ({window}), {len(files)} existing files with history")
    for f in findings:
        print(f"  [{f['kind']}] {f['summary'][:260]}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
