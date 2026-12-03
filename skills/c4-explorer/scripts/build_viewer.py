#!/usr/bin/env python3
"""Inline a c4-model.json into the viewer template -> one offline HTML file.

Usage: build_viewer.py MODEL.json [-o OUT.html] [--root /abs/path/to/repo] [--no-elk]
--root enables vscode:// links for evidence (defaults to the current directory).
--no-elk skips inlining the ELK layout engine (~1.6 MB); the viewer then uses its simpler built-in layout.
Python stdlib only.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402,F401
import validate_model  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "assets", "viewer.html")
PATTERN = re.compile(r"/\*MODEL_START\*/.*?/\*MODEL_END\*/", re.S)
ELK_JS = os.path.join(HERE, "..", "assets", "elk.bundled.js")
ELK_NOTICE = (
    "/* elkjs (Eclipse Layout Kernel for JavaScript), unmodified. Copyright (c) Kiel University and others.\n"
    "   Licensed under the Eclipse Public License 2.0 (EPL-2.0): https://www.eclipse.org/legal/epl-2.0/\n"
    "   Source: https://github.com/kieler/elkjs  Full notice: THIRD_PARTY_NOTICES.md in the c4-explorer plugin. */\n"
)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("model")
    ap.add_argument("-o", "--out")
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--no-elk", action="store_true")
    a = ap.parse_args()
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)
    model.setdefault("root", os.path.abspath(a.root))
    model["completeness"] = validate_model.completeness(model)   # computed fresh at build time; the model file is not changed
    # keep the JSON safe inside a <script> element
    data = json.dumps(model, ensure_ascii=False).replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    with open(TEMPLATE, encoding="utf-8") as f:
        html = f.read()
    if not PATTERN.search(html):
        print("ERROR: template has no MODEL_START/MODEL_END markers", file=sys.stderr)
        return 1
    if not a.no_elk and os.path.exists(ELK_JS):
        with open(ELK_JS, encoding="utf-8") as f:
            elk = f.read()
        if "</script" in elk.lower():
            print("ERROR: elk bundle contains </script", file=sys.stderr)
            return 1
        start, end = html.index("/*ELK_START*/"), html.index("/*ELK_END*/")
        html = html[: start + len("/*ELK_START*/")] + "\n" + ELK_NOTICE + elk + "\n" + html[end:]
    html = PATTERN.sub(lambda _m: "/*MODEL_START*/" + data + "/*MODEL_END*/", html, count=1)
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.model)), "index.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"wrote {out} ({len(html) // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
