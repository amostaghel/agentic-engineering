#!/usr/bin/env python3
"""Export a c4-model.json to Structurizr DSL (workspace.dsl).

Usage: export_structurizr.py MODEL.json [-o workspace.dsl]
Code-level elements have no Structurizr equivalent and are skipped (listed in a comment).
Check with: docker run --rm -v "$PWD":/w structurizr/structurizr validate -w /w/workspace.dsl
Python stdlib only.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from c4lib import Model  # noqa: E402

KEYWORD = {"person": "person", "system": "softwareSystem", "container": "container", "component": "component"}
SHAPES = {"database": ("Database", "Cylinder"), "queue": ("Queue", "Pipe"), "webapp": ("WebApp", "WebBrowser"), "mobile": ("Mobile", "MobileDevicePortrait")}


def q(s):
    return '"' + str(s or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def element(m, eid, depth, skipped):
    e = m.elements[eid]
    t = e["type"]
    pad = "    " * depth
    args = [q(e["name"]), q(e.get("description"))]
    if t in ("container", "component"):
        args.append(q(e.get("technology")))
    tags = []
    if e.get("external"):
        tags.append("External")
    if e.get("shape") in SHAPES:
        tags.append(SHAPES[e["shape"]][0])
    if e.get("assumption") or e.get("status") == "inferred":
        tags.append("Inferred")
    kids = [k for k in m.kids.get(eid, []) if m.elements[k]["type"] != "code"]
    skipped.extend(k for k in m.kids.get(eid, []) if m.elements[k]["type"] == "code")
    line = f'{pad}{eid} = {KEYWORD[t]} {" ".join(args)}'
    if not tags and not kids:
        return [line]
    out = [line + " {"]
    if tags:
        out.append(f'{pad}    tags {" ".join(q(x) for x in tags)}')
    for k in kids:
        out += element(m, k, depth + 1, skipped)
    out.append(pad + "}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("model")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    m = Model.load(a.model)
    skipped = []
    lines = [f'workspace {q(m.name)} {q(m.data.get("description"))} {{', "", "    model {"]
    for eid in m.top:
        lines += element(m, eid, 2, skipped)
    lines.append("")
    n_rel = 0
    for r in m.relationships:
        if m.elements[r["from"]]["type"] == "code" or m.elements[r["to"]]["type"] == "code":
            continue
        tech = f' {q(r["technology"])}' if r.get("technology") else ""
        lines.append(f'        {r["from"]} -> {r["to"]} {q(r["description"])}{tech}')
        n_rel += 1
    lines += ["    }", "", "    views {"]
    n = 0
    for kind, focus in m.views():
        n += 1
        if kind == "context":
            lines += [f"        systemLandscape {q('landscape')} {{", "            include *", "            autolayout tb", "        }"]
        elif kind == "container":
            lines += [f"        systemContext {focus} {q(focus + '_context')} {{", "            include *", "            autolayout tb", "        }",
                      f"        container {focus} {q(focus + '_containers')} {{", "            include *", "            autolayout tb", "        }"]
        else:
            lines += [f"        component {focus} {q(focus + '_components')} {{", "            include *", "            autolayout tb", "        }"]
    def style(tag, *props):
        return [f'            element "{tag}" {{'] + [f"                {p}" for p in props] + ["            }"]

    lines += ["", "        styles {"]
    lines += style("Person", "shape Person")
    lines += style("External", "background #8a8d91")
    lines += style("Inferred", "stroke #f5b73b", "strokeWidth 4")
    for tag, shape in SHAPES.values():
        lines += style(tag, f"shape {shape}")
    lines += ["        }", "    }", "}"]
    if skipped:
        lines += ["", "// Code-level elements not exported (Structurizr has no code level): " + ", ".join(skipped)]
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.model)), "workspace.dsl")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
