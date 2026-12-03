#!/usr/bin/env python3
"""Circular dependencies: find loops in what imports what and in what calls what.

Writes `cycle_*` findings into a c4-model.json:
  cycle_files       files that import each other in a loop (a -> b -> c -> a), with the import line of each hop.
                    TypeScript `import type` is ignored: it vanishes at build time and makes harmless loops.
  cycle_components  components whose code calls into each other in a loop (needs find_calls.py first;
                    only generated call relationships count, so web <-> api request/response is not a cycle)

A loop makes code hard to change or test in isolation: touching any member can break all of them.
Some loops are deliberate; each finding shows one concrete loop to follow.

Usage:
  find_cycles.py MODEL.json --root REPO [-o OUT.json]
Re-running replaces earlier cycle_* findings. Python stdlib only.
"""
import argparse
import json
import os
import sys
from collections import defaultdict, deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from stamp import stamp  # noqa: E402
import scan_symbols as sc  # noqa: E402
from find_calls import Finder, JS_IMPORT, JS_REQUIRE, JS_REEXPORT  # noqa: E402


def sccs(graph):
    """Tarjan, iterative. graph: node -> iterable of nodes. Returns components of size >= 2."""
    index, low, on, stack, out, counter = {}, {}, set(), [], [], [0]
    for root in sorted(graph):
        if root in index:
            continue
        work = [(root, iter(sorted(graph[root])))]
        index[root] = low[root] = counter[0]
        counter[0] += 1
        stack.append(root)
        on.add(root)
        while work:
            node, it = work[-1]
            advanced = False
            for nxt in it:
                if nxt not in graph:
                    continue
                if nxt not in index:
                    index[nxt] = low[nxt] = counter[0]
                    counter[0] += 1
                    stack.append(nxt)
                    on.add(nxt)
                    work.append((nxt, iter(sorted(graph[nxt]))))
                    advanced = True
                    break
                if nxt in on:
                    low[node] = min(low[node], index[nxt])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[node])
            if low[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                if len(comp) >= 2:
                    out.append(sorted(comp))
    return sorted(out, key=lambda c: (-len(c), c))


def one_loop(graph, members):
    """Shortest loop through the first member, as [a, b, ..., a]."""
    members = set(members)
    start = sorted(members)[0]
    prev = {}
    q = deque()
    for n in sorted(graph[start]):
        if n in members:
            prev[n] = start
            q.append(n)
    while q:
        cur = q.popleft()
        if cur == start:
            break
        for n in sorted(graph[cur]):
            if n in members and n not in prev:
                prev[n] = cur
                q.append(n)
    if start not in prev:
        return [start]
    path, cur = [start], prev[start]
    while cur != start:
        path.append(cur)
        cur = prev[cur]
    path.append(start)
    return list(reversed(path))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)
    model["findings"] = [f for f in model.get("findings", []) if not f["kind"].startswith("cycle_")]

    fd = Finder(model, root)
    graph, lines = defaultdict(set), {}
    for f in sorted(fd.files):
        if sc.TEST_RE.search(f):
            continue
        graph[f]
        raw, _, lang = fd.text(f)
        if lang == "js":
            rawl = raw.split("\n")
            for rx in (JS_IMPORT, JS_REQUIRE, JS_REEXPORT):
                for m in rx.finditer(raw):
                    if rx is JS_IMPORT and raw[m.start():m.start() + 12].replace("\n", " ").startswith("import type"):
                        continue
                    tgt = fd.resolve_js(m.group(2), f)
                    if tgt and tgt != f and not sc.TEST_RE.search(tgt):
                        graph[f].add(tgt)
                        lines.setdefault((f, tgt), raw.count("\n", 0, m.start()) + 1)
        elif lang == "py":
            named, ns = fd.imports(f)
            targets = {t for t, _ in named.values() if t} | {t for t in ns.values() if t}
            for tgt in targets:
                if tgt != f and not sc.TEST_RE.search(tgt):
                    graph[f].add(tgt)
                    stem = os.path.splitext(os.path.basename(tgt))[0]
                    ln = next((i for i, l in enumerate(raw.split("\n"), 1) if l.lstrip().startswith(("import ", "from ")) and stem in l), 1)
                    lines.setdefault((f, tgt), ln)
    for f in list(graph):
        graph[f] = {t for t in graph[f] if t in graph}

    findings = []
    comp_of_file = {}
    fd.build_symbols()
    for s in fd.syms:
        comp_of_file.setdefault(s["file"], s["comp"])
    for members in sccs(graph):
        loop = one_loop(graph, members)
        shown = " → ".join(loop) if len(loop) <= 8 else " → ".join(loop[:7]) + f" → … → {loop[0]}"
        extra = f" (and {len(members) - len(set(loop[:-1]))} more files in the same tangle)" if len(members) > len(set(loop[:-1])) else ""
        findings.append({"kind": "cycle_files", "score": 1.0, "elements": [], "files": members[:80], "size": len(members),
                         "components": sorted({comp_of_file[m] for m in members if comp_of_file.get(m)}),
                         "summary": f"{len(members)} files import each other in a loop: {shown}{extra}",
                         "evidence": [{"file": x, "line": lines.get((x, y), 1)} for x, y in zip(loop, loop[1:])][:12]})

    # components: only generated call relationships
    by = {e["id"]: e for e in model["elements"]}

    def comp_of(i):
        while i and by[i]["type"] not in ("component",):
            i = by[i].get("parent")
            if i is None or i not in by:
                return None
        return i

    cg, hop_ev = defaultdict(set), {}
    for r in model["relationships"]:
        if not r.get("generated") or r["from"] not in by or r["to"] not in by:
            continue
        x, y = comp_of(r["from"]), comp_of(r["to"])
        if x and y and x != y:
            cg[x].add(y)
            cg[y]
            hop_ev.setdefault((x, y), (r.get("evidence") or [{"file": "", "line": 1}])[0])
    for members in sccs(cg):
        loop = one_loop(cg, members)
        names = [by[c]["name"] for c in loop]
        findings.append({"kind": "cycle_components", "score": 1.0, "elements": members,
                         "summary": f"{len(members)} components call into each other in a loop: " + " → ".join(names),
                         "evidence": [hop_ev[(x, y)] for x, y in zip(loop, loop[1:]) if (x, y) in hop_ev][:12]})

    for i, f in enumerate(findings, 1):
        f["id"] = f"cyc{i}"
    model["findings"] += findings
    stamp(model, "find_cycles", root)
    out = a.out or a.model
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    nf = sum(1 for f in findings if f["kind"] == "cycle_files")
    print(f"{nf} import loops between files, {len(findings) - nf} call loops between components")
    for f in findings:
        print(f"  [{f['kind']}] {f['summary'][:260]}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
