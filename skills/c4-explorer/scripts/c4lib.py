"""Shared helpers: load a model and compute the same views the HTML viewer shows."""
import json


class Model:
    def __init__(self, data):
        self.data = data
        self.name = data["name"]
        self.elements = {e["id"]: e for e in data["elements"]}
        self.order = [e["id"] for e in data["elements"]]
        self.relationships = data["relationships"]
        self.kids = {}
        for e in data["elements"]:
            if e.get("parent"):
                self.kids.setdefault(e["parent"], []).append(e["id"])
        self.top = [e["id"] for e in data["elements"] if not e.get("parent")]

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f))

    def chain(self, eid):
        out = []
        e = self.elements.get(eid)
        while e:
            out.insert(0, e["id"])
            e = self.elements.get(e.get("parent")) if e.get("parent") else None
        return out

    def rep(self, eid, focus):
        """Which element stands for `eid` in the view that opens `focus` (None = context)."""
        c = self.chain(eid)
        if focus is None:
            return c[0]
        f = self.chain(focus)
        if len(c) > len(f) and c[: len(f)] == f:
            return c[len(f)]
        for i, x in enumerate(c):
            if i >= len(f) or x != f[i]:
                return x
        return None

    def view(self, focus):
        """Returns (inside_ids, outside_ids, edges) where edges = [(a, b, [rels])]."""
        inside = list(self.kids.get(focus, [])) if focus else list(self.top)
        iset = set(inside)
        agg = {}
        for r in self.relationships:
            a, b = self.rep(r["from"], focus), self.rep(r["to"], focus)
            if not a or not b or a == b or (a not in iset and b not in iset):
                continue
            agg.setdefault((a, b), []).append(r)
        outside = []
        for a, b in agg:
            for x in (a, b):
                if x not in iset and x not in outside:
                    outside.append(x)
        edges = [(a, b, rels) for (a, b), rels in agg.items()]
        return inside, outside, edges

    def views(self):
        """All (kind, focus) pairs worth drawing: context, container views, component views."""
        out = [("context", None)]
        for eid in self.order:
            e = self.elements[eid]
            if e["type"] == "system" and not e.get("external") and self.kids.get(eid):
                out.append(("container", eid))
        for eid in self.order:
            e = self.elements[eid]
            if e["type"] == "container" and self.kids.get(eid):
                out.append(("component", eid))
        return out

    @staticmethod
    def edge_label(rels):
        first = rels[0]
        text = first["description"] + (f" (+{len(rels) - 1} more)" if len(rels) > 1 else "")
        return text, first.get("technology", "")
