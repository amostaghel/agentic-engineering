#!/usr/bin/env python3
"""Code-quality scores: grade every component from what the code and the other layers show.

Writes `quality` on each component ({score 0-100, grade A-F, reasons[]}), a top-level `quality` summary and
`quality_*` findings:
  quality_long_function   functions over 80 lines (hard to read, test and change)
  quality_huge_file       files over 600 lines
  quality_untested        components with source files but no test file that mentions any of them
  quality_low_score       components scoring under 60

The score starts at 100 and loses points per reason (each capped):
  long function -8 each (max 24), huge file -12 each (max 24), no tests -15, mostly undocumented exports -10,
  high-severity security findings -12 each (max 24), medium -4 each (max 12),
  copied code / import loops touching the component -5 each (max 15).
Run it LAST so it can use the findings of the other layers. It is a heuristic to find where to look first,
not a verdict: the reasons say exactly what was counted. Re-running replaces earlier quality_* findings.

Usage:
  find_quality.py MODEL.json --root REPO [-o OUT.json]
Python stdlib only.
"""
import argparse
import json
import os
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from stamp import stamp  # noqa: E402
import scan_symbols as sc  # noqa: E402
from generate_code_level import matcher  # noqa: E402

LONG_FN, HUGE_FILE, LOW = 80, 600, 60
OVERLAP_KINDS = {"duplicate", "duplicate_file", "cycle_files"}


def grade(score):
    return "A" if score >= 90 else "B" if score >= 80 else "C" if score >= 70 else "D" if score >= 60 else "F"


def finding_files(f):
    out = {e["file"] for e in f.get("evidence") or [] if isinstance(e, dict) and e.get("file")}
    out |= {e["file"] for e in f.get("examples") or [] if isinstance(e, dict) and e.get("file")}
    out |= {x for x in f.get("files") or [] if isinstance(x, str)}
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)
    model["findings"] = [f for f in model.get("findings", []) if not f["kind"].startswith("quality_")]

    paths = [os.path.relpath(p, root).replace(os.sep, "/") for p in sc.walk([root], root, True)]
    tests = {p: None for p in paths if sc.TEST_RE.search(p)}
    source = [p for p in paths if p not in tests]

    comp_files, claimed = defaultdict(list), set()
    for e in model["elements"]:
        if e.get("type") == "component" and e.get("files"):
            inc, exc = matcher(e["files"]), matcher(e.get("files_exclude"))
            for p in source:
                if p not in claimed and inc(p) and not exc(p):
                    claimed.add(p)
                    comp_files[e["id"]].append(p)

    def read(p):
        try:
            with open(os.path.join(root, p), encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError:
            return ""

    test_text = "\n".join(read(p) for p in tests)
    long_fns, huge = [], []
    lines_of, exports = {}, {}
    for cid, fs in comp_files.items():
        ex = [0, 0]
        for p in fs:
            n = read(p).count("\n") + 1
            lines_of[p] = n
            if n > HUGE_FILE:
                huge.append((p, 1, f"{n} lines", cid))
            for s in sc.scan_file(os.path.join(root, p), root):
                size = (s["end"] or s["line"]) - s["line"] + 1
                if s["kind"] in ("function", "method") and size > LONG_FN:
                    long_fns.append((p, s["line"], f"{s['name']}: {size} lines", cid))
                if s["exported"] and s["kind"] in ("function", "class", "method"):
                    ex[0] += 1
                    ex[1] += 1 if s["doc"] else 0
        exports[cid] = ex

    by = {e["id"]: e for e in model["elements"]}
    other = [f for f in model["findings"]]
    scores, findings, untested = {}, [], []
    for cid, fs in comp_files.items():
        fset = set(fs)
        pen, reasons = 0, []
        nl = sum(1 for x in long_fns if x[3] == cid)
        if nl:
            pen += min(24, 8 * nl)
            reasons.append(f"{nl} long function{'s' if nl != 1 else ''} (over {LONG_FN} lines)")
        nh = sum(1 for x in huge if x[3] == cid)
        if nh:
            pen += min(24, 12 * nh)
            reasons.append(f"{nh} huge file{'s' if nh != 1 else ''} (over {HUGE_FILE} lines)")
        stems = {os.path.splitext(os.path.basename(p))[0] for p in fs}
        stems = {s_ for s_ in stems if s_ and s_ != "index"}
        if fs and not any(re.search(r"(?<![\w])" + re.escape(s_) + r"(?![\w])", test_text) for s_ in stems):
            pen += 15
            reasons.append("no test file mentions this component's files")
            untested.append(cid)
        tot, doc = exports.get(cid, [0, 0])
        if tot >= 5 and doc / tot < 0.2:
            pen += 10
            reasons.append(f"{tot - doc} of {tot} exported symbols have no doc comment")
        hi = sum(1 for f in other if f["kind"].startswith("sec_") and f.get("severity") == "high" and finding_files(f) & fset)
        med = sum(1 for f in other if f["kind"].startswith("sec_") and f.get("severity") == "medium" and finding_files(f) & fset)
        if hi:
            pen += min(24, 12 * hi)
            reasons.append(f"{hi} high-severity security finding{'s' if hi != 1 else ''}")
        if med:
            pen += min(12, 4 * med)
            reasons.append(f"{med} medium security finding{'s' if med != 1 else ''}")
        ov = sum(1 for f in other if f["kind"] in OVERLAP_KINDS and finding_files(f) & fset)
        if ov:
            pen += min(15, 5 * ov)
            reasons.append(f"{ov} copied-code or import-loop finding{'s' if ov != 1 else ''}")
        score = max(0, 100 - pen)
        scores[cid] = score
        by[cid]["quality"] = {"score": score, "grade": grade(score), "reasons": reasons}

    def add(kind, rows, summary, note, elements=()):
        if rows or elements:
            findings.append({"kind": kind, "score": 1.0, "elements": sorted(set(elements)), "count": len(rows) or len(elements), "summary": summary, "note": note,
                             "examples": [{"file": f, "line": l, "detail": d} for f, l, d, *_ in rows[:60]],
                             "evidence": [{"file": f, "line": l} for f, l, *_ in rows[:10]]})

    long_fns.sort(key=lambda x: -int(re.search(r"(\d+) lines", x[2]).group(1)))
    add("quality_long_function", long_fns, f"{len(long_fns)} functions over {LONG_FN} lines, longest: {long_fns[0][2]} ({long_fns[0][0]})" if long_fns else "",
        "Long functions usually do several jobs. Split by job so each part can be read and tested alone.", [x[3] for x in long_fns])
    huge.sort(key=lambda x: -int(x[2].split()[0]))
    add("quality_huge_file", huge, f"{len(huge)} files over {HUGE_FILE} lines, largest: {huge[0][0]} ({huge[0][2]})" if huge else "",
        "Very large files tend to mix concerns and collect conflicting edits.", [x[3] for x in huge])
    if untested:
        findings.append({"kind": "quality_untested", "score": 1.0, "elements": sorted(untested), "count": len(untested), "examples": [], "evidence": [],
                         "summary": f"{len(untested)} component{'s' if len(untested) != 1 else ''} with no test mentioning their files: " + ", ".join(by[c]["name"] for c in sorted(untested)[:8]),
                         "note": "A name match is a rough signal; a component can be tested through another file. Check before trusting it."})
    low = sorted((c for c, s_ in scores.items() if s_ < LOW), key=lambda c: scores[c])
    if low:
        findings.append({"kind": "quality_low_score", "score": 1.0, "elements": low, "count": len(low), "examples": [], "evidence": [],
                         "summary": f"{len(low)} component{'s' if len(low) != 1 else ''} score under {LOW}: " + ", ".join(f"{by[c]['name']} ({scores[c]})" for c in low[:8]),
                         "note": "Open the component to see which reasons were counted."})
    for i, f in enumerate(findings, 1):
        f["id"] = f"q{i}"
    model["findings"] += findings
    grades = defaultdict(int)
    for s_ in scores.values():
        grades[grade(s_)] += 1
    model["quality"] = {"components": len(scores), "average": round(sum(scores.values()) / len(scores)) if scores else None, "grades": dict(sorted(grades.items()))}
    stamp(model, "find_quality", root)
    out = a.out or a.model
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"scored {len(scores)} components, average {model['quality']['average']}, grades {model['quality']['grades']}")
    for c in sorted(scores, key=scores.get)[:8]:
        print(f"  {scores[c]:>3} {by[c]['name']}: " + "; ".join(by[c]["quality"]["reasons"])[:200])
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
