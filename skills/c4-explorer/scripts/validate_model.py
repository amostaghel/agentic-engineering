#!/usr/bin/env python3
"""Validate a c4-model.json against C4 Explorer's notation and evidence rules.

Usage: validate_model.py path/to/c4-model.json
Exit 0 = no errors (warnings allowed). Exit 1 = errors. Python stdlib only.
"""
import json
import re
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401

TYPES = ("person", "system", "container", "component", "code")
PARENT_OF = {"container": "system", "component": "container", "code": "component"}
BARE_VERBS = {"uses", "use", "calls", "call", "reads", "read", "writes", "write", "talks to", "connects to"}
ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
# files where the proof really is at the top, so line 1 is fine
HEADER_OK = {"readme.md", "package.json", "pyproject.toml", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml",
             "dockerfile", "go.mod", "cargo.toml", "pom.xml", "fly.toml", "procfile", "requirements.txt", "gemfile"}


def shallow(evidence):
    """Evidence entries that point at a file header instead of the proving line."""
    out = []
    for ev in evidence or []:
        base = str(ev.get("file", "")).replace("\\", "/").rsplit("/", 1)[-1].lower()
        if ev.get("line") in (None, 1) and base not in HEADER_OK:
            out.append(ev.get("file"))
    return out


def validate(model):
    errors, warnings = [], []
    if not isinstance(model, dict):
        return ["model must be a JSON object"], []
    for key in ("version", "name", "elements", "relationships"):
        if key not in model:
            errors.append(f"missing top-level key '{key}'")
    if errors:
        return errors, warnings
    if model["version"] != "1":
        errors.append(f"unsupported version {model['version']!r} (expected '1')")

    elements = {}
    for i, el in enumerate(model["elements"]):
        where = f"element[{i}]"
        eid = el.get("id")
        if not isinstance(eid, str) or not ID_RE.match(eid):
            errors.append(f"{where}: id {eid!r} must match {ID_RE.pattern}")
            continue
        where = f"element '{eid}'"
        if eid in elements:
            errors.append(f"{where}: duplicate id")
            continue
        elements[eid] = el
        if el.get("type") not in TYPES:
            errors.append(f"{where}: type must be one of {TYPES}")
        if not el.get("name"):
            errors.append(f"{where}: missing name")

    for eid, el in elements.items():
        where = f"element '{eid}'"
        t = el.get("type")
        parent = el.get("parent")
        if t in PARENT_OF:
            if not parent:
                errors.append(f"{where}: a {t} needs a parent {PARENT_OF[t]}")
            elif parent not in elements:
                errors.append(f"{where}: unknown parent '{parent}'")
            elif elements[parent].get("type") != PARENT_OF[t]:
                errors.append(f"{where}: parent '{parent}' must be a {PARENT_OF[t]}, not a {elements[parent].get('type')}")
        elif parent:
            errors.append(f"{where}: a {t} must not have a parent")
        if t in ("container", "component") and not el.get("technology"):
            errors.append(f"{where}: {t} needs a technology")
        if t != "person" and not el.get("description"):
            warnings.append(f"{where}: no description")
        if not el.get("evidence") and not el.get("assumption"):
            errors.append(f"{where}: needs evidence[] or assumption:true")
        if not ({"generated", "db-generated"} & set(el.get("tags") or [])):  # generated elements come straight from the scanner
            for f in shallow(el.get("evidence")):
                warnings.append(f"{where}: evidence '{f}' points at line 1; cite the line that proves it")
        if t == "person" and el.get("external"):
            warnings.append(f"{where}: people are not 'external'; leave external off (it is for systems you do not own)")
        if el.get("assumption") and el.get("status") == "observed":
            errors.append(f"{where}: assumption:true contradicts status 'observed'")
        if el.get("evidence") and el.get("status") == "inferred" and not el.get("assumption"):
            warnings.append(f"{where}: inferred from evidence; double-check it is not observed")

    seen = set()
    touched = set()
    for i, rel in enumerate(model["relationships"]):
        where = f"relationship[{i}] {rel.get('from')}->{rel.get('to')}"
        a, b = rel.get("from"), rel.get("to")
        for end, name in ((a, "from"), (b, "to")):
            if end not in elements:
                errors.append(f"{where}: unknown '{name}' id '{end}'")
        if a in elements and b in elements:
            touched.update((a, b))
            if a == b:
                errors.append(f"{where}: self-relationship")
            if elements[a].get("parent") == b or elements[b].get("parent") == a:
                errors.append(f"{where}: do not relate an element to its own parent/child; nesting already shows containment")
            ta, tb = elements[a].get("type"), elements[b].get("type")
            if ta != tb and "code" in (ta, tb) and ta != "component" and tb != "component":
                warnings.append(f"{where}: code-level relationships normally stay inside one component")
        desc = (rel.get("description") or "").strip()
        if not desc:
            errors.append(f"{where}: missing description")
        elif desc.lower().rstrip(".") in BARE_VERBS:
            errors.append(f"{where}: bare '{desc}' is not allowed; say what for (e.g. 'Reads loan rows from')")
        if not rel.get("technology"):
            warnings.append(f"{where}: no technology/protocol")
        if not rel.get("evidence") and not rel.get("assumption"):
            errors.append(f"{where}: needs evidence[] or assumption:true")
        for f in shallow(rel.get("evidence")):
            warnings.append(f"{where}: evidence '{f}' points at line 1; cite the call site")
        key = (a, b, desc)
        if key in seen:
            errors.append(f"{where}: duplicate relationship")
        seen.add(key)

    for eid, el in elements.items():
        if el.get("type") in ("person", "system", "container", "component") and eid not in touched and "db-generated" not in (el.get("tags") or []) and not any(t.startswith("kind:") for t in (el.get("tags") or [])):   # unused tables are reported by db_unused_table; tests/SQL/config components are standalone by nature
            children_touched = any(c.get("parent") == eid and cid in touched for cid, c in elements.items())
            if not children_touched:
                warnings.append(f"element '{eid}': not connected to anything (orphan)")

    has_components = any(e.get("type") == "component" for e in elements.values())
    if has_components and not any(e.get("type") == "code" for e in elements.values()):
        warnings.append("model has components but no code-level elements; run scan_symbols.py and add the exported functions/classes/routes per component so the viewer can open them")
    elif has_components:
        for cid, c in elements.items():
            if c.get("type") == "component":
                n = sum(1 for k in elements.values() if k.get("parent") == cid and k.get("type") == "code")
                if n < 3 and "db-generated" not in (c.get("tags") or []) and not any(t.startswith("kind:") for t in (c.get("tags") or [])):
                    warnings.append(f"component '{cid}': thin code level ({n} code element{'s' if n != 1 else ''}); run scan_symbols.py on its files and cover the exported functions/classes/routes")
    systems = [e for e in elements.values() if e.get("type") == "system" and not e.get("external")]
    if not systems:
        errors.append("model needs at least one non-external system")
    for e in elements.values():
        if e.get("external") and e.get("type") in ("container", "component", "code"):
            errors.append(f"element '{e['id']}': only people and systems can be external")
    return errors, warnings


COMPLETENESS = [
    ("line_one", "Evidence is a folder or line 1", "line 1 of a file, or a whole folder, only shows the thing exists. Point at the line that proves it (the route, the client setup, the config key).", "points at line 1"),
    ("inferred", "Inferred, not observed", "built from reading the code, not confirmed by a single decisive line. Treat these boxes as a good guess.", "inferred from evidence"),
    ("orphan", "Not connected to anything", "no relationship in or out: either it is standalone (fine) or a connection is missing from the map.", "(orphan)"),
    ("thin_code", "Few code-level elements", "fewer than 3 functions, classes or routes listed, so the code level of this component is mostly empty (expected for SQL, config and test-only components).", "thin code level"),
    ("details", "Missing description or technology", "a box or arrow without a description or technology label.", ("no description", "no technology")),
]


def completeness(model):
    """Group the validator's warnings by what they mean for how far the map can be trusted."""
    _, warnings = validate(model)
    names = {e.get("id"): e.get("name") for e in model.get("elements", []) if isinstance(e, dict)}
    groups = {k: [] for k, *_ in COMPLETENESS}
    for w in warnings:
        for k, _l, _h, needle in COMPLETENESS:
            if any(n in w for n in ((needle,) if isinstance(needle, str) else needle)):
                m = re.search(r"(?:element|component) '([^']+)'", w)
                ident = m.group(1) if m else w.split(":")[0]
                detail = w.split(": ", 1)[1] if ": " in w else w
                groups[k].append({"id": ident if m else "", "name": names.get(ident, ident), "detail": detail})
                break
    out = [{"kind": k, "label": l, "hint": h, "count": len(groups[k]), "items": groups[k]} for k, l, h, _ in COMPLETENESS if groups[k]]
    return {"total": sum(g["count"] for g in out), "groups": out}


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    try:
        with open(argv[1], encoding="utf-8") as f:
            model = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read {argv[1]}: {exc}")
        return 1
    errors, warnings = validate(model)
    for w in warnings:
        print(f"WARN  {w}")
    for e in errors:
        print(f"ERROR {e}")
    n = len(model.get("elements", [])) if isinstance(model, dict) else 0
    print(f"{n} elements, {len(errors)} errors, {len(warnings)} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
