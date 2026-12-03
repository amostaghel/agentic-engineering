#!/usr/bin/env python3
"""Call finder: add code-level "who calls whom" relationships to a c4-model.json.

For every code element it reads the function body (exact start and end line), extracts calls and JSX
renders, resolves them through the file's imports to another code element, and writes one relationship
per caller/callee pair with the first call site as evidence. It also tags code that nothing references.

Confidence (written on every relationship):
  high    the callee is defined in the same file, or reached through an import that resolves to a file
  medium  no import to follow, but the callee name is unique in the whole model (shown dashed)
Ambiguous names and anything imported from an external package are skipped, never guessed.

Usage:
  find_calls.py MODEL.json --root REPO [--min-confidence medium|high] [-o OUT.json] [--top 15]

Re-running replaces earlier generated relationships; hand-written ones are kept.
Tags added to code elements: "unreferenced" (the name appears nowhere else in the source) and
"tests_only" (it appears only in test files). Both are candidates to check, not proof: framework entry
points, exported library APIs and names used from non-source files can look unreferenced.
Python stdlib only.
"""
import argparse
import ast
import json
import os
import posixpath
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from stamp import stamp  # noqa: E402
import scan_symbols as sc  # noqa: E402

CALLABLE = {"function", "method", "class"}
JS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
CALL = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(")
DOTCALL = re.compile(r"(?:([A-Za-z_$][\w$]*)\s*)?(?:\?\.|\.)\s*([A-Za-z_$][\w$]*)\s*\(")
JSX = re.compile(r"(?<![\w$])<([A-Z][\w$]*)")
DECL_WORDS = ("def", "function", "fn", "func", "class", "fun", "interface", "struct", "enum", "trait")
COMMON = {"handle", "render", "update", "delete", "create", "fetch", "submit", "parse", "format", "validate", "process",
          "execute", "search", "select", "insert", "remove", "initialize", "serialize", "toString", "dispatch", "request",
          "response", "callback", "resolve", "reject", "emit", "listen", "connect", "close", "start", "reset", "build"}
JS_IMPORT = re.compile(r"""import\s+(?:type\s+)?([^;'"]*?)\s*from\s*['"]([^'"]+)['"]""", re.S)
JS_REQUIRE = re.compile(r"""(?:const|let|var)\s+(\{[^}]*\}|[\w$]+)\s*=\s*require\(\s*['"]([^'"]+)['"]\s*\)""")
JS_REEXPORT = re.compile(r"""export\s*(\*|\{[^}]*\})\s*from\s*['"]([^'"]+)['"]""")


def short(name):
    n = name[:-2] if name.endswith("()") else name
    return n, n.split(".")[-1]


def parse_clause(clause):
    """'Def, { a, b as c }' / '* as N' -> [(local, imported)] where imported is a name, 'default' or '*'."""
    out, clause = [], clause.strip()
    m = re.search(r"\{([^}]*)\}", clause)
    if m:
        for part in m.group(1).split(","):
            part = re.sub(r"^type\s+", "", part.strip())
            if not part:
                continue
            if " as " in part:
                a, b = [x.strip() for x in part.split(" as ", 1)]
                out.append((b, a))
            else:
                out.append((part, part))
        clause = clause[:m.start()] + clause[m.end():]
    clause = clause.strip().strip(",").strip()
    if clause.startswith("*"):
        mm = re.match(r"\*\s*as\s+([\w$]+)", clause)
        if mm:
            out.append((mm.group(1), "*"))
    elif clause:
        d = clause.split(",")[0].strip()
        if re.match(r"^[\w$]+$", d):
            out.append((d, "default"))
    return out


class Finder:
    def __init__(self, model, root):
        self.model, self.root = model, root
        self.files = {}  # rel -> abs
        for full in sc.walk([root], root, True):
            self.files[os.path.relpath(full, root).replace(os.sep, "/")] = full
        self.syms = []  # dicts for code elements we can use
        self.by_file, self.by_full, self.by_short = {}, {}, {}
        self.text_cache, self.imp_cache, self.reexp = {}, {}, {}
        self.unmatched = 0

    # ---------- symbol table ----------
    def build_symbols(self):
        scanned = {}
        for e in self.model["elements"]:
            if e.get("type") != "code" or not e.get("evidence") or "db-generated" in (e.get("tags") or []):
                continue
            ev = e["evidence"][0]
            f, line = ev.get("file"), ev.get("line")
            if f not in self.files or not line:
                self.unmatched += 1
                continue
            if f not in scanned:
                scanned[f] = {}
                for s in sc.scan_file(self.files[f], self.root):
                    scanned[f].setdefault(s["line"], []).append(s)
            full, sh = short(e["name"])
            cands = scanned[f].get(line, [])
            hit = next((c for c in cands if short(c["name"])[0] == full or c["name"] == full.split(" -> ")[0]), cands[0] if cands else None)
            if not hit:
                self.unmatched += 1
                continue
            kind = hit["kind"]
            sym = {"id": e["id"], "full": full, "short": sh, "kind": kind, "file": f, "line": line, "end": hit["end"], "comp": e.get("parent")}
            self.syms.append(sym)
            self.by_file.setdefault(f, []).append(sym)
            if kind in CALLABLE:
                self.by_full.setdefault((f, full), []).append(sym)
                self.by_short.setdefault(sh, []).append(sym)

    def file_sym(self, f, name, methods=False):
        for s in self.by_full.get((f, name), []):
            return s
        return None

    # ---------- imports ----------
    def text(self, f):
        if f not in self.text_cache:
            with open(self.files[f], encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
            lang = sc.EXTS.get(os.path.splitext(f)[1].lower())
            self.text_cache[f] = (raw, sc.strip_noise(raw, lang).split("\n"), lang)
        return self.text_cache[f]

    def pick_js(self, base):
        if base in self.files:
            return base
        stem, ext = os.path.splitext(base)
        bases = [base]
        if ext in (".js", ".jsx", ".mjs", ".cjs"):
            bases.append(stem)
        for b in bases:
            for x in JS_EXTS:
                if b + x in self.files:
                    return b + x
            for x in JS_EXTS:
                if f"{b}/index{x}" in self.files:
                    return f"{b}/index{x}"
        return None

    def resolve_js(self, spec, f):
        if spec.startswith("."):
            return self.pick_js(posixpath.normpath(posixpath.join(posixpath.dirname(f), spec)))
        rest = None
        for pre in ("@/", "~/", "#/", "src/"):
            if spec.startswith(pre):
                rest = spec[len(pre):] if pre != "src/" else spec
                break
        if rest is None:
            return None
        d = posixpath.dirname(f)
        while True:
            for sub in ("src", ""):
                got = self.pick_js(posixpath.normpath(posixpath.join(d, sub, rest)))
                if got:
                    return got
            if not d:
                return None
            d = posixpath.dirname(d)

    def resolve_py(self, module, level, f):
        parts = [p for p in module.split(".") if p] if module else []
        if level:
            base = posixpath.dirname(f)
            for _ in range(level - 1):
                base = posixpath.dirname(base)
            cands = [posixpath.join(base, *parts) + ".py", posixpath.join(base, *parts, "__init__.py")] if parts else [posixpath.join(base, "__init__.py")]
            return next((c for c in cands if c in self.files), None)
        if not parts:
            return None
        tail = "/".join(parts)
        best = None
        for c in (tail + ".py", tail + "/__init__.py"):
            for fl in self.files:
                if (fl == c or fl.endswith("/" + c)) and (best is None or len(fl) < len(best)):
                    best = fl
        return best

    def imports(self, f):
        """-> (named {local: (target_file|None, imported)}, ns {local: target_file})"""
        if f in self.imp_cache:
            return self.imp_cache[f]
        raw, _, lang = self.text(f)
        named, ns = {}, {}
        if lang == "js":
            pairs = [(parse_clause(m.group(1)), m.group(2)) for m in JS_IMPORT.finditer(raw)]
            pairs += [(parse_clause(m.group(1)), m.group(2)) for m in JS_REQUIRE.finditer(raw)]
            for clauses, spec in pairs:
                tgt = self.resolve_js(spec, f)
                for local, imported in clauses:
                    if imported == "*":
                        ns[local] = tgt
                    else:
                        named[local] = (tgt, imported)
            re_list = []
            for m in JS_REEXPORT.finditer(raw):
                tgt = self.resolve_js(m.group(2), f)
                if not tgt:
                    continue
                if m.group(1) == "*":
                    re_list.append(("*", tgt, None))
                else:
                    for part in m.group(1).strip("{} \n").split(","):
                        part = part.strip()
                        if part:
                            a, _, b = part.partition(" as ")
                            re_list.append((b.strip() or a.strip(), tgt, a.strip()))
            self.reexp[f] = re_list
        elif lang == "py":
            try:
                tree = ast.parse(raw)
            except SyntaxError:
                tree = None
            for n in ast.walk(tree) if tree else []:
                if isinstance(n, ast.Import):
                    for a in n.names:
                        tgt = self.resolve_py(a.name, 0, f)
                        if a.asname or "." not in a.name:
                            ns[a.asname or a.name] = tgt
                elif isinstance(n, ast.ImportFrom):
                    tgt = self.resolve_py(n.module or "", n.level, f)
                    for a in n.names:
                        local = a.asname or a.name
                        sub = self.resolve_py((n.module + "." if n.module else "") + a.name, n.level, f)
                        if tgt and self.file_sym(tgt, a.name):
                            named[local] = (tgt, a.name)
                        elif sub:
                            ns[local] = sub
                        else:
                            named[local] = (tgt, a.name)
        self.imp_cache[f] = (named, ns)
        return named, ns

    def lookup(self, f, name, depth=0):
        s = self.file_sym(f, name)
        if s:
            return s
        if depth < 3:
            self.imports(f)
            for exported, tgt, orig in self.reexp.get(f, []):
                if exported == "*" or exported == name:
                    got = self.lookup(tgt, orig or name, depth + 1)
                    if got:
                        return got
        return None

    def lookup_default(self, f, local):
        s = self.file_sym(f, local)
        if s:
            return s
        callable_here = [x for x in self.by_file.get(f, []) if x["kind"] in CALLABLE and x["full"] == x["short"]]
        return callable_here[0] if len(callable_here) == 1 else None

    # ---------- resolution ----------
    def resolve_bare(self, f, name):
        s = self.file_sym(f, name)
        if s:
            return s, "high"
        named, ns = self.imports(f)
        if name in named:
            tgt, imported = named[name]
            if not tgt:
                return None
            s = self.lookup_default(tgt, name) if imported == "default" else self.lookup(tgt, imported)
            return (s, "high") if s else None
        if name in ns:
            return None
        cands = [x for x in self.by_short.get(name, []) if x["full"] == x["short"]]
        if f.endswith(".go"):
            d = posixpath.dirname(f)
            same = [x for x in cands if posixpath.dirname(x["file"]) == d]
            if len(same) == 1:
                return same[0], "high"
        if len(cands) == 1 and len(name) >= 5:
            return cands[0], "medium"
        return None

    def resolve_member(self, f, caller, name, recv):
        named, ns = self.imports(f)
        if recv in ("this", "self", "cls"):
            if "." in caller["full"]:
                s = self.file_sym(f, caller["full"].rsplit(".", 1)[0] + "." + name)
                if s:
                    return s, "high"
            same = [x for x in self.by_short.get(name, []) if x["file"] == f and x["kind"] == "method"]
            return (same[0], "high") if len(same) == 1 else None
        if recv in ns:
            if not ns[recv]:
                return None
            s = self.lookup(ns[recv], name)
            return (s, "high") if s else None
        if recv in named:
            tgt, imported = named[recv]
            if not tgt:
                return None
            s = self.lookup(tgt, (recv if imported == "default" else imported) + "." + name)
            return (s, "high") if s else None
        if recv:
            s = self.file_sym(f, recv + "." + name)
            if s:
                return s, "high"
        cands = [x for x in self.by_short.get(name, []) if x["kind"] in ("function", "method")]
        if len(cands) == 1 and len(name) >= 6 and name not in COMMON:
            return cands[0], "medium"
        return None

    # ---------- main pass ----------
    def run(self):
        found = {}  # (from, to) -> dict
        for f, syms in self.by_file.items():
            raw, slines, lang = self.text(f)
            nlines = len(slines)
            owner = [None] * (nlines + 2)
            order = sorted(range(len(syms)), key=lambda i: (syms[i]["line"], -syms[i]["end"]))
            for i in order:
                for k in range(syms[i]["line"], min(syms[i]["end"], nlines) + 1):
                    owner[k] = i
            for ln in range(1, nlines + 1):
                oi = owner[ln]
                if oi is None:
                    continue
                caller, line = syms[oi], slines[ln - 1]
                if not line.strip():
                    continue
                hits = []
                for m in CALL.finditer(line):
                    name = m.group(1)
                    before = line[:m.start()].rstrip()
                    if before.endswith(DECL_WORDS) and re.search(r"\b(?:%s)$" % "|".join(DECL_WORDS), before):
                        continue
                    if ln == caller["line"] and name == caller["short"]:
                        continue
                    r = self.resolve_bare(f, name)
                    if r:
                        hits.append((r, "new" if re.search(r"\bnew\s*$", before) else "call", name))
                for m in DOTCALL.finditer(line):
                    recv = m.group(1)
                    if recv and m.start(1) > 0 and line[m.start(1) - 1] == ".":
                        recv = None
                    r = self.resolve_member(f, caller, m.group(2), recv)
                    if r:
                        hits.append((r, "call", m.group(2)))
                if lang == "js" and f.endswith((".tsx", ".jsx")):
                    for m in JSX.finditer(line):
                        r = self.resolve_bare(f, m.group(1))
                        if r:
                            hits.append((r, "jsx", m.group(1)))
                for (callee, conf), via, name in hits:
                    if callee["id"] == caller["id"]:
                        continue
                    k = (caller["id"], callee["id"])
                    cur = found.get(k)
                    if not cur:
                        found[k] = {"conf": conf, "via": via, "count": 1, "line": ln, "file": f, "name": name, "callee": callee}
                    else:
                        cur["count"] += 1
                        if conf == "high" and cur["conf"] != "high":
                            cur["conf"], cur["line"], cur["via"] = conf, ln, via
                        if via != "jsx" and cur["via"] == "jsx":
                            cur["via"] = via
        return found

    # ---------- unreferenced ----------
    def reference_tags(self):
        main, tests = Counter(), Counter()
        for f in self.files:
            with open(self.files[f], encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
            c = tests if sc.TEST_RE.search(f) else main
            c.update(re.findall(r"[A-Za-z_$][\w$]*", raw))
        decls = Counter(s["short"] for s in self.syms if s["kind"] in CALLABLE)
        out = {}
        for s in self.syms:
            if s["kind"] not in CALLABLE or s["short"].startswith("__") or s["short"] in ("main", "default"):
                continue
            n = s["short"]
            if main[n] - decls[n] <= 0:
                out[s["id"]] = "tests_only" if tests[n] > 0 else "unreferenced"
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--min-confidence", choices=["medium", "high"], default="medium")
    ap.add_argument("--top", type=int, default=15, help="how many most-called symbols to print")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()

    root = os.path.abspath(a.root)
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)

    old = [r for r in model["relationships"] if r.get("generated")]
    model["relationships"] = [r for r in model["relationships"] if not r.get("generated")]
    for e in model["elements"]:
        if e.get("tags"):
            e["tags"] = [t for t in e["tags"] if t not in ("unreferenced", "tests_only")]

    fd = Finder(model, root)
    fd.build_symbols()
    if not fd.syms:
        print("ERROR: no code elements could be matched to source symbols. Run generate_code_level.py first (and check --root).", file=sys.stderr)
        return 1
    found = fd.run()
    if a.min_confidence == "high":
        found = {k: v for k, v in found.items() if v["conf"] == "high"}

    hand = {(r["from"], r["to"]) for r in model["relationships"]}
    by_id = {s["id"]: s for s in fd.syms}
    added = 0
    for (frm, to), v in sorted(found.items()):
        if (frm, to) in hand:
            continue
        callee = v["callee"]
        shown = callee["full"] + ("()" if callee["kind"] in ("function", "method") else "")
        verb = "Renders" if v["via"] == "jsx" else "Instantiates" if callee["kind"] == "class" else "Invokes"
        model["relationships"].append({
            "from": frm, "to": to, "description": f"{verb} {shown}",
            "technology": "JSX render" if v["via"] == "jsx" else "function call",
            "status": "observed" if v["conf"] == "high" else "inferred",
            "evidence": [{"file": v["file"], "line": v["line"], "note": f"{v['count']} call site(s)" if v["count"] > 1 else "call site"}],
            "generated": True, "confidence": v["conf"], "count": v["count"],
        })
        added += 1

    tags = fd.reference_tags()
    for e in model["elements"]:
        t = tags.get(e["id"])
        if t:
            e.setdefault("tags", []).append(t)

    # summary
    conf = Counter(v["conf"] for v in found.values())
    cross = sum(1 for (frm, to) in found if by_id[frm]["comp"] != by_id[to]["comp"])
    print(f"{added} call relationships ({conf['high']} high, {conf['medium']} medium confidence); {cross} cross component")
    if old:
        print(f"replaced {len(old)} earlier generated relationships")
    if fd.unmatched:
        print(f"note: {fd.unmatched} code element(s) not matched to a scanned symbol were skipped as callers/callees")
    fan_in = Counter(to for (_, to) in found)
    print(f"\nmost called (fan-in):")
    for to, n in fan_in.most_common(a.top):
        s = by_id[to]
        print(f"  {n:4d}  {s['full']}  {s['file']}:{s['line']}")
    kinds = Counter(tags.values())
    print(f"\nunreferenced candidates: {kinds['unreferenced']} never referenced, {kinds['tests_only']} referenced only from tests")
    stamp(model, "find_calls", root)
    out = a.out or a.model
    with open(out, "w", encoding="utf-8") as f:
        json.dump(model, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
