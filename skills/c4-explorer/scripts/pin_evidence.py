#!/usr/bin/env python3
"""Pin vague evidence to a real line.

The validator warns when evidence "points at line 1" and when a box is only "inferred". Both usually mean a
component cites a folder (`src/pages`), a path that does not exist, or the top of a file. This script finds the
line that actually shows the code exists and rewrites the evidence:

  folder or missing path   -> the component's files (its `files` globs, else the folder / name prefix), then the file with the
                              most exported symbols, then that file's first exported symbol
  file cited at line 1     -> its first exported symbol, else its first symbol, else its first line that is not
                              blank, a comment or an import (e.g. the first `[section]` of a config file)

A box that was `inferred` and gets pinned to a real symbol in its own files becomes `observed`: the code is right there.
Left alone: elements tagged generated/db-generated, code elements, assumptions, evidence that is not at line 1,
and paths nothing can be found for. Relationships are pinned the same way (file case only; their status is unchanged).
Re-running changes nothing.

Usage:
  pin_evidence.py MODEL.json --root REPO [-o OUT.json]
Python stdlib only.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from stamp import stamp  # noqa: E402
import scan_symbols as sc  # noqa: E402
from generate_code_level import matcher  # noqa: E402

SKIP_TAGS = {"generated", "db-generated"}
BORING = re.compile(r"^\s*($|#|//|/\*|\*|--|<!--|import\b|from\b|use\b|package\b|\"use |'use )")


class Pinner:
    def __init__(self, root):
        self.root = root
        self.files = [os.path.relpath(p, root).replace(os.sep, "/") for p in sc.walk([root], root, False)]
        self.cache = {}

    def symbols(self, rel):
        if rel not in self.cache:
            try:
                self.cache[rel] = sc.scan_file(os.path.join(self.root, rel), self.root)
            except (OSError, UnicodeError):
                self.cache[rel] = []
        return self.cache[rel]

    def line_in(self, rel):
        syms = self.symbols(rel)
        exported = [s for s in syms if s["exported"]]
        pick = (exported or syms)
        if pick:
            return min(s["line"] for s in pick)
        try:
            with open(os.path.join(self.root, rel), encoding="utf-8", errors="replace") as f:
                for i, l in enumerate(f, 1):
                    if not BORING.match(l):
                        return i
        except OSError:
            pass
        return None

    def candidates(self, path, globs, excl):
        """The cited folder first, then files sharing the cited name, then the component's own globs."""
        path = path.strip("/")
        if os.path.isdir(os.path.join(self.root, path)):
            hits = [f for f in self.files if f.startswith(path + "/")]
            direct = [f for f in hits if "/" not in f[len(path) + 1:] and self.line_in(f)]
            if direct:
                return direct   # a folder's own files describe it better than something buried in a sub-folder
            if hits:
                return hits
        stem = os.path.splitext(path)[0]
        hits = [f for f in self.files if stem and f.startswith(stem)] if not os.path.isdir(os.path.join(self.root, path)) else []
        if hits:
            return hits
        if globs:
            inc, exc = matcher(globs), matcher(excl)
            return [f for f in self.files if inc(f) and not exc(f)]
        return []

    def weight(self, rel):
        """Exported things that are code (not type-only declarations); falls back to any symbol."""
        syms = self.symbols(rel)
        return sum(1 for s in syms if s["exported"] and s["kind"] != "type") or 0

    def pin(self, ev, globs=None, excl=None):
        """Returns (file, line) or None."""
        path = ev["file"].strip("/")
        full = os.path.join(self.root, path)
        if os.path.isfile(full):
            if ev.get("line", 1) != 1:
                return None
            line = self.line_in(path)
            return (path, line) if line and line != 1 else None
        cands = [c for c in self.candidates(path, globs, excl) if self.line_in(c)]
        if not cands:
            return None
        best = max(cands, key=lambda c: (self.weight(c), len(self.symbols(c)), -len(c), c))
        line = self.line_in(best)
        return (best, line) if line else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)
    pn = Pinner(root)
    pinned_el = pinned_rel = promoted = 0
    for e in model["elements"]:
        if e.get("type") == "code" or e.get("assumption") or SKIP_TAGS & set(e.get("tags") or []):
            continue
        changed = False
        for ev in e.get("evidence") or []:
            vague = ev.get("line", 1) == 1 or not os.path.isfile(os.path.join(root, ev["file"].strip("/")))
            if not vague:
                continue
            res = pn.pin(ev, e.get("files"), e.get("files_exclude"))
            if res:
                ev["file"], ev["line"] = res
                changed = True
        if changed:
            pinned_el += 1
            if e.get("status") == "inferred":
                e["status"] = "observed"
                promoted += 1
    for r in model["relationships"]:
        for ev in r.get("evidence") or []:
            if ev.get("line", 1) == 1 and os.path.isfile(os.path.join(root, ev["file"].strip("/"))):
                res = pn.pin(ev)
                if res:
                    ev["file"], ev["line"] = res
                    pinned_rel += 1
    stamp(model, "pin_evidence", root)
    out = a.out or a.model
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"pinned evidence on {pinned_el} elements ({promoted} now observed) and {pinned_rel} relationships")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
