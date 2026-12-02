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

    def test_thin_code_level_warns_per_component(self):
        m = load()
        m["elements"] = [e for e in m["elements"] if not (e["type"] == "code" and e.get("parent") == "loan_repo")]
        m["relationships"] = [r for r in m["relationships"] if not r["from"].startswith("repo_") and not r["to"].startswith("repo_")]
        errors, warnings = validate_model.validate(m)
        self.assertEqual(errors, [])
        self.assertTrue(any("component 'loan_repo': thin code level (0" in w for w in warnings), warnings)
        self.assertFalse(any("component 'loan_svc'" in w for w in warnings), warnings)

    def test_components_without_any_code_level_warn(self):
        m = load()
        gone = {e["id"] for e in m["elements"] if e["type"] == "code"}
        m["elements"] = [e for e in m["elements"] if e["type"] != "code"]
        m["relationships"] = [r for r in m["relationships"] if r["from"] not in gone and r["to"] not in gone]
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
        inside, outside, edges = self.m.view("loan_svc")
        self.assertEqual(set(inside), {"loan_create", "loan_return", "loan_renew", "loan_validate"})
        self.assertIn(("loan_create", "loan_validate"), {(a, b) for a, b, _ in edges})


class ScannerTests(unittest.TestCase):
    def scan(self, name, text):
        import scan_symbols
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, name)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            return scan_symbols.scan_file(p, d)

    def test_python_functions_classes_routes(self):
        syms = self.scan("app/api.py", '''import x
CONST_A = 1
_HIDDEN = 2

class Svc:
    def run(self):
        pass
    def _helper(self):
        pass

@router.post("/chat")
async def chat():
    pass
''')
        got = {(s["kind"], s["name"], s["line"], s["exported"]) for s in syms}
        self.assertIn(("class", "Svc", 5, True), got)
        self.assertIn(("method", "Svc.run", 6, True), got)
        self.assertIn(("method", "Svc._helper", 8, False), got)
        self.assertIn(("route", "POST /chat", 11, True), got)
        self.assertIn(("function", "chat", 12, True), got)
        self.assertIn(("const", "CONST_A", 2, True), got)
        self.assertIn(("const", "_HIDDEN", 3, False), got)

    def test_typescript_symbols_and_routes(self):
        syms = self.scan("src/loans.ts", '''export async function createLoan(a: string) {}
function helper() {}
export class LoanService {}
export interface Row { id: string }
export const toRow = (r: any): Row => r;
router.get('/loans/:id', handler);
''')
        got = {(s["kind"], s["name"], s["line"], s["exported"]) for s in syms}
        self.assertIn(("function", "createLoan", 1, True), got)
        self.assertIn(("function", "helper", 2, False), got)
        self.assertIn(("class", "LoanService", 3, True), got)
        self.assertIn(("type", "Row", 4, True), got)
        self.assertIn(("function", "toRow", 5, True), got)
        self.assertIn(("route", "GET /loans/:id", 6, True), got)

    def test_cli_skips_tests_and_vendor_dirs(self):
        with tempfile.TemporaryDirectory() as d:
            for rel in ("src/a.ts", "src/a.test.ts", "node_modules/x/b.ts", "tests/c.py"):
                p = os.path.join(d, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    f.write("export function f() {}\n" if rel.endswith(".ts") else "def f():\n    pass\n")
            r = run("scan_symbols.py", d, "--root", d, "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            files = {s["file"] for s in json.loads(r.stdout)}
            self.assertEqual(files, {"src/a.ts"})


class GeneratorTests(unittest.TestCase):
    def make_repo(self, d):
        files = {
            "src/svc/loans.ts": "/** Creates a loan. */\nexport function createLoan() {}\nexport function returnLoan() {}\nfunction helper() {}\n",
            "src/svc/legacy/old.ts": "export function oldThing() {}\n",
            "src/routes/api.ts": "router.get('/loans', h);\nexport const x = 1;\n",
            "src/util/dates.ts": "export function todayUtc() {}\n",
            "src/util/dates.test.ts": "export function t() {}\n",
        }
        for rel, text in files.items():
            p = os.path.join(d, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)

    def model(self, d):
        m = load()
        m["elements"] = [e for e in m["elements"] if e["type"] != "code"]
        m["relationships"] = [r for r in m["relationships"] if r["from"] not in {"loan_create", "loan_return", "loan_renew", "loan_validate", "repo_insert", "repo_close", "repo_open", "notify_due", "notify_build", "notify_sched", "login", "logout", "refresh"} and r["to"] not in {"loan_validate", "notify_due", "notify_build"}]
        for e in m["elements"]:
            if e["id"] == "loan_svc":
                e["files"] = ["src/svc/**"]
                e["files_exclude"] = ["src/svc/legacy/**"]
            if e["id"] == "auth_ctrl":
                e["files"] = ["src/routes/api.ts"]
        path = os.path.join(d, "model.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(m, f)
        return path

    def test_generates_every_symbol_with_exact_lines_and_coverage(self):
        with tempfile.TemporaryDirectory() as d:
            self.make_repo(d)
            path = self.model(d)
            r = run("generate_code_level.py", path, "--root", d, "--scan", "src")
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(path, encoding="utf-8") as f:
                m = json.load(f)
            code = [e for e in m["elements"] if e["type"] == "code"]
            names = {(e["parent"], e["name"], e["evidence"][0]["file"], e["evidence"][0]["line"]) for e in code}
            self.assertIn(("loan_svc", "createLoan()", "src/svc/loans.ts", 2), names)
            self.assertIn(("loan_svc", "returnLoan()", "src/svc/loans.ts", 3), names)
            self.assertIn(("loan_svc", "helper()", "src/svc/loans.ts", 4), names)  # private ones too: complete, not curated
            self.assertIn(("auth_ctrl", "GET /loans", "src/routes/api.ts", 1), names)
            self.assertNotIn("oldThing()", {e["name"] for e in code})  # files_exclude honoured
            self.assertEqual(next(e for e in code if e["name"] == "createLoan()")["description"], "Creates a loan.")
            self.assertTrue(all("generated" in e["tags"] and e["group"] == e["evidence"][0]["file"] for e in code))
            cov = m["coverage"]
            self.assertEqual(cov["files_total"], 4)  # tests excluded, legacy file counted as unowned
            self.assertEqual(cov["files_assigned"], 2)
            self.assertEqual(cov["percent"], 50.0)
            self.assertIn("src/util", cov["unassigned_by_folder"])
            errors, _ = validate_model.validate(m)
            self.assertEqual(errors, [])

    def test_rerun_is_idempotent_and_keeps_hand_written_code(self):
        with tempfile.TemporaryDirectory() as d:
            self.make_repo(d)
            path = self.model(d)
            self.assertEqual(run("generate_code_level.py", path, "--root", d, "--scan", "src").returncode, 0)
            with open(path, encoding="utf-8") as f:
                m = json.load(f)
            m["elements"].append({"id": "hand", "type": "code", "parent": "loan_svc", "name": "manual()", "description": "kept", "status": "observed", "evidence": [{"file": "src/svc/loans.ts", "line": 2}]})
            with open(path, "w", encoding="utf-8") as f:
                json.dump(m, f)
            first = sorted(e["id"] for e in m["elements"] if "generated" in (e.get("tags") or []))
            self.assertEqual(run("generate_code_level.py", path, "--root", d, "--scan", "src").returncode, 0)
            with open(path, encoding="utf-8") as f:
                m2 = json.load(f)
            self.assertEqual(sorted(e["id"] for e in m2["elements"] if "generated" in (e.get("tags") or [])), first)
            self.assertIn("hand", {e["id"] for e in m2["elements"]})

    def test_empty_scan_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            path = self.model(d)
            r = run("generate_code_level.py", path, "--root", d, "--scan", "nowhere")
            self.assertEqual(r.returncode, 1)
            self.assertIn("no source files", r.stderr)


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
