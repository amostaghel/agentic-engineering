#!/usr/bin/env python3
"""Export a c4-model.json to Mermaid C4 diagrams (one Markdown file, one diagram per view).

Usage: export_mermaid.py MODEL.json [-o diagrams.md]
Renders on GitHub, in VS Code and at mermaid.live. Mermaid's C4 support is
experimental: for big models prefer the HTML viewer. Python stdlib only.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
from c4lib import Model  # noqa: E402


def q(s):
    return str(s or "").replace('"', "'").replace("\n", " ")


def node(m, eid, focus_type):
    e = m.elements[eid]
    t = e["type"]
    n, d, tech = q(e["name"]), q(e.get("description")), q(e.get("technology"))
    if t == "person":
        return f'Person_Ext({eid}, "{n}", "{d}")' if e.get("external") else f'Person({eid}, "{n}", "{d}")'
    if t == "system":
        return f'System_Ext({eid}, "{n}", "{d}")' if e.get("external") else f'System({eid}, "{n}", "{d}")'
    if t == "container":
        fn = {"database": "ContainerDb", "queue": "ContainerQueue"}.get(e.get("shape"), "Container")
        return f'{fn}({eid}, "{n}", "{tech}", "{d}")'
    if t == "component":
        fn = {"database": "ComponentDb", "queue": "ComponentQueue"}.get(e.get("shape"), "Component")
        return f'{fn}({eid}, "{n}", "{tech}", "{d}")'
    return f'Component({eid}, "{n}", "{tech}", "{d}")'  # code level has no Mermaid C4 form


def diagram(m, kind, focus):
    inside, outside, edges = m.view(focus)
    head = {"context": "C4Context", "container": "C4Container", "component": "C4Component"}[kind]
    title = {"context": f"System Context: {m.name}"}.get(kind) or f"{'Containers' if kind == 'container' else 'Components'} of {m.elements[focus]['name']}"
    out = [head, f"  title {title}"]
    if kind == "context":
        out += ["  " + node(m, i, None) for i in inside]
    else:
        out += ["  " + node(m, i, None) for i in outside]
        bfn = "System_Boundary" if kind == "container" else "Container_Boundary"
        out.append(f'  {bfn}({focus}_b, "{q(m.elements[focus]["name"])}") {{')
        out += ["    " + node(m, i, None) for i in inside]
        out.append("  }")
    for a, b, rels in edges:
        label, tech = m.edge_label(rels)
        out.append(f'  Rel({a}, {b}, "{q(label)}", "{q(tech)}")')
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("model")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    m = Model.load(a.model)
    parts = [f"# {m.name}: C4 diagrams", "", "Generated from `c4-model.json`. Do not edit by hand; regenerate instead.", ""]
    for kind, focus in m.views():
        label = {"context": "Level 1: System Context", "container": f"Level 2: Containers of {m.elements.get(focus, {}).get('name', '')}", "component": f"Level 3: Components of {m.elements.get(focus, {}).get('name', '')}"}[kind]
        parts += [f"## {label}", "", "```mermaid", diagram(m, kind, focus), "```", ""]
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.model)), "diagrams.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
