"""Stdlib tests for the C4 Explorer scripts. Run: python3 -I -m unittest discover -s tests -v"""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "c4-explorer", "scripts")
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "sample-model.json")
sys.path.insert(0, SCRIPTS)
import validate_model  # noqa: E402
from c4lib import Model  # noqa: E402


def load():
    with open(FIXTURE, encoding="utf-8") as f:
        return json.load(f)


def run(script, *args):
    return subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, script), *args], capture_output=True, text=True)


class ValidatorTests(unittest.TestCase):
    def test_fixture_is_clean(self):
        errors, warnings = validate_model.validate(load())
        self.assertEqual((errors, warnings), ([], []))

    def assertError(self, mutate, needle):
        m = load()
        mutate(m)
        errors, _ = validate_model.validate(m)
        self.assertTrue(any(needle in e for e in errors), f"{needle!r} not in {errors}")

    def test_bare_uses_rejected(self):
        self.assertError(lambda m: m["relationships"][0].update(description="Uses"), "bare")

    def test_missing_evidence_rejected(self):
        def f(m):
            m["elements"][5].pop("evidence")
        self.assertError(f, "evidence")

    def test_container_needs_technology(self):
        self.assertError(lambda m: m["elements"][5].pop("technology"), "technology")

    def test_wrong_parent_type(self):
        self.assertError(lambda m: m["elements"][7].update(parent="bookshelf"), "must be a container")

    def test_unknown_relationship_end(self):
        self.assertError(lambda m: m["relationships"][0].update(to="nope"), "unknown")

    def test_parent_child_relationship_rejected(self):
        def f(m):
            m["relationships"].append({"from": "api", "to": "loan_svc", "description": "Contains", "assumption": True})
        self.assertError(f, "parent/child")

    def test_line_one_evidence_warns_but_manifests_do_not(self):
        m = load()
        m["elements"][5]["evidence"] = [{"file": "api/src/server.ts", "line": 1}]
        m["elements"][4]["evidence"] = [{"file": "web/package.json", "line": 1}]
        errors, warnings = validate_model.validate(m)
        self.assertEqual(errors, [])
        self.assertTrue(any("api/src/server.ts" in w and "line 1" in w for w in warnings), warnings)
        self.assertFalse(any("package.json" in w for w in warnings), warnings)

    def test_components_without_any_code_level_warn(self):
        m = load()
        m["elements"] = [e for e in m["elements"] if e["type"] != "code"]
        errors, warnings = validate_model.validate(m)
        self.assertEqual(errors, [])
        self.assertTrue(any("no code-level elements" in w for w in warnings), warnings)

    def test_external_person_warns(self):
        m = load()
        m["elements"][0]["external"] = True
        errors, warnings = validate_model.validate(m)
        self.assertEqual(errors, [])
        self.assertTrue(any("people are not 'external'" in w for w in warnings), warnings)

    def test_assumption_contradicts_observed(self):
        self.assertError(lambda m: m["elements"][0].update(status="observed"), "contradicts")


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.m = Model(load())

    def test_context_rolls_up_to_top_level(self):
        inside, outside, edges = self.m.view(None)
        self.assertEqual(set(inside), {"reader", "librarian", "bookshelf", "mailer"})
        self.assertIn(("bookshelf", "mailer"), {(a, b) for a, b, _ in edges})

    def test_component_view_ignores_unrelated_edges(self):
        inside, outside, edges = self.m.view("api")
        self.assertEqual(set(inside), {"auth_ctrl", "loan_svc", "loan_repo", "notifier"})
        self.assertNotIn("reader", outside)
        self.assertEqual(set(outside), {"web", "db", "mailer"})

    def test_code_view(self):
        inside, outside, _ = self.m.view("loan_svc")
        self.assertEqual(set(inside), {"loan_create", "loan_return"})


class ExportTests(unittest.TestCase):
    def test_mermaid(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "d.md")
            r = run("export_mermaid.py", FIXTURE, "-o", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, encoding="utf-8") as f:
                text = f.read()
            for needle in ("C4Context", "C4Container", "C4Component", "System_Boundary(bookshelf_b", "ContainerDb(db", "System_Ext(mailer"):
                self.assertIn(needle, text)
            self.assertEqual(text.count("```mermaid"), 3)

    def test_structurizr(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "w.dsl")
            r = run("export_structurizr.py", FIXTURE, "-o", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, encoding="utf-8") as f:
                text = f.read()
            self.assertEqual(text.count("{"), text.count("}"))
            # Structurizr rejects one-line style blocks ("Too many tokens"); each property needs its own line
            self.assertNotIn('{ shape', text)
            self.assertIn('element "Person" {\n                shape Person\n            }', text)
            for needle in ("workspace ", "softwareSystem", "component ", "reader -> web", "systemContext bookshelf", "component api", "Code-level elements not exported"):
                self.assertIn(needle, text)

    def test_viewer_embeds_model_and_escapes_script_end(self):
        m = copy.deepcopy(load())
        m["elements"][0]["description"] = "</script><b>x</b>"
        with tempfile.TemporaryDirectory() as d:
            src, out = os.path.join(d, "m.json"), os.path.join(d, "i.html")
            with open(src, "w", encoding="utf-8") as f:
                json.dump(m, f)
            r = run("build_viewer.py", src, "-o", out, "--root", d, "--no-elk")
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, encoding="utf-8") as f:
                html = f.read()
            self.assertIn('"name": "Bookshelf"', html)
            self.assertNotIn("</script><b>", html)
            self.assertEqual(html.count("</script>"), 2)  # ELK slot + app script
            self.assertNotIn("EPL-2.0", html)

    def test_viewer_inlines_elk_with_license_notice(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "i.html")
            r = run("build_viewer.py", FIXTURE, "-o", out, "--root", d)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, encoding="utf-8") as f:
                html = f.read()
            self.assertIn("Eclipse Public License 2.0", html)
            self.assertGreater(len(html), 1_000_000)
            self.assertEqual(html.count("</script>"), 2)


if __name__ == "__main__":
    unittest.main()
