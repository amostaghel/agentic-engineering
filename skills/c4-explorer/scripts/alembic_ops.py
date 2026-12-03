"""Read Alembic migrations (Python files) as SQL statements the schema reader already understands.

Used by find_db.py when a repo keeps its database history as Alembic migrations (common with Flask and FastAPI)
instead of .sql files. Only `upgrade()` is replayed; `downgrade()` is ignored. Files are replayed in
`down_revision` order, not file-name order. Handled: op.create_table / drop_table / rename_table, add_column /
drop_column, create_index / drop_index, create_foreign_key, and the same calls on `op.batch_alter_table(...)`
blocks, with sa.Column (type, nullable, primary_key, inline ForeignKey), PrimaryKeyConstraint,
ForeignKeyConstraint and UniqueConstraint. Python stdlib only.
"""
import ast
import os

import scan_symbols as sc


def q(name):
    return '"' + str(name).replace('"', '""') + '"'


def lit(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def name_of(node):
    """A name from 'x' or op.f('x') / batch_op.f('x')."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "f" and node.args:
        return lit(node.args[0])
    return lit(node)


def str_list(node):
    if isinstance(node, (ast.List, ast.Tuple)):
        out = [lit(e) for e in node.elts]
        return out if all(out) else None
    return None


def ref_of(text):
    """'user.id' or 'schema.user.id' -> ('user', 'id')."""
    parts = text.split(".")
    return (parts[-2], parts[-1]) if len(parts) >= 2 else (None, None)


def col_sql(call):
    if not (isinstance(call, ast.Call) and isinstance(call.func, (ast.Attribute, ast.Name))):
        return None
    fname = call.func.attr if isinstance(call.func, ast.Attribute) else call.func.id
    if fname != "Column" or not call.args or not lit(call.args[0]):
        return None
    typ = "text"
    if len(call.args) > 1:
        t = call.args[1]
        if isinstance(t, ast.Call):
            t = t.func
        typ = (t.attr if isinstance(t, ast.Attribute) else t.id if isinstance(t, ast.Name) else "text").lower()
    sql = f"{q(lit(call.args[0]))} {typ}"
    kw = {k.arg: k.value for k in call.keywords if k.arg}
    if isinstance(kw.get("nullable"), ast.Constant) and kw["nullable"].value is False:
        sql += " NOT NULL"
    if isinstance(kw.get("primary_key"), ast.Constant) and kw["primary_key"].value is True:
        sql += " PRIMARY KEY"
    for a in call.args[2:]:
        if isinstance(a, ast.Call) and getattr(a.func, "attr", getattr(a.func, "id", "")) == "ForeignKey" and a.args and lit(a.args[0]):
            t, c = ref_of(lit(a.args[0]))
            if t:
                sql += f" REFERENCES {q(t)}({q(c)})"
    return sql


def create_table_sql(call):
    table = lit(call.args[0]) if call.args else None
    if not table:
        return None
    parts = []
    for a in call.args[1:]:
        if not isinstance(a, ast.Call):
            continue
        fname = getattr(a.func, "attr", getattr(a.func, "id", ""))
        if fname == "Column":
            c = col_sql(a)
            if c:
                parts.append(c)
        elif fname == "PrimaryKeyConstraint":
            cols = [lit(x) for x in a.args if lit(x)]
            if cols:
                parts.append("PRIMARY KEY (" + ", ".join(q(c) for c in cols) + ")")
        elif fname == "UniqueConstraint":
            cols = [lit(x) for x in a.args if lit(x)]
            if cols:
                parts.append("UNIQUE (" + ", ".join(q(c) for c in cols) + ")")
        elif fname == "ForeignKeyConstraint" and len(a.args) >= 2:
            local, remote = str_list(a.args[0]), str_list(a.args[1])
            if local and remote:
                t, _ = ref_of(remote[0])
                if t:
                    parts.append("FOREIGN KEY (" + ", ".join(q(c) for c in local) + f") REFERENCES {q(t)}(" + ", ".join(q(ref_of(r)[1]) for r in remote) + ")")
    return f"CREATE TABLE {q(table)} (" + ", ".join(parts) + ")"


def op_sql(method, args, kws, batch_table):
    """One alembic operation -> a SQL statement, or None when it is not one we model."""
    a = list(args)
    t = batch_table
    if method == "create_table":
        return create_table_sql(ast.Call(func=None, args=a, keywords=[]))
    if method == "drop_table" and a and lit(a[0]):
        return f"DROP TABLE {q(lit(a[0]))}"
    if method == "rename_table" and len(a) >= 2 and lit(a[0]) and lit(a[1]):
        return f"ALTER TABLE {q(lit(a[0]))} RENAME TO {q(lit(a[1]))}"
    if method == "add_column":
        if t is None and a and lit(a[0]):
            t, a = lit(a[0]), a[1:]
        c = col_sql(a[0]) if a else None
        return f"ALTER TABLE {q(t)} ADD COLUMN {c}" if t and c else None
    if method == "drop_column":
        if t is None and a and lit(a[0]):
            t, a = lit(a[0]), a[1:]
        return f"ALTER TABLE {q(t)} DROP COLUMN {q(lit(a[0]))}" if t and a and lit(a[0]) else None
    if method == "create_index":
        name = name_of(a[0]) if a else None
        if t is None and len(a) > 1:
            t, a = lit(a[1]), [a[0]] + a[2:]
        cols = str_list(a[1]) if len(a) > 1 else None
        uniq = any(k.arg == "unique" and isinstance(k.value, ast.Constant) and k.value.value is True for k in kws)
        return f"CREATE {'UNIQUE ' if uniq else ''}INDEX {q(name)} ON {q(t)} (" + ", ".join(q(c) for c in cols) + ")" if name and t and cols else None
    if method == "drop_index":
        name = name_of(a[0]) if a else None
        return f"DROP INDEX {q(name)}" if name else None
    if method == "create_foreign_key":
        if t is None and len(a) >= 5:
            src, ref, local, remote = lit(a[1]), lit(a[2]), str_list(a[3]), str_list(a[4])
        elif t is not None and len(a) >= 4:
            src, ref, local, remote = t, lit(a[1]), str_list(a[2]), str_list(a[3])
        else:
            return None
        if src and ref and local and remote:
            return f"ALTER TABLE {q(src)} ADD FOREIGN KEY (" + ", ".join(q(c) for c in local) + f") REFERENCES {q(ref)}(" + ", ".join(q(c) for c in remote) + ")"
    return None


def upgrade_statements(tree):
    """[(sql, line)] from the body of upgrade(), in source order."""
    out = []

    def visit(stmts, var, table):
        for st in stmts:
            if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call) and isinstance(st.value.func, ast.Attribute):
                c = st.value
                obj = c.func.value.id if isinstance(c.func.value, ast.Name) else None
                if obj == "op" or (var and obj == var):
                    sql = op_sql(c.func.attr, c.args, c.keywords, table if obj == var and var else None)
                    if sql:
                        out.append((sql, c.lineno))
            elif isinstance(st, ast.With):
                v, tb = var, table
                for it in st.items:
                    cx = it.context_expr
                    if isinstance(cx, ast.Call) and isinstance(cx.func, ast.Attribute) and cx.func.attr == "batch_alter_table" and cx.args and lit(cx.args[0]) and isinstance(it.optional_vars, ast.Name):
                        v, tb = it.optional_vars.id, lit(cx.args[0])
                visit(st.body, v, tb)
            elif isinstance(st, (ast.If, ast.For, ast.Try)):
                for block in (getattr(st, "body", []), getattr(st, "orelse", [])):
                    visit(block, var, table)

    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "upgrade":
            visit(node.body, None, None)
    return out


def revisions(tree):
    rev, down = None, ()
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            n = node.targets[0].id
            if n == "revision":
                rev = lit(node.value)
            elif n == "down_revision":
                v = node.value
                down = tuple(x for x in ([lit(v)] if not isinstance(v, (ast.Tuple, ast.List)) else [lit(e) for e in v.elts]) if x)
    return rev, down


def statements(root, base):
    """[(relative file, sql, line)] for every Alembic migration under base, oldest first."""
    found = []
    for d, dirs, fs in os.walk(base):
        dirs[:] = sorted(x for x in dirs if x not in sc.SKIP_DIRS and not x.startswith("."))
        for fn in sorted(fs):
            if not fn.endswith(".py"):
                continue
            full = os.path.join(d, fn)
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            if "def upgrade" not in text or "revision" not in text:
                continue
            try:
                tree = ast.parse(text)
            except (SyntaxError, ValueError):
                continue
            rev, down = revisions(tree)
            if rev is None:
                continue
            found.append((os.path.relpath(full, root).replace(os.sep, "/"), rev, down, tree))
    found.sort(key=lambda x: x[0])
    have = {r for _, r, _, _ in found}
    ordered, done, pending = [], set(), list(found)
    while pending:
        ready = [f for f in pending if all(dn in done or dn not in have for dn in f[2])]
        if not ready:
            ready = [pending[0]]   # a broken chain: keep going in file order
        nxt = ready[0]
        pending.remove(nxt)
        ordered.append(nxt)
        done.add(nxt[1])
    out = []
    for rel, _rev, _down, tree in ordered:
        for sql, line in upgrade_statements(tree):
            out.append((rel, sql, line))
    return out
