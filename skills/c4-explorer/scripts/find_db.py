#!/usr/bin/env python3
"""Database layer: read SQL migrations and add the schema to a c4-model.json.

Adds, inside the database container:
  * one component per table and view (columns, policies and triggers are its code elements)
  * one "Database functions" component (one code element per function)
  * foreign-key relationships between tables
  * relationships from application code to the tables and functions it uses (Supabase `.from('t')`,
    `.table('t')`, `.rpc('fn')`), with the call-site line
and writes `db_*` findings: row-level security off, RLS on but no policies, open policies (`USING (true)`),
SECURITY DEFINER functions without a fixed search_path, tables or functions the code uses that no migration
creates, and tables no code references.

The schema is the end state of replaying every .sql file in path order (Supabase migration names sort by
time). It is a reading of the migrations, not of the live database: anything changed outside migrations is
invisible. Findings are leads to check, not verdicts.

Usage:
  find_db.py MODEL.json --root REPO [--container ID] [--sql-glob "supabase/migrations"] [-o OUT.json]
Run generate_code_level.py first so application code can be linked. Re-running replaces everything this
script added. Python stdlib only.
"""
import argparse
import json
import os
import re
import sys
from collections import OrderedDict, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from stamp import stamp  # noqa: E402
import scan_symbols as sc  # noqa: E402
import alembic_ops  # noqa: E402
from find_calls import Finder  # noqa: E402

IDENT = r'((?:"[^"]+"|[\w$]+)(?:\.(?:"[^"]+"|[\w$]+))?)'
SYSTEM_SCHEMAS = {"auth", "storage", "extensions", "pg_catalog", "information_schema", "graphql", "realtime", "vault", "net", "supabase_functions"}


def slug(text):
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "x"
    return s if s[0].isalpha() else "t_" + s


def norm(ident):
    parts = [p.strip('"') for p in re.findall(r'"[^"]+"|[\w$]+', ident)]
    return (parts[0], parts[1]) if len(parts) == 2 else ("public", parts[0])


def key(sn):
    return f"{sn[0]}.{sn[1]}"


def shown(sn):
    return sn[1] if sn[0] == "public" else key(sn)


def split_statements(text):
    """-> [(statement, first_line)] with comments removed; ';' inside quotes and $$ bodies does not split."""
    out, buf, i, n, line, start = [], [], 0, len(text), 1, None
    while i < n:
        c = text[i]
        two = text[i:i + 2]
        if two == "--":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if two == "/*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            line += text.count("\n", i, j)
            i = j
            continue
        if c == "$":
            m = re.match(r"\$(\w*)\$", text[i:])
            if m:
                tag = m.group(0)
                j = text.find(tag, i + len(tag))
                j = n if j < 0 else j + len(tag)
                if start is None:
                    start = line
                buf.append(text[i:j])
                line += text.count("\n", i, j)
                i = j
                continue
        if c in "'\"":
            j = i + 1
            while j < n:
                if text[j] == c:
                    if text[j + 1:j + 2] == c:
                        j += 2
                        continue
                    break
                j += 1
            j = min(j + 1, n)
            if start is None:
                start = line
            buf.append(text[i:j])
            line += text.count("\n", i, j)
            i = j
            continue
        if c == ";":
            stmt = "".join(buf).strip()
            if stmt:
                out.append((stmt, start or line))
            buf, start = [], None
            i += 1
            continue
        if c == "\n":
            line += 1
        elif not c.isspace() and start is None:
            start = line
        buf.append(c)
        i += 1
    stmt = "".join(buf).strip()
    if stmt:
        out.append((stmt, start or line))
    return out


def balanced(text, open_idx):
    depth = 0
    for k in range(open_idx, len(text)):
        if text[k] == "(":
            depth += 1
        elif text[k] == ")":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1:k], k
    return text[open_idx + 1:], len(text)


def split_top(text):
    parts, depth, cur = [], 0, []
    for c in text:
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        if c == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
    if "".join(cur).strip():
        parts.append("".join(cur).strip())
    return parts


COL_STOP = re.compile(r"\b(NOT\s+NULL|NULL|DEFAULT|PRIMARY|REFERENCES|UNIQUE|CHECK|GENERATED|COLLATE|CONSTRAINT)\b", re.I)


class Schema:
    def __init__(self):
        self.tables = OrderedDict()
        self.functions = OrderedDict()
        self.unknown = OrderedDict()  # tables that migrations alter or secure but never create

    def table(self, sn, kind, file, line):
        self.tables[key(sn)] = {"sn": sn, "kind": kind, "cols": OrderedDict(), "fks": [], "rls": False, "policies": OrderedDict(),
                                "triggers": OrderedDict(), "indexes": [], "file": file, "line": line}

    def add_column(self, t, item, file, line):
        m = re.match(r'^("[^"]+"|[\w$]+)\s+(.*)$', item.strip(), re.S)
        if not m:
            return
        name, rest = m.group(1).strip('"'), m.group(2)
        typ = COL_STOP.split(rest, 1)[0].strip() or "?"
        t["cols"][name] = {"type": typ, "file": file, "line": line}
        if re.search(r"\b(PRIMARY KEY|UNIQUE)\b", rest, re.I):
            t["indexes"].append((None, [name]))
        ref = re.search(r"REFERENCES\s+" + IDENT, rest, re.I)
        if ref:
            t["fks"].append(([name], norm(ref.group(1)), file, line))

    def apply(self, stmt, file, line):
        flat = re.sub(r"\s+", " ", stmt).strip()
        m = re.match(r"CREATE (?:UNLOGGED |TEMP |TEMPORARY )?TABLE (?:IF NOT EXISTS )?" + IDENT + r"\s*(.*)$", flat, re.I)
        if m:
            sn = norm(m.group(1))
            self.table(sn, "table", file, line)
            t = self.tables[key(sn)]
            body_start = stmt.find("(", stmt.upper().find("TABLE"))
            if body_start >= 0 and not re.match(r"\s*(AS|PARTITION|\(\s*LIKE)\b", m.group(2), re.I):
                body, _ = balanced(stmt, body_start)
                for item in split_top(body):
                    up = item.upper().lstrip()
                    cons = re.match(r"CONSTRAINT\s+(?:\"[^\"]+\"|\w+)\s+(.*)$", item.strip(), re.I | re.S)
                    if cons:
                        item, up = cons.group(1), cons.group(1).upper()
                    fk = re.match(r"FOREIGN KEY\s*\(([^)]*)\)\s*REFERENCES\s+" + IDENT, item.strip(), re.I)
                    if fk:
                        t["fks"].append(([c.strip().strip('"') for c in fk.group(1).split(",")], norm(fk.group(2)), file, line))
                    elif up.startswith(("PRIMARY KEY", "UNIQUE", "CHECK", "EXCLUDE", "LIKE")) or cons:
                        im = re.match(r"(?:PRIMARY KEY|UNIQUE)\s*\(([^)]*)\)", item.strip(), re.I)
                        if im:
                            t["indexes"].append((None, [c.strip().strip('"') for c in im.group(1).split(",")]))
                        continue
                    else:
                        self.add_column(t, item, file, line)
            return
        m = re.match(r"CREATE (?:OR REPLACE )?(MATERIALIZED )?VIEW " + IDENT, flat, re.I)
        if m:
            self.table(norm(m.group(2)), "view", file, line)
            return
        m = re.match(r"DROP (?:TABLE|VIEW|MATERIALIZED VIEW) (?:IF EXISTS )?(.*?)(?: CASCADE| RESTRICT)?$", flat, re.I)
        if m:
            for name in m.group(1).split(","):
                self.tables.pop(key(norm(name.strip())), None)
            return
        m = re.match(r"ALTER TABLE (?:IF EXISTS )?(?:ONLY )?" + IDENT + r"\s+(.*)$", flat, re.I)
        if m:
            t = self.tables.get(key(norm(m.group(1))))
            if not t:
                self.unknown.setdefault(key(norm(m.group(1))), (file, line))
                return
            for action in split_top(m.group(2)):
                a = action.strip()
                if re.match(r"ENABLE ROW LEVEL SECURITY", a, re.I):
                    t["rls"] = True
                elif re.match(r"DISABLE ROW LEVEL SECURITY", a, re.I):
                    t["rls"] = False
                elif re.match(r"(NO )?FORCE ROW LEVEL SECURITY", a, re.I):
                    pass
                elif re.match(r"ADD CONSTRAINT .*FOREIGN KEY|ADD FOREIGN KEY", a, re.I):
                    fk = re.search(r"FOREIGN KEY\s*\(([^)]*)\)\s*REFERENCES\s+" + IDENT, a, re.I)
                    if fk:
                        t["fks"].append(([c.strip().strip('"') for c in fk.group(1).split(",")], norm(fk.group(2)), file, line))
                elif re.match(r"ADD (CONSTRAINT \S+ )?(PRIMARY KEY|UNIQUE)\s*\(", a, re.I):
                    im = re.search(r"(?:PRIMARY KEY|UNIQUE)\s*\(([^)]*)\)", a, re.I)
                    t["indexes"].append((None, [c.strip().strip('"') for c in im.group(1).split(",")]))
                elif re.match(r"ADD (COLUMN )?(IF NOT EXISTS )?(?!CONSTRAINT|PRIMARY|UNIQUE|FOREIGN|CHECK|EXCLUDE)", a, re.I):
                    self.add_column(t, re.sub(r"^ADD (COLUMN )?(IF NOT EXISTS )?", "", a, flags=re.I), file, line)
                elif re.match(r"DROP COLUMN", a, re.I):
                    t["cols"].pop(re.sub(r"^DROP COLUMN (IF EXISTS )?", "", a, flags=re.I).split()[0].strip('"'), None)
                elif re.match(r"RENAME COLUMN", a, re.I):
                    mm = re.match(r'RENAME COLUMN ("[^"]+"|[\w$]+) TO ("[^"]+"|[\w$]+)', a, re.I)
                    if mm and mm.group(1).strip('"') in t["cols"]:
                        old, new = mm.group(1).strip('"'), mm.group(2).strip('"')
                        t["cols"] = OrderedDict((new if k == old else k, v) for k, v in t["cols"].items())
                elif re.match(r"RENAME TO", a, re.I):
                    new = a.split()[-1].strip('"')
                    self.tables.pop(key(t["sn"]), None)
                    t["sn"] = (t["sn"][0], new)
                    self.tables[key(t["sn"])] = t
            return
        m = re.match(r"CREATE (?:UNIQUE )?INDEX (?:CONCURRENTLY )?(?:IF NOT EXISTS )?(?:(\"[^\"]+\"|[\w$]+) )?ON (?:ONLY )?" + IDENT + r"\s*(?:USING \w+\s*)?\((.*)\)", flat, re.I)
        if m:
            t = self.tables.get(key(norm(m.group(2))))
            if t:
                cols = [re.sub(r"\s+(ASC|DESC|NULLS .*)$", "", c.strip(), flags=re.I).strip('"') for c in split_top(m.group(3))]
                t["indexes"].append((m.group(1).strip('"') if m.group(1) else None, cols))
            return
        m = re.match(r"DROP INDEX (?:CONCURRENTLY )?(?:IF EXISTS )?" + IDENT, flat, re.I)
        if m:
            nm = norm(m.group(1))[1]
            for t in self.tables.values():
                t["indexes"] = [(n, c) for n, c in t["indexes"] if n != nm]
            return
        m = re.match(r'CREATE POLICY ("[^"]+"|[\w$]+) ON ' + IDENT + r"\s*(.*)$", flat, re.I)
        if m:
            t = self.tables.get(key(norm(m.group(2))))
            if not t:
                self.unknown.setdefault(key(norm(m.group(2))), (file, line))
                return
            rest = m.group(3)
            cmd = (re.search(r"\bFOR (ALL|SELECT|INSERT|UPDATE|DELETE)\b", rest, re.I) or [None, "ALL"])[1].upper()
            rm = re.search(r"\bTO (.*?)(?= USING| WITH CHECK|$)", rest, re.I)
            roles = [r.strip().strip('"').lower() for r in rm.group(1).split(",")] if rm else []
            exprs = {}
            for kw in ("USING", "WITH CHECK"):
                km = re.search(r"\b" + kw + r"\s*\(", rest, re.I)
                if km:
                    exprs[kw], _ = balanced(rest, km.end() - 1)
            t["policies"][m.group(1).strip('"')] = {"cmd": cmd, "roles": roles, "using": exprs.get("USING"), "check": exprs.get("WITH CHECK"), "file": file, "line": line}
            return
        m = re.match(r'DROP POLICY (?:IF EXISTS )?("[^"]+"|[\w$]+) ON ' + IDENT, flat, re.I)
        if m:
            t = self.tables.get(key(norm(m.group(2))))
            if t:
                t["policies"].pop(m.group(1).strip('"'), None)
            return
        m = re.match(r"CREATE (?:OR REPLACE )?FUNCTION " + IDENT + r"\s*\(", flat, re.I)
        if m:
            sn = norm(m.group(1))
            head = re.split(r"\$\w*\$", flat, maxsplit=1)[0]
            self.functions[key(sn)] = {"sn": sn, "definer": bool(re.search(r"SECURITY DEFINER", head, re.I)),
                                       "search_path": bool(re.search(r"\bSET search_path\b", head, re.I)), "file": file, "line": line}
            return
        m = re.match(r"DROP FUNCTION (?:IF EXISTS )?" + IDENT, flat, re.I)
        if m:
            self.functions.pop(key(norm(m.group(1))), None)
            return
        m = re.match(r'CREATE (?:OR REPLACE )?(?:CONSTRAINT )?TRIGGER ("[^"]+"|[\w$]+) (?:BEFORE|AFTER|INSTEAD OF) (.*?) ON ' + IDENT, flat, re.I)
        if m:
            t = self.tables.get(key(norm(m.group(3))))
            if t:
                t["triggers"][m.group(1).strip('"')] = {"event": m.group(2), "file": file, "line": line}
            return
        m = re.match(r'DROP TRIGGER (?:IF EXISTS )?("[^"]+"|[\w$]+) ON ' + IDENT, flat, re.I)
        if m:
            t = self.tables.get(key(norm(m.group(2))))
            if t:
                t["triggers"].pop(m.group(1).strip('"'), None)


def read_schema(root, sql_dir):
    files = []
    base = os.path.join(root, sql_dir) if sql_dir else root
    for d, dirs, fs in os.walk(base):
        dirs[:] = sorted(x for x in dirs if x not in sc.SKIP_DIRS and not x.startswith("."))
        files += [os.path.join(d, f) for f in fs if f.lower().endswith(".sql")]
    schema = Schema()
    ordered = sorted(files, key=lambda p: os.path.relpath(p, root).replace(os.sep, "/"))
    for full in ordered:
        rel = os.path.relpath(full, root).replace(os.sep, "/")
        with open(full, encoding="utf-8", errors="replace") as f:
            text = f.read()
        for stmt, line in split_statements(text):
            try:
                schema.apply(stmt, rel, line)
            except Exception as err:  # one odd statement must not hide the rest of the schema
                print(f"WARN {rel}:{line}: could not read statement ({err.__class__.__name__})", file=sys.stderr)
    migrations = alembic_ops.statements(root, base)   # Python (Alembic) migrations: replayed after any .sql files
    for rel, stmt, line in migrations:
        try:
            schema.apply(stmt, rel, line)
        except Exception as err:
            print(f"WARN {rel}:{line}: could not read migration step ({err.__class__.__name__})", file=sys.stderr)
    schema.from_sql = bool(ordered)   # only SQL history can say anything about row-level security
    return schema, len(ordered) + len({rel for rel, _, _ in migrations})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--container", help="id of the database container (default: the first container with shape 'database' or PostgreSQL technology)")
    ap.add_argument("--sql-glob", default="", help="folder (relative to --root) to read .sql files from (default: whole repo)")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)

    containers = [e for e in model["elements"] if e.get("type") == "container"]
    if a.container:
        db = next((c for c in containers if c["id"] == a.container), None)
    else:
        db = None
        for test in (lambda c: c.get("shape") == "database",
                     lambda c: re.search(r"postgres|mysql|sqlite|mariadb", c.get("technology", "") + " " + c.get("name", ""), re.I),
                     lambda c: re.search(r"database|\bsql\b", c.get("technology", "") + " " + c.get("name", ""), re.I)):
            db = next((c for c in containers if test(c)), None)
            if db:
                break
    if not db:
        print("ERROR: no database container found in the model. Add one or pass --container ID.", file=sys.stderr)
        return 1

    schema, n_files = read_schema(root, a.sql_glob)
    if not schema.tables and not schema.functions:
        print(f"No tables or functions found in {n_files} .sql file(s); nothing to add.")
        return 0

    # drop what an earlier run added
    mine = {e["id"] for e in model["elements"] if "db-generated" in (e.get("tags") or [])}
    model["elements"] = [e for e in model["elements"] if e["id"] not in mine]
    model["relationships"] = [r for r in model["relationships"] if not r.get("db_generated") and r["from"] not in mine and r["to"] not in mine]
    model["findings"] = [f for f in model.get("findings", []) if not f["kind"].startswith("db_")]

    used = {e["id"] for e in model["elements"]}

    def uid(base):
        i, k = base, 2
        while i in used:
            i, k = f"{base}_{k}", k + 1
        used.add(i)
        return i

    def ev(file, line):
        return [{"file": file, "line": max(line, 2)}]  # SQL statements start on line 1 only in single-statement files; keep evidence honest but never "line 1"

    new, tid = [], {}
    for k, t in schema.tables.items():
        i = uid("db_" + slug(shown(t["sn"])))
        tid[k] = i
        pol = len(t["policies"])
        desc = f"{'View' if t['kind'] == 'view' else 'Table'} with {len(t['cols'])} column{'s' if len(t['cols']) != 1 else ''}" + \
               ("" if t["kind"] == "view" else f"; row-level security {'ON' if t['rls'] else 'OFF'}, {pol} polic{'y' if pol == 1 else 'ies'}")
        new.append({"id": i, "type": "component", "parent": db["id"], "name": shown(t["sn"]), "description": desc,
                    "technology": "PostgreSQL " + t["kind"], "status": "observed", "tags": ["db-generated", t["kind"]],
                    "evidence": [{"file": t["file"], "line": t["line"]}]})
        for cname, c in t["cols"].items():
            new.append({"id": uid(f"{i}__c_{slug(cname)}"), "type": "code", "parent": i, "name": f"{cname} {c['type']}", "description": f"Column {cname} ({c['type']})",
                        "status": "observed", "tags": ["db-generated", "column"], "group": c["file"], "evidence": [{"file": c["file"], "line": c["line"]}]})
        for pname, p in t["policies"].items():
            new.append({"id": uid(f"{i}__p_{slug(pname)}"), "type": "code", "parent": i, "name": f"policy: {pname} ({p['cmd']})",
                        "description": f"{p['cmd']} policy for {', '.join(p['roles']) or 'all roles'}" + (f"; USING ({p['using']})" if p["using"] else "") + (f"; WITH CHECK ({p['check']})" if p["check"] else ""),
                        "status": "observed", "tags": ["db-generated", "policy"], "group": p["file"], "evidence": [{"file": p["file"], "line": p["line"]}]})
            p["id"] = new[-1]["id"]
        for trg, tr in t["triggers"].items():
            new.append({"id": uid(f"{i}__t_{slug(trg)}"), "type": "code", "parent": i, "name": f"trigger: {trg}", "description": f"{tr['event']} trigger",
                        "status": "observed", "tags": ["db-generated", "trigger"], "group": tr["file"], "evidence": [{"file": tr["file"], "line": tr["line"]}]})
    fid = {}
    if schema.functions:
        fcomp = uid("db_functions")
        first = next(iter(schema.functions.values()))
        new.append({"id": fcomp, "type": "component", "parent": db["id"], "name": "Database functions", "description": f"{len(schema.functions)} SQL/PL functions defined by migrations",
                    "technology": "PostgreSQL functions", "status": "observed", "tags": ["db-generated", "functions"], "evidence": [{"file": first["file"], "line": first["line"]}]})
        for k, fn in schema.functions.items():
            fid[k] = uid(f"{fcomp}__{slug(fn['sn'][1])}")
            new.append({"id": fid[k], "type": "code", "parent": fcomp, "name": f"{fn['sn'][1]}()", "description": "SQL function" + (" (SECURITY DEFINER)" if fn["definer"] else ""),
                        "status": "observed", "tags": ["db-generated", "function"], "group": fn["file"], "evidence": [{"file": fn["file"], "line": fn["line"]}]})
            fn["id"] = fid[k]

    rels = []
    for k, t in schema.tables.items():
        seen = {}
        for cols, ref, file, line in t["fks"]:
            rk = key(ref)
            if rk in tid and rk != k:
                seen.setdefault(rk, (cols, file, line))
        for rk, (cols, file, line) in seen.items():
            rels.append({"from": tid[k], "to": tid[rk], "description": f"References {shown(schema.tables[rk]['sn'])} through {', '.join(cols)}",
                         "technology": "foreign key", "status": "observed", "evidence": [{"file": file, "line": line}], "db_generated": True})

    # application code -> tables and functions
    model["elements"] += new
    fd = Finder(model, root)
    fd.build_symbols()
    ref_rx = re.compile(r"\.(from|table|rpc)\(\s*(['\"`])([\w.]+)\2")
    usage, missing, referenced = {}, {}, set()
    for f, syms in fd.by_file.items():
        raw, slines, lang = fd.text(f)
        rawl = raw.split("\n")
        owner = [None] * (len(slines) + 2)
        for i in sorted(range(len(syms)), key=lambda i: (syms[i]["line"], -syms[i]["end"])):
            for ln in range(syms[i]["line"], min(syms[i]["end"], len(slines)) + 1):
                owner[ln] = i
        for ln, line in enumerate(rawl, 1):
            for m in ref_rx.finditer(line):
                if slines[ln - 1][m.start():m.start() + 1] != "." or line[:m.start()].rstrip().endswith("storage"):
                    continue  # inside a comment or string, or Supabase Storage's .from('bucket')
                kind, name = m.group(1), m.group(3)
                sn = norm(name)
                if kind == "rpc":
                    target = fid.get(key(sn))
                else:
                    target = tid.get(key(sn))
                    if target:
                        referenced.add(key(sn))
                if not target:
                    if sn[0] not in SYSTEM_SCHEMAS:
                        missing.setdefault(("rpc" if kind == "rpc" else "table", name), []).append({"file": f, "line": ln})
                    continue
                oi = owner[ln]
                if oi is None:
                    continue
                window = " ".join(rawl[ln - 1:min(ln + 6, syms[oi]["end"])])  # never read past the calling function
                tail = window[window.find(m.group(0)):].split(";")[0]          # nor past the end of the statement
                write = bool(re.search(r"\.(insert|upsert|update|delete)\(", tail))
                k2 = (syms[oi]["id"], target)
                cur = usage.setdefault(k2, {"write": False, "file": f, "line": ln, "rpc": kind == "rpc", "name": name})
                cur["write"] = cur["write"] or write
    by_id = {e["id"]: e for e in model["elements"]}
    for (frm, to), u in sorted(usage.items()):
        tname = by_id[to]["name"]
        rels.append({"from": frm, "to": to, "technology": "Supabase client " + (".rpc()" if u["rpc"] else ".from()"), "status": "observed",
                     "description": f"Calls database function {tname}" if u["rpc"] else f"{'Writes to' if u['write'] else 'Reads from'} {tname}",
                     "evidence": [{"file": u["file"], "line": u["line"]}], "db_generated": True})
    model["relationships"] += rels

    # findings
    F = []

    def add(kind, summary, elements, evidence, **extra):
        F.append({"kind": kind, "score": 1.0, "summary": summary, "elements": elements, "evidence": evidence, **extra})

    real = [(k, t) for k, t in schema.tables.items() if t["kind"] == "table" and t["sn"][0] not in SYSTEM_SCHEMAS]
    pg_security = getattr(schema, "from_sql", True) or any(t["rls"] or t["policies"] for _, t in real)   # Alembic alone says nothing about RLS
    off = [(k, t) for k, t in real if not t["rls"]] if pg_security else []
    if off:
        add("db_rls_missing", f"{len(off)} table{'s have' if len(off) != 1 else ' has'} row-level security off: " + ", ".join(shown(t["sn"]) for _, t in off[:12]) + (" ..." if len(off) > 12 else ""),
            [tid[k] for k, _ in off], [{"file": t["file"], "line": t["line"]} for _, t in off[:10]],
            note="With RLS off, Supabase's public API exposes a table in an exposed schema to anyone holding the anon key, unless access is restricted with grants.")
    nop = [(k, t) for k, t in real if t["rls"] and not t["policies"]]
    if nop:
        add("db_rls_no_policies", f"{len(nop)} table{'s have' if len(nop) != 1 else ' has'} RLS on but no policies: " + ", ".join(shown(t["sn"]) for _, t in nop[:12]),
            [tid[k] for k, _ in nop], [{"file": t["file"], "line": t["line"]} for _, t in nop[:10]],
            note="Only the service role can reach these tables. Fine if intended; broken if the app uses the signed-in user's key.")
    for k, t in real:
        for pname, p in t["policies"].items():
            is_true = lambda e: e is not None and re.sub(r"[\s()]", "", e).lower() == "true"
            cmd = p["cmd"]
            if cmd in ("SELECT", "DELETE"):
                open_ = is_true(p["using"])
            elif cmd == "INSERT":
                open_ = is_true(p["check"])
            else:  # UPDATE / ALL: USING picks the rows; WITH CHECK (true) alone does not open them
                open_ = is_true(p["using"]) or (p["using"] is None and is_true(p["check"]))
            anyone = not p["roles"] or any(r in ("anon", "public") for r in p["roles"])
            signed_in = "authenticated" in p["roles"]
            if open_ and (anyone or signed_in):
                who = "anyone with the public key" if anyone else "any signed-in user"
                act = {"SELECT": "read", "INSERT": "insert into", "UPDATE": "update", "DELETE": "delete from", "ALL": "read and change"}[cmd]
                add("db_policy_open", f'Policy "{pname}" on {shown(t["sn"])} lets {who} {act} every row ({cmd}, expression is true)', [tid[k], p["id"]],
                    [{"file": p["file"], "line": p["line"]}], scope="anyone" if anyone else "authenticated")
    risky = [fn for fn in schema.functions.values() if fn["definer"] and not fn["search_path"]]
    if risky:
        add("db_definer_no_search_path", f"{len(risky)} SECURITY DEFINER function{'s run' if len(risky) != 1 else ' runs'} without a fixed search_path: " + ", ".join(fn["sn"][1] + "()" for fn in risky[:12]),
            [fn["id"] for fn in risky], [{"file": fn["file"], "line": fn["line"]} for fn in risky[:10]],
            note="Add SET search_path = '' (or public) so a caller cannot redirect what the function resolves.")
    ghosts = [(k, v) for k, v in schema.unknown.items() if v and k.split(".")[0] not in SYSTEM_SCHEMAS and k not in schema.tables]
    if ghosts:
        add("db_table_not_in_migrations", f"{len(ghosts)} table{'s are' if len(ghosts) != 1 else ' is'} altered or secured by migrations but created by none: " + ", ".join(k.replace("public.", "") for k, _ in ghosts[:12]),
            [], [{"file": v[0], "line": v[1]} for _, v in ghosts[:10]],
            note="These tables were probably made outside migrations (for example in a dashboard), so the schema cannot be rebuilt from the repo alone.")
    if missing:
        names = [f"{n} ({'function' if k == 'rpc' else 'table'})" for (k, n) in sorted(missing)]
        add("db_missing_object", f"{len(missing)} object{'s are' if len(missing) != 1 else ' is'} used in code but not created by any migration: " + ", ".join(names[:12]), [],
            [v[0] for _, v in sorted(missing.items())][:10], note="May live in another schema, a view, or be created outside migrations (or be a typo).")
    if referenced:
        unused = [(k, t) for k, t in real if k not in referenced]
        if unused:
            add("db_unused_table", f"{len(unused)} table{'s are' if len(unused) != 1 else ' is'} never referenced by application code: " + ", ".join(shown(t["sn"]) for _, t in unused[:12]),
                [tid[k] for k, _ in unused], [{"file": t["file"], "line": t["line"]} for _, t in unused[:10]],
                note="Candidates only: tables used by SQL functions, triggers, jobs or other services look unused here.")
    for i, f in enumerate(F, 1):
        f["id"] = f"d{i}"
    model["findings"] = model.get("findings", []) + F

    stamp(model, "find_db", root)
    out = a.out or a.model
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    ncols = sum(len(t["cols"]) for t in schema.tables.values())
    print(f"{len(schema.tables)} tables/views ({ncols} columns), {len(schema.functions)} functions from {n_files} migration file{'s' if n_files != 1 else ''}")
    print(f"{sum(1 for r in rels if 'foreign' in r['technology'])} foreign keys, {len(usage)} code-to-database relationships, {len(F)} findings")
    for f in F:
        print(f"  [{f['kind']}] {f['summary']}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
