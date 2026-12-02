#!/usr/bin/env python3
"""Inline a c4-model.json into the viewer template -> one offline HTML file.

Usage: build_viewer.py MODEL.json [-o OUT.html] [--root /abs/path/to/repo]
--root enables vscode:// links for evidence (defaults to the current directory).
Python stdlib only.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "assets", "viewer.html")
PATTERN = re.compile(r"/\*MODEL_START\*/.*?/\*MODEL_END\*/", re.S)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("model")
    ap.add_argument("-o", "--out")
    ap.add_argument("--root", default=os.getcwd())
    a = ap.parse_args()
    with open(a.model, encoding="utf-8") as f:
        model = json.load(f)
    model.setdefault("root", os.path.abspath(a.root))
    # keep the JSON safe inside a <script> element
    data = json.dumps(model, ensure_ascii=False).replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    with open(TEMPLATE, encoding="utf-8") as f:
        html = f.read()
    if not PATTERN.search(html):
        print("ERROR: template has no MODEL_START/MODEL_END markers", file=sys.stderr)
        return 1
    html = PATTERN.sub(lambda _m: "/*MODEL_START*/" + data + "/*MODEL_END*/", html, count=1)
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.model)), "index.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"wrote {out} ({len(html) // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
