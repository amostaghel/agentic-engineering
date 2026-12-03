#!/usr/bin/env python3
"""Overlap analysis: find duplicated and competing code in a c4-model.json and write `findings` into it.

Run generate_code_level.py first (it creates the code elements), ideally find_calls.py too.

Finding kinds:
  duplicate_file      a file (or, for 3+ matching files, a whole folder) that is a near-copy of another path
                      with the same file name, such as backend/x/ mirroring x/
  duplicate           two functions/methods whose bodies have (almost) the same structure, even with renamed
                      variables. `score` is the Jaccard similarity of 4-token shingles (default threshold 0.85).
  similar_name        functions whose names use the same words in a different order or spelling
                      (todayUtc / utcToday): often two helpers for one job.
  multiple_mechanisms one concern (authentication, HTTP client, state, data access, validation, dates,
                      logging) implemented through two or more libraries or approaches, with file:line evidence.

These are leads for a human to judge, not verdicts: a duplicate may be deliberate, two auth mechanisms may be
a migration in progress. Each finding says what was matched so it can be checked in a minute.

Usage:
  find_overlaps.py MODEL.json --root REPO [--min-score 0.85] [--min-tokens 40] [-o OUT.json]
Re-running replaces earlier findings. Python stdlib only.
"""
import argparse
import json
import os
import posixpath
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from stamp import stamp  # noqa: E402
import scan_symbols as sc  # noqa: E402
from find_calls import Finder  # noqa: E402

TOKEN = re.compile(r"[A-Za-z_$][\w$]*|\d+(?:\.\d+)?|==|!=|<=|>=|=>|&&|\|\||\?\?|[^\s\w]")
KEYWORDS = set("""if else elif for while do switch case break continue return yield await async function def class const let var new
try catch finally except raise throw import from export default in of is not and or true false null undefined None True False
self this typeof instanceof void with as lambda pass fn func go defer range map struct interface type package public private
static final int string bool float""".split())

CONCERNS = {
    "authentication": {
        "JWT (jsonwebtoken)": r"jsonwebtoken|\bjwt\.(?:sign|verify|decode)|\bjwtVerify\b|from ['\"]jose['\"]",
        "Supabase Auth": r"\.auth\.(?:signIn\w*|signUp|getUser|getSession|signOut|admin\.)",
        "Passport": r"\bpassport\b",
        "NextAuth": r"next-auth",
        "Firebase Auth": r"firebase/auth",
        "Clerk": r"@clerk/",
        "Auth0": r"auth0",
        "Server sessions": r"express-session|cookie-session|flask_login|django\.contrib\.auth",
        "Custom HMAC tokens": r"\bcreateHmac\(|\bhmac\.new\(|crypto\.subtle\.sign\(\s*['\"]HMAC|\bHmacSHA\d*\(",
        "Manual Bearer-token parsing": r"['\"`]Bearer\s|\.split\(['\"] ['\"]\)\[1\].*(?:auth|token)",
    },
    "HTTP client": {
        "axios": r"from ['\"]axios['\"]|require\(['\"]axios['\"]\)",
        "fetch": r"(?<![\w.])fetch\(",
        "got / ky / superagent": r"from ['\"](?:got|ky|superagent|node-fetch)['\"]",
        "requests (Python)": r"^\s*import requests|^\s*from requests import",
        "httpx / aiohttp (Python)": r"^\s*import (?:httpx|aiohttp)|^\s*from (?:httpx|aiohttp) import",
    },
    "state management": {
        "Redux": r"from ['\"](?:redux|@reduxjs/toolkit|react-redux)['\"]",
        "Zustand": r"from ['\"]zustand",
        "MobX": r"from ['\"]mobx",
        "Recoil / Jotai": r"from ['\"](?:recoil|jotai)['\"]",
        "React Query": r"from ['\"](?:@tanstack/react-query|react-query)['\"]",
        "React Context": r"\bcreateContext\(",
    },
    "data access": {
        "Prisma": r"@prisma/client",
        "TypeORM / Sequelize": r"from ['\"](?:typeorm|sequelize)['\"]",
        "Drizzle / Knex": r"from ['\"](?:drizzle-orm|knex)['\"]",
        "Supabase client": r"@supabase/supabase-js",
        "Mongoose": r"from ['\"]mongoose['\"]",
        "Raw SQL (pg)": r"from ['\"]pg['\"]|require\(['\"]pg['\"]\)",
        "SQLAlchemy": r"\bsqlalchemy\b",
    },
    "validation": {
        "zod": r"from ['\"]zod['\"]",
        "yup": r"from ['\"]yup['\"]",
        "joi": r"from ['\"]joi['\"]",
        "ajv": r"from ['\"]ajv['\"]",
        "class-validator": r"class-validator",
        "pydantic": r"\bpydantic\b",
    },
    "dates": {
        "moment": r"from ['\"]moment['\"]",
        "dayjs": r"from ['\"]dayjs['\"]",
        "date-fns": r"from ['\"]date-fns",
        "luxon": r"from ['\"]luxon['\"]",
    },
    "logging": {
        "winston": r"from ['\"]winston['\"]",
        "pino": r"from ['\"]pino['\"]",
        "bunyan": r"from ['\"]bunyan['\"]",
        "Python logging": r"^\s*import logging",
        "loguru": r"\bloguru\b",
    },
}


def words(name):
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name.replace("_", " "))
    return [w.lower() for w in re.split(r"[^A-Za-z0-9]+", spaced) if w]


def stem(w):
    return w[:-1] if len(w) > 3 and w.endswith("s") else w


def abstract(tokens):
    return ["N" if t[0].isdigit() else t if (t in KEYWORDS or not (t[0].isalpha() or t[0] in "_$")) else "ID" for t in tokens]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--min-score", type=float, default=0.85)
    ap.add_argument("--min-tokens", type=int, default=40)
    ap.add_argument("--min-file-score", type=float, default=0.75, help="similarity for copied files (default 0.75)")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)

    fd = Finder(model, root)
    fd.build_symbols()
    if not fd.syms:
        print("ERROR: no code elements matched to source symbols. Run generate_code_level.py first.", file=sys.stderr)
        return 1
    findings = []
    name_of = {e["id"]: e["name"] for e in model["elements"]}

    def ev(s):
        return {"file": s["file"], "line": s["line"]}

    # ---- duplicates ----
    fns = [s for s in fd.syms if s["kind"] in ("function", "method")]
    shingles, toks = {}, {}
    for s in fns:
        _, slines, _ = fd.text(s["file"])
        body = "\n".join(slines[s["line"]:s["end"]])  # body without the signature line
        t = abstract(TOKEN.findall(body))
        if len(t) < a.min_tokens:
            continue
        toks[s["id"]] = len(t)
        shingles[s["id"]] = {hash(tuple(t[i:i + 4])) for i in range(len(t) - 3)}
    index = defaultdict(list)
    for sid, sh in shingles.items():
        for h in sh:
            index[h].append(sid)
    by_id = {s["id"]: s for s in fd.syms}
    shared = Counter()
    for h, ids in index.items():
        if 1 < len(ids) <= 30:
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    shared[(ids[i], ids[j])] += 1
    for (x, y), n in shared.items():
        sx, sy = by_id[x], by_id[y]
        if sx["file"] == sy["file"] and (sx["line"] <= sy["line"] <= sx["end"] or sy["line"] <= sx["line"] <= sy["end"]):
            continue
        score = n / (len(shingles[x]) + len(shingles[y]) - n)
        if score >= a.min_score:
            findings.append({"kind": "duplicate", "score": round(score, 2), "elements": sorted([x, y]),
                             "summary": f"{name_of[x]} and {name_of[y]} have almost the same body ({round(score * 100)}% similar structure, ~{max(toks[x], toks[y])} tokens)"
                                        + (" in different components" if sx["comp"] != sy["comp"] else ""),
                             "evidence": [ev(sx), ev(sy)]})

    # ---- copied files and folders ----
    def file_shingles(f):
        raw, _, lang = fd.text(f)
        t = [x for x in TOKEN.findall(sc.strip_noise(raw, lang)) if x != ";"]
        return len(t), {hash(tuple(t[i:i + 5])) for i in range(max(len(t) - 4, 0))}

    by_base = defaultdict(list)
    for f in fd.files:
        if not sc.TEST_RE.search(f):
            by_base[posixpath.basename(f)].append(f)
    groups_to_compare = []
    for base, fl in by_base.items():
        if len(fl) <= 8:
            groups_to_compare.append(fl)
        else:  # index.ts, page.tsx...: only compare files that also share their folder name
            sub = defaultdict(list)
            for f in fl:
                sub[posixpath.basename(posixpath.dirname(f))].append(f)
            groups_to_compare += [g for g in sub.values() if len(g) <= 8]
    pairs = []
    for fl in groups_to_compare:
        if len(fl) < 2:
            continue
        info = {f: file_shingles(f) for f in fl}
        for i in range(len(fl)):
            for j in range(i + 1, len(fl)):
                (na, sa), (nb, sb) = info[fl[i]], info[fl[j]]
                if min(na, nb) < 30:
                    continue
                score = len(sa & sb) / max(len(sa | sb), 1)
                if score >= a.min_file_score:
                    pairs.append((fl[i], fl[j], score))
    folders = defaultdict(list)
    for fa, fb, score in pairs:
        da, db = posixpath.dirname(fa).split("/"), posixpath.dirname(fb).split("/")
        k = 0
        while k < min(len(da), len(db)) and da[-1 - k] == db[-1 - k]:
            k += 1
        shared = da[len(da) - k:] if k else []
        folders[("/".join(da[:len(da) - k]), "/".join(db[:len(db) - k]))].append((fa, fb, score, shared))
    for (pa, pb), items in folders.items():
        if len(items) >= 3:
            root_parts = []
            for parts in zip(*[x[3] for x in items]):
                if len(set(parts)) != 1:
                    break
                root_parts.append(parts[0])
            dir_a, dir_b = "/".join(p for p in [pa] + root_parts if p), "/".join(p for p in [pb] + root_parts if p)
            total_a = sum(1 for f in fd.files if f.startswith(dir_a + "/") and not sc.TEST_RE.search(f))
            total_b = sum(1 for f in fd.files if f.startswith(dir_b + "/") and not sc.TEST_RE.search(f))
            small, big = sorted([(dir_a, total_a), (dir_b, total_b)], key=lambda t: (t[1], t[0]))
            avg = sum(x[2] for x in items) / len(items)
            first = sorted(items)[0]
            findings.append({"kind": "duplicate_file", "scope": "folder", "score": round(avg, 2), "elements": [], "matched": len(items),
                             "summary": f"{small[0]} is a near-copy of {big[0]}: {len(items)} of its {small[1]} files match ({big[1]} files there), {round(avg * 100)}% similar on average",
                             "files": [[x[0], x[1], round(x[2], 2)] for x in sorted(items)][:40],
                             "evidence": [{"file": first[0], "line": 1}, {"file": first[1], "line": 1}]})
        else:
            for fa, fb, score, _ in items:
                findings.append({"kind": "duplicate_file", "scope": "file", "score": round(score, 2), "elements": [],
                                 "summary": f"{fa} and {fb} are {round(score * 100)}% the same file",
                                 "evidence": [{"file": fa, "line": 1}, {"file": fb, "line": 1}]})

    # ---- similar names ----
    def body_tokens(sym):
        _, slines, _ = fd.text(sym["file"])
        return TOKEN.findall("\n".join(slines[sym["line"]:sym["end"]]))

    def shingle_set(t, k):
        return {hash(tuple(t[i:i + k])) for i in range(max(len(t) - k + 1, 0))}

    def compare_bodies(x, y):
        tx, ty = body_tokens(x), body_tokens(y)
        if min(len(tx), len(ty)) < 12:
            return {"verdict": "too small to compare", "structure": None, "identifiers": None}
        k = 4 if min(len(tx), len(ty)) >= a.min_tokens else 3
        def jac(p, q):
            sp, sq = shingle_set(p, k), shingle_set(q, k)
            return len(sp & sq) / max(len(sp | sq), 1)
        st = jac(abstract(tx), abstract(ty))
        idn = jac(tx, ty)
        verdict = "bodies match" if st >= a.min_score else "bodies partly similar" if st >= 0.5 else "different bodies"
        return {"verdict": verdict, "structure": round(st, 2), "identifiers": round(idn, 2)}

    mirrors = []
    groups = defaultdict(list)
    for s in fns:
        w = [stem(x) for x in words(s["short"])]
        if len(w) >= 2:
            groups[tuple(sorted(w))].append(s)
    for key, ss in groups.items():
        if len({x["short"].lower() for x in ss}) < 2 or len(ss) > 6:
            continue
        seqs = {tuple(words(x["short"])) for x in ss}
        if len(seqs) > 1 and len({tuple(stem(w) for w in q) for q in seqs}) == 1:
            variant = "plural"       # differ only by a plural (processLine / processLines): easy to confuse
        elif {"from", "to"} & set(key):
            variant = "inverse"      # conversions in both directions (colorFromX / xFromColor): may share logic
        elif len(seqs) == 1:
            variant = "spelling"     # identical words, different spelling (trackEvent / track_event)
        else:
            variant = "reordered"    # same words, different order (todayUtc / utcToday)
        ids = sorted(x["id"] for x in ss)
        cmp_ = [compare_bodies(ss[i], ss[j]) for i in range(len(ss)) for j in range(i + 1, len(ss))]
        rank = {"bodies match": 0, "bodies partly similar": 1, "different bodies": 2, "too small to compare": 3}
        bodies = min(cmp_, key=lambda c: rank[c["verdict"]])
        langs = {sc.EXTS.get(os.path.splitext(x["file"])[1].lower()) for x in ss}
        if variant == "spelling" and {"py", "js"} <= langs:   # token comparison cannot match across languages, so these are never "copies"
            mirrors.append((ss, ids))   # a client function mirroring an API function (getUser / get_user): expected, shown as one finding
            continue
        findings.append({"kind": "similar_name", "variant": variant, "score": bodies["structure"] or 0.0, "elements": ids, "bodies": bodies,
                         "summary": {"reordered": "Same words in a different order: ", "spelling": "Same name spelled two ways: ", "plural": "Singular and plural versions: ", "inverse": "Look like inverse conversions: "}[variant] + ", ".join(sorted({name_of[i] for i in ids})) + f" ({bodies['verdict']}" + (f", {round(bodies['structure'] * 100)}% same structure" if bodies["structure"] is not None else "") + ").",
                         "evidence": [ev(x) for x in ss]})

    if mirrors:
        ids = sorted({i for _, i_ in mirrors for i in i_})
        names = sorted({min(x["short"] for x in ss if x["short"][:1].islower() and "_" not in x["short"]) if any("_" not in x["short"] for x in ss) else ss[0]["short"] for ss, _ in mirrors})
        findings.append({"kind": "similar_name", "variant": "mirror", "score": 0.0, "elements": ids,
                         "bodies": {"verdict": "different bodies", "structure": None, "identifiers": None},
                         "summary": f"{len(mirrors)} functions exist twice under the same name, camelCase in JS/TS and snake_case in Python, with different bodies "
                                    f"(usually a client mirroring an API, so expected): " + ", ".join(names[:8]) + (f", and {len(names) - 8} more" if len(names) > 8 else "") + ".",
                         "examples": [{"file": ss[0]["file"], "line": ss[0]["line"], "detail": " / ".join(sorted({x["short"] for x in ss}))} for ss, _ in mirrors[:60]],
                         "evidence": [ev(x) for ss, _ in mirrors[:5] for x in ss[:2]][:10],
                         "note": "Check that the two sides still agree on names and parameters. Not copied code: the bodies differ."})

    # ---- multiple mechanisms per concern ----
    comp_of_file = {}
    for s in fd.syms:
        comp_of_file.setdefault(s["file"], s["comp"])
    for concern, mechs in CONCERNS.items():
        found = {}
        for f in sorted(fd.files):
            if sc.TEST_RE.search(f):
                continue
            with open(fd.files[f], encoding="utf-8", errors="replace") as fh:
                lines = fh.read().split("\n")
            for name, rx in mechs.items():
                c = re.compile(rx)
                for i, ln in enumerate(lines, 1):
                    if len(ln) < 400 and c.search(ln) and not ln.lstrip().startswith(("//", "#", "*")):
                        d = found.setdefault(name, {"mechanism": name, "files": 0, "evidence": [], "components": set()})
                        d["files"] += 1
                        if len(d["evidence"]) < 3:
                            d["evidence"].append({"file": f, "line": i})
                        if comp_of_file.get(f):
                            d["components"].add(comp_of_file[f])
                        break
        if len(found) >= 2:
            ms = sorted(found.values(), key=lambda d: -d["files"])
            for d in ms:
                d["components"] = sorted(d["components"])
            findings.append({"kind": "multiple_mechanisms", "concern": concern, "score": 1.0, "elements": [],
                             "summary": f"{len(ms)} ways of doing {concern}: " + ", ".join(f"{d['mechanism']} ({d['files']} file(s))" for d in ms),
                             "mechanisms": ms, "evidence": [d["evidence"][0] for d in ms]})

    order = {"multiple_mechanisms": 0, "duplicate_file": 1, "duplicate": 2, "similar_name": 3}
    vrank = {"bodies match": 0, "bodies partly similar": 1, "different bodies": 2, "too small to compare": 3}
    findings.sort(key=lambda f: (order[f["kind"]], vrank[f["bodies"]["verdict"]] if f["kind"] == "similar_name" else 0, -f["score"], f["summary"]))
    for i, f in enumerate(findings, 1):
        f["id"] = f"f{i}"
    mine = {"multiple_mechanisms", "duplicate_file", "duplicate", "similar_name"}
    model["findings"] = [f for f in model.get("findings", []) if f["kind"] not in mine] + findings  # other layers (db_*, dep_*) keep theirs
    stamp(model, "find_overlaps", root)
    out = a.out or a.model
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    c = Counter(f["kind"] for f in findings)
    print(f"{len(findings)} findings: {c['multiple_mechanisms']} concerns with several mechanisms, {c['duplicate_file']} copied files/folders, {c['duplicate']} near-duplicate pairs, {c['similar_name']} similar-name groups")
    for f in findings:
        if f["kind"] in ("multiple_mechanisms", "duplicate_file") or f["score"] >= 0.95:
            print(f"  [{f['kind']}] {f['summary']}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
