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

    def test_completeness_groups_the_warnings(self):
        m = load()
        comp = next(e for e in m["elements"] if e["type"] == "component")
        m["elements"].append({"id": "folder_c", "type": "component", "parent": comp["parent"], "name": "Folder C", "technology": "ts", "description": "d",
                              "status": "inferred", "evidence": [{"file": "src/x", "line": 1}]})
        c = validate_model.completeness(m)
        kinds = {g["kind"]: g for g in c["groups"]}
        for k in ("line_one", "inferred", "orphan", "thin_code"):
            self.assertIn(k, kinds)
        self.assertIn("folder_c", {i["id"] for i in kinds["line_one"]["items"]})
        self.assertEqual(next(i["name"] for i in kinds["inferred"]["items"] if i["id"] == "folder_c"), "Folder C")
        self.assertEqual(c["total"], sum(g["count"] for g in c["groups"]))
        self.assertTrue(all(g["label"] and g["hint"] for g in c["groups"]))

    def test_unused_generated_db_elements_are_not_orphan_warnings(self):
        m = load()
        comp = next(e for e in m["elements"] if e["type"] == "component")
        base = {"type": "component", "parent": comp["parent"], "name": "T", "technology": "sql", "description": "d", "status": "observed",
                "evidence": [{"file": "a.sql", "line": 2}]}
        m["elements"].append(dict(base, id="db_unused", tags=["db-generated"]))
        m["elements"].append(dict(base, id="hand_orphan"))
        m["elements"][-2]["evidence"] = [{"file": "a.sql", "line": 1}]   # a statement that starts on line 1 is real evidence for a generated element
        _, warnings = validate_model.validate(m)
        self.assertFalse(any("db_unused" in w and "line 1" in w for w in warnings), warnings)
        self.assertFalse(any("db_unused" in w and "orphan" in w for w in warnings), warnings)   # db_unused_table already reports it
        self.assertTrue(any("hand_orphan" in w and "orphan" in w for w in warnings), warnings)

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

    def test_findings_panel_has_filters(self):
        with open(os.path.join(ROOT, "skills", "c4-explorer", "assets", "viewer.html"), encoding="utf-8") as f:
            html = f.read()
        for needle in ("renderCompleteness", "bCompleteness", "M.completeness", "F_ABOUT", "fAbout", "F_GROUPS", "fMatch", 'id="fq"', "data-clear", "No findings match these filters"):
            self.assertIn(needle, html)
        for prefix in ("sec_", "perf_", "quality_", "db_", "dep_", "cycle_", "churn_"):
            self.assertIn(f"'{prefix}'", html)   # every layer has a filter group
        for g in ("Security", "Performance", "Quality", "Database", "Dependencies", "Circular", "History", "Duplicates & mechanisms"):
            self.assertIn(f"'{g}': '", html)   # every group explains itself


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
            m["elements"].append({"id": "hand", "type": "code", "parent": "loan_svc", "name": "manual()", "description": "kept", "status": "observed", "evidence": [{"file": "src/svc/loans.ts", "line": 99}]})
            with open(path, "w", encoding="utf-8") as f:
                json.dump(m, f)
            first = sorted(e["id"] for e in m["elements"] if "generated" in (e.get("tags") or []))
            self.assertEqual(run("generate_code_level.py", path, "--root", d, "--scan", "src").returncode, 0)
            with open(path, encoding="utf-8") as f:
                m2 = json.load(f)
            self.assertEqual(sorted(e["id"] for e in m2["elements"] if "generated" in (e.get("tags") or [])), first)
            self.assertIn("hand", {e["id"] for e in m2["elements"]})

    def test_line_one_component_evidence_moves_to_first_symbol_of_an_owned_file(self):
        with tempfile.TemporaryDirectory() as d:
            self.make_repo(d)
            path = self.model(d)
            with open(path, encoding="utf-8") as f:
                m = json.load(f)
            for e in m["elements"]:
                if e["id"] == "loan_svc":
                    e["evidence"] = [{"file": "src/svc/loans.ts", "line": 1}]
                if e["id"] == "auth_ctrl":
                    e["evidence"] = [{"file": "not/owned.ts", "line": 1}]
            with open(path, "w", encoding="utf-8") as f:
                json.dump(m, f)
            self.assertEqual(run("generate_code_level.py", path, "--root", d, "--scan", "src").returncode, 0)
            with open(path, encoding="utf-8") as f:
                m2 = json.load(f)
            ev = {e["id"]: e["evidence"][0] for e in m2["elements"] if e["id"] in ("loan_svc", "auth_ctrl")}
            self.assertEqual(ev["loan_svc"]["line"], 2)       # first symbol, not the doc comment
            self.assertEqual(ev["auth_ctrl"]["line"], 1)      # file the component does not own: untouched

    def test_empty_scan_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            path = self.model(d)
            r = run("generate_code_level.py", path, "--root", d, "--scan", "nowhere")
            self.assertEqual(r.returncode, 1)
            self.assertIn("no source files", r.stderr)


class CallFinderTests(unittest.TestCase):
    FILES = {
        "src/auth/guard.ts": "export function requireUser(req) {\n  return check(req);\n}\nfunction check(r) {\n  return !!r;\n}\nexport function oldGuard() {\n  return 1;\n}\n",
        "src/auth/index.ts": "export { requireUser } from './guard';\n",
        "src/routes/orders.ts": "import { requireUser } from '@/auth';\nimport { price } from '../lib/price';\n"
                                "router.get('/orders', (req, res) => {\n  requireUser(req);\n  res.json(`${price(1)}`);\n  // oldGuard()\n});\n",
        "src/lib/price.ts": "export const price = (n) =>\n  n * 2;\nexport function orphan() {\n  return 0;\n}\n",
        "src/ui/Card.tsx": "import Badge from './Badge';\nexport function Card() {\n  return <Badge />;\n}\n",
        "src/ui/Badge.tsx": "export default function Badge() {\n  return null;\n}\n",
        "svc/main.py": "from .util import slugify\nimport util as u\n\nclass Svc:\n    def a(self):\n        return self.b()\n    def b(self):\n        return slugify('x') + u.helper()\n",
        "svc/util.py": "def slugify(s):\n    return s\ndef helper():\n    return 1\n",
    }

    def setup_repo(self, d):
        for rel, text in self.FILES.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        model = {"version": "1", "name": "T", "elements": [
            {"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": [{"file": "src/lib/price.ts", "line": 1}]},
            {"id": "web", "type": "container", "parent": "sys", "name": "Web", "technology": "x", "description": "d", "status": "observed", "evidence": [{"file": "src/lib/price.ts", "line": 1}]},
            {"id": "c_auth", "type": "component", "parent": "web", "name": "Auth", "technology": "ts", "description": "d", "status": "observed", "evidence": [{"file": "src/auth/guard.ts", "line": 1}], "files": ["src/auth/**"]},
            {"id": "c_app", "type": "component", "parent": "web", "name": "App", "technology": "ts", "description": "d", "status": "observed", "evidence": [{"file": "src/routes/orders.ts", "line": 3}], "files": ["src/routes/**", "src/lib/**", "src/ui/**"]},
            {"id": "c_py", "type": "component", "parent": "web", "name": "Py", "technology": "py", "description": "d", "status": "observed", "evidence": [{"file": "svc/main.py", "line": 4}], "files": ["svc/**"]},
        ], "relationships": []}
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(model, f)
        self.assertEqual(run("generate_code_level.py", path, "--root", d).returncode, 0)
        r = run("find_calls.py", path, "--root", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding="utf-8") as f:
            return json.load(f), r.stdout

    def edges(self, m):
        names = {e["id"]: e["name"] for e in m["elements"]}
        return {(names[r["from"]], names[r["to"]]): r for r in m["relationships"] if r.get("generated")}

    def test_ends_cover_whole_body(self):
        with tempfile.TemporaryDirectory() as d:
            self.setup_repo(d)
            r = run("scan_symbols.py", os.path.join(d, "src/routes/orders.ts"), "--root", d, "--json")
            syms = {s["name"]: s for s in json.loads(r.stdout)}
            self.assertEqual((syms["GET /orders"]["line"], syms["GET /orders"]["end"]), (3, 7))
            r = run("scan_symbols.py", os.path.join(d, "src/lib/price.ts"), "--root", d, "--json")
            self.assertEqual(json.loads(r.stdout)[0]["end"], 2)

    def test_resolves_imports_barrels_jsx_templates_and_python(self):
        with tempfile.TemporaryDirectory() as d:
            m, out = self.setup_repo(d)
            e = self.edges(m)
            self.assertIn(("GET /orders", "requireUser()"), e)       # alias + barrel re-export
            self.assertEqual(e[("GET /orders", "requireUser()")]["confidence"], "high")
            self.assertIn(("GET /orders", "price()"), e)             # call inside a template literal, relative import
            self.assertIn(("requireUser()", "check()"), e)           # same-file call
            self.assertIn(("Card()", "Badge()"), e)                  # JSX render of a default import
            self.assertEqual(e[("Card()", "Badge()")]["description"], "Renders Badge()")
            self.assertIn(("Svc.a()", "Svc.b()"), e)                 # self.method
            self.assertIn(("Svc.b()", "slugify()"), e)               # relative python import
            self.assertIn(("Svc.b()", "helper()"), e)                # module alias attribute call
            self.assertNotIn(("GET /orders", "oldGuard()"), e)       # mentioned only in a comment

    def test_tags_unreferenced_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            m, _ = self.setup_repo(d)
            tags = {e["name"]: e.get("tags", []) for e in m["elements"] if e["type"] == "code"}
            self.assertIn("unreferenced", tags["orphan()"])
            self.assertNotIn("unreferenced", tags["requireUser()"])
            n = len(m["relationships"])
            path = os.path.join(d, "m.json")
            self.assertEqual(run("find_calls.py", path, "--root", d).returncode, 0)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(len(json.load(f)["relationships"]), n)
            self.assertEqual(run("validate_model.py", path).returncode, 0)

    def test_generator_keeps_hand_written_element_without_twin(self):
        with tempfile.TemporaryDirectory() as d:
            m, _ = self.setup_repo(d)
            path = os.path.join(d, "m.json")
            m["elements"].append({"id": "mine", "type": "code", "parent": "c_auth", "name": "requireUser()", "description": "by hand", "status": "observed", "evidence": [{"file": "src/auth/guard.ts", "line": 1}]})
            with open(path, "w", encoding="utf-8") as f:
                json.dump(m, f)
            self.assertEqual(run("generate_code_level.py", path, "--root", d).returncode, 0)
            with open(path, encoding="utf-8") as f:
                m2 = json.load(f)
            self.assertEqual(sum(1 for e in m2["elements"] if e["name"] == "requireUser()"), 1)


class OverlapTests(unittest.TestCase):
    BODY = "  const out = [];\n  for (const item of items) {\n    if (item.active && item.price > 0) {\n      out.push({ id: item.id, total: item.price * item.qty });\n    }\n  }\n  return out.sort((a, b) => a.total - b.total);\n"
    FILES = {
        "src/a/cart.ts": "export function summarizeCart(items) {\n" + BODY + "}\n",
        "src/b/order.ts": "export function summariseOrder(items) {\n" + BODY.replace("item", "row").replace("out", "result") + "}\n"
                          "export function todayUtc() {\n  return new Date().toISOString().slice(0, 10);\n}\n",
        "src/c/time.ts": "export function utcToday() {\n  return new Date().toISOString().slice(0, 10);\n}\n"
                         "export function unrelated(a, b) {\n  const x = a.map((v) => v * 2);\n  const y = b.filter(Boolean);\n  while (x.length > 3) {\n    x.pop();\n  }\n  return [x, y, JSON.stringify(a)];\n}\n",
        "src/auth/one.ts": "import jwt from 'jsonwebtoken';\nexport function signA(u) {\n  return jwt.sign({ u }, 'k');\n}\n",
        "src/auth/two.ts": "export async function signB(sb, e, p) {\n  return sb.auth.signInWithPassword({ email: e, password: p });\n}\n",
    }

    def setup_repo(self, d):
        for rel, text in self.FILES.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        comp = lambda i, g: {"id": i, "type": "component", "parent": "web", "name": i, "technology": "ts", "description": "d", "status": "observed", "evidence": [{"file": "src/lib/price.ts", "line": 1}], "files": [g]}
        model = {"version": "1", "name": "T", "elements": [
            {"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": [{"file": "src/a/cart.ts", "line": 1}]},
            {"id": "web", "type": "container", "parent": "sys", "name": "Web", "technology": "x", "description": "d", "status": "observed", "evidence": [{"file": "src/a/cart.ts", "line": 1}]},
            comp("c_a", "src/a/**"), comp("c_b", "src/b/**"), comp("c_c", "src/c/**"), comp("c_auth", "src/auth/**")],
            "relationships": []}
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(model, f)
        self.assertEqual(run("generate_code_level.py", path, "--root", d).returncode, 0)
        r = run("find_overlaps.py", path, "--root", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
        return m, {e["id"]: e["name"] for e in m["elements"]}

    def kinds(self, m, names, kind):
        return [sorted(names[i] for i in f["elements"]) for f in m["findings"] if f["kind"] == kind]

    def test_near_duplicate_across_components_with_renamed_variables(self):
        with tempfile.TemporaryDirectory() as d:
            m, names = self.setup_repo(d)
            dup = self.kinds(m, names, "duplicate")
            self.assertIn(["summariseOrder()", "summarizeCart()"], dup)
            self.assertEqual(len(dup), 1)  # tiny and unrelated functions are not flagged
            f = next(f for f in m["findings"] if f["kind"] == "duplicate")
            self.assertGreaterEqual(f["score"], 0.85)
            self.assertTrue(f["evidence"] and f["summary"])

    def test_same_words_different_order_is_a_similar_name(self):
        with tempfile.TemporaryDirectory() as d:
            m, names = self.setup_repo(d)
            self.assertIn(["todayUtc()", "utcToday()"], self.kinds(m, names, "similar_name"))

    def test_two_auth_mechanisms_are_reported_with_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            m, _ = self.setup_repo(d)
            f = next(f for f in m["findings"] if f["kind"] == "multiple_mechanisms" and f["concern"] == "authentication")
            self.assertEqual(sorted(x["mechanism"] for x in f["mechanisms"]), ["JWT (jsonwebtoken)", "Supabase Auth"])
            self.assertTrue(all(x["evidence"][0]["file"].startswith("src/auth/") for x in f["mechanisms"]))

    def test_custom_hmac_and_manual_bearer_handling_count_as_auth_mechanisms(self):
        with tempfile.TemporaryDirectory() as d:
            self.setup_repo(d)
            extra = {"src/auth/code.ts": "import { createHmac } from 'crypto';\nexport function codeHmac(c) {\n  return createHmac('sha256', 'k').update(c).digest('hex');\n}\n",
                     "src/auth/header.ts": "export function tokenOf(req) {\n  const h = req.headers.authorization || '';\n  return h.startsWith('Bearer ') ? h.slice(7) : null;\n}\n",
                     "src/hooks/stripe.ts": "export function sig(b) {\n  return b + 'x'; // webhook signature, hmac mentioned in a comment only\n}\n"}
            for rel, text in extra.items():
                full = os.path.join(d, rel)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "w", encoding="utf-8") as f:
                    f.write(text)
            path = os.path.join(d, "m.json")
            self.assertEqual(run("find_overlaps.py", path, "--root", d).returncode, 0)
            with open(path, encoding="utf-8") as f:
                m = json.load(f)
            f = next(f for f in m["findings"] if f["kind"] == "multiple_mechanisms" and f["concern"] == "authentication")
            got = {x["mechanism"]: x for x in f["mechanisms"]}
            self.assertIn("Custom HMAC tokens", got)
            self.assertIn("Manual Bearer-token parsing", got)
            self.assertEqual(got["Custom HMAC tokens"]["evidence"][0]["file"], "src/auth/code.ts")
            self.assertEqual(got["Custom HMAC tokens"]["files"], 1)  # the comment-only mention is ignored

    def test_rerun_replaces_findings_and_model_stays_valid(self):
        with tempfile.TemporaryDirectory() as d:
            m, _ = self.setup_repo(d)
            path = os.path.join(d, "m.json")
            n = len(m["findings"])
            self.assertEqual(run("find_overlaps.py", path, "--root", d).returncode, 0)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(len(json.load(f)["findings"]), n)
            self.assertEqual(run("validate_model.py", path).returncode, 0)


class OverlapNoiseAndCopiesTests(unittest.TestCase):
    def build(self, files, comps):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for rel, text in files.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        els = [{"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": [{"file": next(iter(files)), "line": 1}]},
               {"id": "web", "type": "container", "parent": "sys", "name": "Web", "technology": "x", "description": "d", "status": "observed", "evidence": [{"file": next(iter(files)), "line": 1}]}]
        for cid, g in comps.items():
            els.append({"id": cid, "type": "component", "parent": "web", "name": cid, "technology": "ts", "description": "d", "status": "observed", "evidence": [{"file": next(iter(files)), "line": 1}], "files": [g]})
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"version": "1", "name": "T", "elements": els, "relationships": []}, f)
        self.assertEqual(run("generate_code_level.py", path, "--root", d).returncode, 0)
        self.assertEqual(run("find_overlaps.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
        return m, {e["id"]: e["name"] for e in m["elements"]}

    def fn(self, name, k):
        return f"export function {name}(a) {{\n  return a + {k};\n}}\n"

    def test_plural_and_inverse_pairs_are_kept_but_labelled(self):
        files = {"src/x.ts": self.fn("processLine", 1) + self.fn("processLines", 2) + self.fn("getColorFromPosition", 3) + self.fn("getPositionFromColor", 4)
                 + self.fn("toClause", 9) + self.fn("toClauses", 10) + self.fn("todayUtc", 5) + self.fn("utcToday", 6) + self.fn("trackEvent", 7) + self.fn("track_event", 8)}
        m, names = self.build(files, {"c": "src/**"})
        got = {tuple(sorted(names[i] for i in f["elements"])): f["variant"] for f in m["findings"] if f["kind"] == "similar_name"}
        self.assertEqual(got, {("todayUtc()", "utcToday()"): "reordered",
                               ("trackEvent()", "track_event()"): "spelling",
                               ("processLine()", "processLines()"): "plural",
                               ("toClause()", "toClauses()"): "plural",
                               ("getColorFromPosition()", "getPositionFromColor()"): "inverse"})

    def test_client_mirrors_of_api_functions_are_one_finding(self):
        same = "  const out = [];\n  for (const x of items) {\n    if (x.ok) { out.push(x.id * 2); }\n  }\n  return out.sort();\n"
        py_same = "    out = []\n    for x in items:\n        if x.ok:\n            out.append(x.id * 2)\n    return sorted(out)\n"
        files = {
            "web/api.ts": "export function getUser(id) { return fetch('/u/' + id); }\nexport function listUsers() { return fetch('/u'); }\nexport function makeThing(items) {\n" + same + "}\n",
            "server/users.py": "def get_user(id):\n    return db.get(id)\n\n\ndef list_users():\n    return db.all()\n\n\ndef make_thing(items):\n" + py_same + "\n\ndef load_session(a):\n    return a\n\n\ndef loadSession(a):\n    return a + 1\n",
        }
        m, names = self.build(files, {"web": "web/**", "srv": "server/**"})
        sims = [f for f in m["findings"] if f["kind"] == "similar_name"]
        mirror = [f for f in sims if f["variant"] == "mirror"]
        self.assertEqual(len(mirror), 1)
        got = {names[i] for i in mirror[0]["elements"]}
        self.assertEqual(got, {"getUser()", "get_user()", "listUsers()", "list_users()", "makeThing()", "make_thing()"})   # the client mirrors the API (bodies in two languages never compare as copies)
        self.assertIn("3 functions", mirror[0]["summary"])
        self.assertEqual(len(mirror[0]["examples"]), 3)
        rest = {tuple(sorted(names[i] for i in f["elements"])): f["variant"] for f in sims if f["variant"] != "mirror"}
        self.assertIn(("loadSession()", "load_session()"), rest)     # same language: still its own finding
        self.assertEqual(rest[("loadSession()", "load_session()")], "spelling")
        self.assertNotIn(("makeThing()", "make_thing()"), rest)

    def test_name_pairs_say_whether_their_bodies_match(self):
        same = "  const out = [];\n  for (const x of items) {\n    if (x.ok) { out.push(x.id * 2); }\n  }\n  return out.sort();\n"
        other = "  const m = new Map();\n  items.forEach((v, i) => m.set(v.key, i));\n  while (m.size > 9) { m.delete(m.keys().next().value); }\n  return JSON.stringify([...m]);\n"
        files = {"src/x.ts": "export function makeDoc(items) {\n" + same + "}\nexport function makeDocs(items) {\n" + same.replace("x", "row") + "}\n"
                 "export function depthOf(items) {\n" + same + "}\nexport function depthsOf(items) {\n" + other + "}\n"
                 "export function tinyLine(a) { return a; }\nexport function tinyLines(a) { return a; }\n"}
        m, names = self.build(files, {"c": "src/**"})
        got = {tuple(sorted(names[i] for i in f["elements"])): f["bodies"] for f in m["findings"] if f["kind"] == "similar_name"}
        self.assertEqual(got[("makeDoc()", "makeDocs()")]["verdict"], "bodies match")
        self.assertGreaterEqual(got[("makeDoc()", "makeDocs()")]["structure"], 0.85)
        self.assertEqual(got[("depthOf()", "depthsOf()")]["verdict"], "different bodies")
        self.assertEqual(got[("tinyLine()", "tinyLines()")]["verdict"], "too small to compare")
        f = next(f for f in m["findings"] if f["kind"] == "similar_name" and "makeDoc()" in f["summary"])
        self.assertIn("bodies match", f["summary"])
        order = [f["bodies"]["verdict"] for f in m["findings"] if f["kind"] == "similar_name"]
        self.assertEqual(order, sorted(order, key=["bodies match", "bodies partly similar", "different bodies", "too small to compare"].index))  # proof first

    BIG = "import { a } from './a';\nexport function {n}(rows) {\n  const out = [];\n  for (const r of rows) {\n    if (r.ok && r.size > {k}) {\n      out.push({ id: r.id, size: r.size * {k} });\n    }\n  }\n  return out.sort((x, y) => x.size - y.size);\n}\n"

    def test_copied_folder_is_one_finding_and_unrelated_same_name_files_are_not(self):
        files = {}
        for i, n in enumerate(["alpha", "beta", "gamma"]):
            body = self.BIG.replace("{n}", n).replace("{k}", str(i + 2))
            files[f"supabase/functions/{n}.ts"] = body
            files[f"backend/supabase/functions/{n}.ts"] = body.replace(";", ";;") .replace(";;", ";") + "// drifted\n"
        files["x/util.ts"] = "export const one = (a) => a.map((v) => v * 3).filter(Boolean).reduce((s, v) => s + v, 0);\nexport const two = 2;\n"
        files["y/util.ts"] = "export class Thing {\n  constructor(private name: string) {}\n  greet() { return `hi ${this.name}`; }\n  shout() { return this.greet().toUpperCase(); }\n}\n"
        m, _ = self.build(files, {"c1": "supabase/**", "c2": "backend/**", "c3": "x/**", "c4": "y/**"})
        fs = [f for f in m["findings"] if f["kind"] == "duplicate_file"]
        self.assertEqual(len(fs), 1)
        f = fs[0]
        self.assertEqual(f["scope"], "folder")
        self.assertEqual(f["matched"], 3)
        self.assertIn("backend/supabase/functions", f["summary"])
        self.assertIn("supabase/functions", f["summary"])
        self.assertGreaterEqual(f["score"], 0.8)

    def test_mirrored_folder_is_found_even_when_every_file_is_called_index_ts(self):
        files = {}
        for i in range(10):
            body = self.BIG.replace("{n}", f"fn{i}").replace("{k}", str(i + 2))
            files[f"supabase/functions/f{i}/index.ts"] = body
            if i < 4:
                files[f"backend/supabase/functions/f{i}/index.ts"] = body + "// drift\n"
        m, _ = self.build(files, {"c1": "supabase/**", "c2": "backend/**"})
        fs = [f for f in m["findings"] if f["kind"] == "duplicate_file"]
        self.assertEqual([(f["scope"], f["matched"]) for f in fs], [("folder", 4)])
        self.assertIn("backend/supabase/functions is a near-copy of supabase/functions", fs[0]["summary"])
        self.assertIn("4 of its 4 files", fs[0]["summary"])
        self.assertIn("(10 files there)", fs[0]["summary"])

    def test_single_copied_file_is_reported_as_a_file(self):
        body = self.BIG.replace("{n}", "solo").replace("{k}", "5")
        m, _ = self.build({"a/solo.ts": body, "b/solo.ts": body + "// copy\n", "c/other.ts": self.fn("zzz", 1)}, {"c1": "a/**", "c2": "b/**", "c3": "c/**"})
        fs = [f for f in m["findings"] if f["kind"] == "duplicate_file"]
        self.assertEqual([f["scope"] for f in fs], ["file"])


class DatabaseLayerTests(unittest.TestCase):
    FILES = {
        "supabase/migrations/001_init.sql": """-- core tables
create table public.orgs (
  id uuid primary key,
  name text not null
);
create table public.profiles (
  id uuid primary key,
  email text not null,
  org_id uuid references public.orgs(id)
);
create table public.notes (
  id uuid primary key,
  owner uuid,
  body text,
  constraint notes_owner_fk foreign key (owner) references public.profiles(id)
);
create table public.secrets (id int);
""",
        "supabase/migrations/002_rls.sql": """alter table public.profiles enable row level security;
create policy "read all" on public.profiles for select to anon using (true);
alter table public.notes enable row level security;
create policy "own notes" on public.notes for all to authenticated using (auth.uid() = owner);
alter table public.notes add column title text;
alter table public.notes drop column body;
create function public.bump() returns trigger language plpgsql security definer as $$
begin
  new.title := 'x;y';  -- semicolon inside a dollar-quoted body
  return new;
end;
$$;
create policy "admin upd" on public.notes for update to authenticated using (public.safe_fn(1) = 1) with check (true);
alter table public.legacy enable row level security;
create policy "legacy read" on public.legacy for select to authenticated using (auth.uid() is not null);
create policy "svc" on public.notes for all to service_role using (true);
create trigger t_bump before insert on public.notes for each row execute function public.bump();
create or replace function public.safe_fn(a int) returns int language sql security definer set search_path = public as $$ select a $$;
""",
        "supabase/migrations/003_cleanup.sql": "drop table if exists public.secrets;\n",
        "src/api.ts": "export async function who(sb) {\n  return sb.from('auth.users').select();\n}\n"
                      "export async function listNotes(sb) {\n  return sb.from('notes').select('*');\n}\n"
                      "export async function saveProfile(sb, p) {\n  return sb.from('profiles').insert(p);\n}\n"
                      "export async function bumpAll(sb) {\n  return sb.rpc('safe_fn', { a: 1 });\n}\n"
                      "export async function ghost(sb) {\n  return sb.from('ghost').select();\n}\n"
                      "export async function ghost2(sb) {\n  return sb.table('ghost').select();\n}\n",
    }

    def setup_repo(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for rel, text in self.FILES.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        ev = [{"file": "src/api.ts", "line": 1}]
        model = {"version": "1", "name": "T", "elements": [
            {"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": ev},
            {"id": "web", "type": "container", "parent": "sys", "name": "Web", "technology": "x", "description": "d", "status": "observed", "evidence": ev},
            {"id": "pg", "type": "container", "parent": "sys", "name": "Database", "technology": "PostgreSQL", "shape": "database", "description": "d", "status": "observed", "evidence": ev},
            {"id": "c_api", "type": "component", "parent": "web", "name": "Api", "technology": "ts", "description": "d", "status": "observed", "evidence": ev, "files": ["src/**"]}],
            "relationships": []}
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(model, f)
        self.assertEqual(run("generate_code_level.py", path, "--root", d, "--scan", "src").returncode, 0)
        r = run("find_db.py", path, "--root", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
        return d, path, m

    def test_tables_columns_policies_and_functions_become_elements(self):
        d, path, m = self.setup_repo()
        els = {e["id"]: e for e in m["elements"]}
        tables = {e["name"] for e in m["elements"] if e["type"] == "component" and e.get("parent") == "pg"}
        self.assertEqual(tables, {"orgs", "profiles", "notes", "Database functions"})   # secrets was dropped
        kids = lambda t: {e["name"] for e in m["elements"] if e.get("parent") == next(i for i, x in els.items() if x["name"] == t)}
        self.assertEqual({n.split(" ")[0] for n in kids("notes") if "policy" not in n and "trigger" not in n}, {"id", "owner", "title"})  # body dropped
        self.assertIn("policy: own notes (ALL)", kids("notes"))
        self.assertIn("trigger: t_bump", kids("notes"))
        self.assertEqual(kids("Database functions"), {"bump()", "safe_fn()"})
        self.assertTrue(all(e["evidence"][0]["file"].endswith(".sql") and e["evidence"][0]["line"] > 1 for e in m["elements"] if "db-generated" in (e.get("tags") or []) and e["type"] == "code"))

    def test_foreign_keys_and_code_usage_become_relationships(self):
        d, path, m = self.setup_repo()
        id_of = {e["name"]: e["id"] for e in m["elements"]}
        rels = {(next(e["name"] for e in m["elements"] if e["id"] == r["from"]), next(e["name"] for e in m["elements"] if e["id"] == r["to"])): r for r in m["relationships"] if r.get("generated") or r.get("db_generated")}
        self.assertIn(("notes", "profiles"), rels)           # table-level FOREIGN KEY
        self.assertIn(("profiles", "orgs"), rels)            # inline REFERENCES
        self.assertEqual(rels[("listNotes()", "notes")]["description"], "Reads from notes")
        self.assertEqual(rels[("saveProfile()", "profiles")]["description"], "Writes to profiles")
        self.assertIn(("bumpAll()", "safe_fn()"), rels)      # .rpc() lands on the function element
        self.assertNotIn(("ghost()", "ghost"), rels)

    def findings(self, m, kind):
        return [f for f in m["findings"] if f["kind"] == kind]

    def names(self, m, f):
        by = {e["id"]: e["name"] for e in m["elements"]}
        return sorted(by[i] for i in f["elements"])

    def test_security_and_drift_findings(self):
        d, path, m = self.setup_repo()
        self.assertEqual(self.names(m, self.findings(m, "db_rls_missing")[0]), ["orgs"])
        op = self.findings(m, "db_policy_open")
        self.assertEqual(len(op), 1)
        self.assertEqual(op[0]["scope"], "anyone")   # "admin upd" (restricted USING) and the service_role policy are not open
        self.assertIn("read all", op[0]["summary"])
        self.assertEqual(self.names(m, self.findings(m, "db_definer_no_search_path")[0]), ["bump()"])
        miss = self.findings(m, "db_missing_object")[0]
        self.assertIn("ghost", miss["summary"])
        self.assertEqual(miss["evidence"][0]["file"], "src/api.ts")
        self.assertEqual(miss["summary"].count("ghost"), 1)        # reported once even if reached via two call styles
        self.assertNotIn("auth.users", miss["summary"])            # system schemas are not ours to create
        self.assertEqual(self.names(m, self.findings(m, "db_unused_table")[0]), ["orgs"])
        nm = self.findings(m, "db_table_not_in_migrations")[0]
        self.assertIn("legacy", nm["summary"])
        self.assertNotIn("ghost", nm["summary"])                   # never altered or secured by a migration
        self.assertEqual(nm["evidence"][0]["file"], "supabase/migrations/002_rls.sql")

    def test_rerun_is_idempotent_and_overlaps_keeps_db_findings(self):
        d, path, m = self.setup_repo()
        n_el, n_rel, n_f = len(m["elements"]), len(m["relationships"]), len(m["findings"])
        self.assertEqual(run("find_db.py", path, "--root", d).returncode, 0)
        self.assertEqual(run("find_overlaps.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            m2 = json.load(f)
        self.assertEqual((len(m2["elements"]), len(m2["relationships"])), (n_el, n_rel))
        self.assertEqual(len([f for f in m2["findings"] if f["kind"].startswith("db_")]), len([f for f in m["findings"] if f["kind"].startswith("db_")]))
        self.assertEqual(run("validate_model.py", path).returncode, 0)
        self.assertEqual(len({f["id"] for f in m2["findings"]}), len(m2["findings"]))   # ids stay unique

    def test_picks_the_postgres_container_not_one_that_merely_mentions_supabase(self):
        d, path, m = self.setup_repo()
        ev = [{"file": "src/api.ts", "line": 1}]
        m["elements"] = [e for e in m["elements"] if "db-generated" not in (e.get("tags") or [])]
        for e in m["elements"]:
            if e["id"] == "pg":
                e.pop("shape", None)
                e["technology"] = "PostgreSQL"
        m["elements"].insert(2, {"id": "edge", "type": "container", "parent": "sys", "name": "Edge", "technology": "Deno / Supabase Edge Functions", "description": "d", "status": "observed", "evidence": ev})
        with open(path, "w", encoding="utf-8") as f:
            json.dump(m, f)
        self.assertEqual(run("find_db.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            m2 = json.load(f)
        parents = {e["parent"] for e in m2["elements"] if "db-generated" in (e.get("tags") or []) and e["type"] == "component"}
        self.assertEqual(parents, {"pg"})

    def test_no_database_container_is_a_clear_error(self):
        d, path, m = self.setup_repo()
        m["elements"] = [e for e in m["elements"] if e.get("parent") != "pg" and e["id"] != "pg"]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(m, f)
        r = run("find_db.py", path, "--root", d)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--container", r.stderr)


class DependencyTests(unittest.TestCase):
    FILES = {
        "package.json": json.dumps({"name": "root", "scripts": {"build": "tsc -p .", "test": "vitest run"},
                                    "dependencies": {"react": "^18.0.0", "lodash": "^4.0.0", "moment": "^2.0.0", "dayjs": "^1.0.0", "left-pad": "^1.0.0"},
                                    "devDependencies": {"typescript": "^5", "vitest": "^1", "jest": "^29", "@types/node": "^20", "@types/lodash": "^4"}}, indent=2),
        "apps/web/package.json": json.dumps({"name": "web", "dependencies": {"react": "^17.0.2", "zod": "^3", "dayjs": "^1.11.0"}}, indent=2),
        "src/a.ts": "import React from 'react';\nimport get from 'lodash/get';\nimport dayjs from 'dayjs';\nimport express from 'express';\nimport fs from 'fs';\nimport p from 'node:path';\nimport x from './x';\nimport y from '@/y';\nexport const a = 1;\n",
        "src/text.ts": "export const label = \"Promoted from 'Principal Stage Manager'\";\nexport const t = `moved from '${where}'`;\n",
        "apps/web/src/b.ts": "import { z } from 'zod';\nimport dayjs from 'dayjs';\nimport React from 'react';\nimport type { T } from 'zod/v3';\nconst sharp = require('sharp');\nexport const b = 2;\n",
        "svc/requirements.txt": "requests==2.31\nPyYAML>=6\nunused-lib\n",
        "svc/main.py": "import os\nimport requests\nimport yaml\nimport numpy\nfrom pathlib import Path\n",
    }

    def run_deps(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for rel, text in self.FILES.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"version": "1", "name": "T", "elements": [{"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": [{"file": "src/a.ts", "line": 2}]}], "relationships": []}, f)
        r = run("find_deps.py", path, "--root", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding="utf-8") as f:
            return d, path, json.load(f)

    def of(self, m, kind, where=None):
        return [f for f in m["findings"] if f["kind"] == kind and (where is None or f.get("manifest") == where)]

    def test_unused_and_missing_packages(self):
        d, path, m = self.run_deps()
        unused = self.of(m, "dep_unused", "package.json")[0]
        self.assertEqual(sorted(unused["packages"]), ["jest", "left-pad", "moment"])   # lodash (deep import), tsc/vitest (scripts), @types/* are fine
        lp = next(i for i, l in enumerate(self.FILES["package.json"].split("\n"), 1) if '"left-pad"' in l)
        self.assertIn(lp, [e["line"] for e in unused["evidence"]])   # evidence points at the declaring line
        self.assertEqual(self.of(m, "dep_missing", "package.json")[0]["packages"], ["express"])   # builtins, node:, relative and @/ aliases are not packages
        self.assertEqual(self.of(m, "dep_missing", "apps/web/package.json")[0]["packages"], ["sharp"])
        self.assertEqual(self.of(m, "dep_unused", "apps/web/package.json"), [])

    def test_two_libraries_for_one_job_and_version_drift(self):
        d, path, m = self.run_deps()
        ov = {f["category"]: sorted(f["packages"]) for f in self.of(m, "dep_overlap")}
        self.assertEqual(ov, {"dates": ["dayjs", "moment"], "testing": ["jest", "vitest"]})
        drift = self.of(m, "dep_version_drift")
        major = [f for f in drift if f["level"] == "major"]
        self.assertEqual([(f["package"], sorted(f["versions"])) for f in major], [("react", ["^17.0.2", "^18.0.0"])])
        minor = [f for f in drift if f["level"] == "minor"]
        self.assertEqual(len(minor), 1)                                   # compatible ranges are one summary line, not one finding each
        self.assertEqual(minor[0]["packages"], ["dayjs"])

    def test_python_requirements_are_checked_too(self):
        d, path, m = self.run_deps()
        self.assertEqual(self.of(m, "dep_unused", "svc/requirements.txt")[0]["packages"], ["unused-lib"])   # PyYAML is used as `yaml`
        self.assertEqual(self.of(m, "dep_missing", "svc/requirements.txt")[0]["packages"], ["numpy"])        # os/pathlib are stdlib

    def test_python_requirements_work_without_sys_stdlib_module_names(self):
        # that attribute only exists from Python 3.10; older Pythons must still find missing requirements
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for rel, text in self.FILES.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"version": "1", "name": "T", "elements": [{"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": [{"file": "svc/requirements.txt", "line": 1}]}], "relationships": []}, f)
        script = os.path.join(SCRIPTS, "find_deps.py")
        code = f"import sys, runpy; hasattr(sys, 'stdlib_module_names') and delattr(sys, 'stdlib_module_names'); sys.argv = [{script!r}, {path!r}, '--root', {d!r}]; runpy.run_path({script!r}, run_name='__main__')"
        r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
        self.assertEqual(self.of(m, "dep_missing", "svc/requirements.txt")[0]["packages"], ["numpy"])   # os and pathlib are stdlib even here

    def test_rerun_replaces_dep_findings_and_keeps_others(self):
        d, path, m = self.run_deps()
        n = len([f for f in m["findings"] if f["kind"].startswith("dep_")])
        m["findings"].append({"id": "keep", "kind": "duplicate", "score": 1, "elements": [], "summary": "x", "evidence": []})
        with open(path, "w", encoding="utf-8") as f:
            json.dump(m, f)
        self.assertEqual(run("find_deps.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            m2 = json.load(f)
        self.assertEqual(len([f for f in m2["findings"] if f["kind"].startswith("dep_")]), n)
        self.assertIn("keep", {f["id"] for f in m2["findings"]})
        self.assertEqual(len({f["id"] for f in m2["findings"]}), len(m2["findings"]))
        self.assertEqual(run("validate_model.py", path).returncode, 0)


class CycleTests(unittest.TestCase):
    FILES = {
        "src/a.ts": "import { fb } from './b';\nexport function fa() {\n  return fb();\n}\n",
        "src/b.ts": "import { fc } from './c';\nexport function fb() {\n  return fc();\n}\n",
        "src/c.ts": "import { fa } from './a';\nexport function fc() {\n  return fa();\n}\n",
        "src/d.ts": "import { fa } from './a';\nexport function fd() {\n  return fa();\n}\n",
        "src/t1.ts": "import type { T2 } from './t2';\nexport function t1(x: T2) {\n  return x;\n}\n",
        "src/t2.ts": "import { t1 } from './t1';\nexport type T2 = number;\nexport function t2() {\n  return t1(1);\n}\n",
        "py/p1.py": "from .p2 import g\n\n\ndef f():\n    return g()\n",
        "py/p2.py": "from .p1 import f\n\n\ndef g():\n    return f()\n",
    }

    def setup_repo(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for rel, text in self.FILES.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        ev = [{"file": "src/a.ts", "line": 2}]
        comp = lambda i, files: {"id": i, "type": "component", "parent": "web", "name": i, "technology": "ts", "description": "d", "status": "observed", "evidence": ev, "files": files}
        model = {"version": "1", "name": "T", "elements": [
            {"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": ev},
            {"id": "web", "type": "container", "parent": "sys", "name": "Web", "technology": "x", "description": "d", "status": "observed", "evidence": ev},
            comp("cx", ["src/a.ts", "src/d.ts"]), comp("cy", ["src/b.ts"]), comp("cz", ["src/c.ts"]), comp("cp", ["py/**"])], "relationships": []}
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(model, f)
        for script in ("generate_code_level.py", "find_calls.py", "find_cycles.py"):
            r = run(script, path, "--root", d)
            self.assertEqual(r.returncode, 0, script + r.stderr)
        with open(path, encoding="utf-8") as f:
            return d, path, json.load(f)

    def test_import_cycles_between_files(self):
        d, path, m = self.setup_repo()
        cyc = sorted(sorted(f["files"]) for f in m["findings"] if f["kind"] == "cycle_files")
        self.assertEqual(cyc, [["py/p1.py", "py/p2.py"], ["src/a.ts", "src/b.ts", "src/c.ts"]])   # d.ts only imports the cycle; t1/t2 loop only through `import type`
        f = next(f for f in m["findings"] if f["kind"] == "cycle_files" and "src/a.ts" in f["files"])
        self.assertRegex(f["summary"], r"src/\w\.ts → src/\w\.ts → src/\w\.ts → src/\w\.ts")   # a concrete loop to follow
        self.assertTrue(all(e["line"] == 1 for e in f["evidence"]))                                 # the import lines

    def test_cycles_between_components(self):
        d, path, m = self.setup_repo()
        comp = [f for f in m["findings"] if f["kind"] == "cycle_components"]
        self.assertEqual([sorted(f["elements"]) for f in comp], [["cx", "cy", "cz"]])   # cp is one component: no cycle across components

    def test_rerun_replaces_cycle_findings_and_model_stays_valid(self):
        d, path, m = self.setup_repo()
        n = len([f for f in m["findings"] if f["kind"].startswith("cycle_")])
        self.assertEqual(run("find_cycles.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            m2 = json.load(f)
        self.assertEqual(len([f for f in m2["findings"] if f["kind"].startswith("cycle_")]), n)
        self.assertEqual(run("validate_model.py", path).returncode, 0)


class ChurnTests(unittest.TestCase):
    def git(self, d, *args, who="Ann", date="2025-06-01T12:00:00"):
        env = dict(os.environ, GIT_AUTHOR_NAME=who, GIT_COMMITTER_NAME=who, GIT_AUTHOR_EMAIL=who.lower() + "@x.io", GIT_COMMITTER_EMAIL=who.lower() + "@x.io",
                   GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
        r = subprocess.run(["git", "-C", d, *args], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def commit(self, d, files, msg, **kw):
        for rel, text in files.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        self.git(d, "add", "-A")
        self.git(d, "commit", "-q", "-m", msg, **kw)

    def setup_repo(self, extra_args=()):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        self.git(d, "init", "-q")
        self.commit(d, {"src/a.ts": "export const a = 0;\n", "src/b.ts": "export const b = 0;\n", "src/c.ts": "export const c = 0;\n"}, "feat: start", date="2020-01-01T10:00:00")
        for i in range(1, 6):
            self.commit(d, {"src/a.ts": f"export const a = {i};\n"}, ("fix: patch a again" if i % 2 else "feat: tweak a") + f" {i}", date=f"2025-0{i}-10T10:00:00")
        self.commit(d, {"src/c.ts": "export const c = 1;\n"}, "feat: c", who="Bo", date="2025-05-20T10:00:00")
        self.git(d, "mv", "src/b.ts", "src/b2.ts")
        self.git(d, "commit", "-q", "-m", "refactor: rename b", date="2025-05-25T10:00:00")
        self.commit(d, {"src/b2.ts": "export const b = 9;\n"}, "fix: b2", date="2025-05-30T10:00:00")
        ev = [{"file": "src/a.ts", "line": 1}]
        comp = lambda i, g: {"id": i, "type": "component", "parent": "web", "name": i, "technology": "ts", "description": "d", "status": "observed", "evidence": ev, "files": [g]}
        model = {"version": "1", "name": "T", "elements": [
            {"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": ev},
            {"id": "web", "type": "container", "parent": "sys", "name": "Web", "technology": "x", "description": "d", "status": "observed", "evidence": ev},
            comp("c_all", "src/**")],
            "relationships": [], "findings": [{"id": "x1", "kind": "duplicate", "score": 1, "elements": [], "summary": "dup", "evidence": [{"file": "src/a.ts", "line": 1}]}]}
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(model, f)
        r = run("generate_code_level.py", path, "--root", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run("find_churn.py", path, "--root", d, *extra_args)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding="utf-8") as f:
            return d, path, json.load(f)

    def test_counts_commits_fixes_authors_and_follows_renames(self):
        d, path, m = self.setup_repo()
        files = m["churn"]["files"]
        self.assertEqual(files["src/a.ts"]["commits"], 6)
        self.assertEqual(files["src/a.ts"]["fixes"], 3)
        self.assertEqual(files["src/a.ts"]["authors"], 1)
        self.assertEqual(files["src/c.ts"]["authors"], 2)
        self.assertEqual(files["src/b2.ts"]["commits"], 3)       # create, rename, fix: counted across the rename
        self.assertNotIn("src/b.ts", files)                      # the old name no longer exists
        self.assertEqual(files["src/a.ts"]["last"][:10], "2025-05-10")

    def test_hotspot_fix_heavy_and_compound_findings(self):
        d, path, m = self.setup_repo()
        kinds = {f["kind"]: f for f in m["findings"] if f["kind"].startswith("churn_")}
        self.assertEqual(kinds["churn_hotspot"]["files"][0]["file"], "src/a.ts")
        self.assertIn("src/a.ts", kinds["churn_hotspot"]["summary"])
        self.assertEqual([x["file"] for x in kinds["churn_fix_heavy"]["files"]], ["src/a.ts"])   # 3 of 6 are fixes; b2.ts has too few commits
        self.assertEqual([x["file"] for x in kinds["churn_compound"]["files"]], ["src/a.ts"])    # busiest AND named by another finding
        self.assertIn("duplicate", kinds["churn_compound"]["files"][0]["kinds"])

    def test_components_get_a_churn_summary(self):
        d, path, m = self.setup_repo()
        c = next(e for e in m["elements"] if e["id"] == "c_all")
        self.assertEqual(c["churn"]["commits"], 6 + 3 + 2)
        self.assertEqual(c["churn"]["hottest"], "src/a.ts")

    def test_since_limits_the_window(self):
        d, path, m = self.setup_repo(("--since", "2025-01-01"))
        self.assertEqual(m["churn"]["files"]["src/a.ts"]["commits"], 5)   # the 2020 commit is outside the window

    def test_not_a_git_repo_is_a_clear_error_and_rerun_is_clean(self):
        d, path, m = self.setup_repo()
        n = len([f for f in m["findings"] if f["kind"].startswith("churn_")])
        self.assertEqual(run("find_churn.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            m2 = json.load(f)
        self.assertEqual(len([f for f in m2["findings"] if f["kind"].startswith("churn_")]), n)
        self.assertEqual(len({f["id"] for f in m2["findings"]}), len(m2["findings"]))
        self.assertEqual(run("validate_model.py", path).returncode, 0)
        plain = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(plain, ignore_errors=True))
        r = run("find_churn.py", path, "--root", plain)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("git", r.stderr.lower())


class SecurityTests(unittest.TestCase):
    # fake secrets are assembled at runtime so no secret-looking literal sits in this repo
    AWS = "AKIA" + "ABCDEFGHIJKLMNOP"
    STRIPE = "sk_" + "live_" + "Ab3dE6gH9jK2mN5pQ8rT1vX4"
    HIGH = "q8Zr2Lx9Vb4Nw7Ke1Tc6Yh3Ud5Gj0PsA"
    PEM = "-----BEGIN " + "RSA PRIVATE KEY-----"

    def jwt(self, role):
        import base64
        b = lambda o: base64.urlsafe_b64encode(json.dumps(o).encode()).decode().rstrip("=")
        return b({"alg": "HS256", "typ": "JWT"}) + "." + b({"role": role, "iss": "supabase"}) + ".c2lnbmF0dXJlLXNpZ25hdHVyZS1zaWduYXR1cmU"

    def files(self):
        return {
            "src/config.ts": f"export const aws = '{self.AWS}';\nexport const stripe = \"{self.STRIPE}\";\nconst password = \"{self.HIGH}\";\n"
                             f"const apiKey = 'your-api-key-here';\nconst fromEnv = process.env.STRIPE_KEY;\nexport const svc = '{self.jwt('service_role')}';\nexport const anon = '{self.jwt('anon')}';\n// {self.PEM}\n",
            ".env": f"STRIPE_SECRET_KEY={self.STRIPE}\nPORT=3000\n",
            ".env.example": "STRIPE_SECRET_KEY=your-key-here\n",
            ".env.local": f"OTHER_SECRET={self.HIGH}\nAWS_KEY={self.AWS}\n",
            "client/src/lib/api.ts": "export const api = http();\nexport const make = (b) => api.post('/api/admin/users', b);\n",
            "src/routes/api/onboarding.ts": "export const x = 1;\n",
            "supabase/config.toml": "openai_api_key = \"env(OPENAI_API_KEY)\"\njwt_secret = \"env(AUTH_JWT_SECRET)\"\n",
            "netlify.toml": "SECRETS_SCAN_OMIT_PATHS = \".netlify/plugins/\"\nsecret_file = \"./keys/server.pem\"\n",
            "src/server.ts": "import { router } from './r';\nrouter.post('/open', async (req, res) => {\n  await db.insert(req.body);\n  res.json({ ok: true });\n});\n"
                             "router.post('/secure', requireAuth, async (req, res) => {\n  await db.insert(req.body);\n  res.json({});\n});\n"
                             "router.delete('/x', (req, res) => {\n  if (!req.user) return res.sendStatus(401);\n  res.json({});\n});\n"
                             "router.get('/pub', (req, res) => {\n  res.json({});\n});\n"
                             "const claims = jwt.decode(token);\n",
            "src/admin.ts": "router.use(requireAuth);\nrouter.post('/admin/thing', async (req, res) => {\n  await db.insert(req.body);\n  res.json({});\n});\n",
            "netlify/functions/open.ts": "export const handler = async (event) => {\n  const body = JSON.parse(event.body);\n  await save(body);\n  return { statusCode: 200, body: '{}' };\n};\n",
            "netlify/functions/ok.ts": "export const handler = async (event) => {\n  const h = event.headers.authorization;\n  if (!h) return { statusCode: 401 };\n  return { statusCode: 200 };\n};\n",
            "supabase/functions/hook/index.ts": "Deno.serve(async (req) => {\n  const sig = req.headers.get('stripe-signature');\n  return new Response('ok', { headers: { 'Access-Control-Allow-Origin': '*' } });\n});\n",
            "src/db.ts": "export async function a(id) {\n  return db.query(`SELECT * FROM users WHERE id = ${id}`);\n}\nexport async function b(id) {\n  return db.query('SELECT * FROM users WHERE id = $1', [id]);\n}\n",
            "svc/q.py": "def f(cur, x):\n    cur.execute(f\"select * from t where id={x}\")\n    cur.execute(\"select * from t where id=%s\", (x,))\n",
            "src/danger.ts": "export function d(code, el, html, dir) {\n  eval(code);\n  el.innerHTML = html;\n  el.innerHTML = '<b>ok</b>';\n  exec(`ls ${dir}`);\n}\n",
            "svc/jwt_ok.py": "import jwt\n\ndef ok(t, key):\n    return jwt.decode(t, key, algorithms=['HS256'])\n",
            "svc/jwt_bad.py": "import jwt\n\ndef bad(t):\n    a = jwt.decode(t, options={'verify_signature': False})\n    b = jwt.decode(\n        t, 'k',\n        options={\"verify_signature\": False},\n    )\n    return jwt.get_unverified_claims(t)\n",
            "svc/settings.py": "import os\nSECRET_KEY = os.environ.get('SECRET_KEY') or 'you-will-never-guess'\nJWT_SECRET = os.getenv('JWT_SECRET', 'dev-signing-key-123')\n"
                               "API_TOKEN = os.environ.get('API_TOKEN', 'changeme')\nDB_NAME = os.environ.get('DB_NAME', 'appdb')\nHARD = os.environ['SECRET_KEY']\nEMPTY = os.environ.get('SESSION_SECRET', '')\n"
                               "ENV = os.environ.get('ENV_NAME', 'development')\n"
                               "MSG = os.environ.get('OPENAI_API_KEY', '<your OpenAI API key if not set as env var>')\nSPACED = os.getenv('API_TOKEN', 'set me in the environment')\n",
            "src/settings.ts": "export const a = process.env.JWT_SECRET || 'fallback-signing-secret';\nexport const b = process.env.API_TOKEN ?? 'some-long-default-token';\n"
                               "export const c = process.env.PORT || '3000';\nexport const d = process.env.STRIPE_KEY;\nexport const e = process.env.SESSION_SECRET || '';\n"
                               "export const f = Deno.env.get('SIGNING_SECRET') ?? 'deno-default-secret-value';\n",
            "src/tls.ts": "export const agent = new https.Agent({ rejectUnauthorized: false });\n",
            "src/client.tsx": "export const k = import.meta.env.VITE_SERVICE_ROLE_KEY;\nexport const App = () => null;\n",
            "__tests__/x.test.ts": f"eval('1');\nconst password = \"{self.HIGH}x\";\n",
        }

    def setup_repo(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for rel, text in self.files().items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        for args in (["init", "-q"], ["add", "-A", ":!.env.local"], ["-c", "user.name=a", "-c", "user.email=a@b.c", "commit", "-q", "-m", "x"]):
            self.assertEqual(subprocess.run(["git", "-C", d, *args], capture_output=True).returncode, 0)
        ev = [{"file": "src/server.ts", "line": 2}]
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"version": "1", "name": "T", "elements": [{"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": ev}], "relationships": []}, f)
        r = run("find_security.py", path, "--root", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        return d, path, json.loads(raw), raw, r.stdout

    def of(self, m, kind):
        return [f for f in m["findings"] if f["kind"] == kind]

    def spots(self, f):
        return {(e["file"], e["line"]) for e in f["examples"]}

    def test_secrets_are_found_by_type_and_never_echoed(self):
        d, path, m, raw, out = self.setup_repo()
        f = self.of(m, "sec_secret")[0]
        details = " ".join(e["detail"] for e in f["examples"])
        for kind in ("AWS access key", "Stripe live key", "private key", "Supabase service-role key", "hardcoded password"):
            self.assertIn(kind, details)
        self.assertNotIn("anon", details.lower().replace("anonymous", ""))              # the anon key is public by design
        self.assertEqual(sum(1 for e in f["examples"] if e["file"].startswith("__tests__")), 0)   # fake values in tests are ignored
        self.assertNotIn("your-api-key-here", raw)
        self.assertEqual(f["severity"], "high")
        self.assertNotIn(".env.local", {e["file"] for e in f["examples"]})        # a local, never-committed env file is where secrets belong
        self.assertNotIn("supabase/config.toml", {e["file"] for e in f["examples"]})   # env(NAME) references are not secrets
        self.assertNotIn("netlify.toml", {e["file"] for e in f["examples"]})          # a path or file name is not a secret value
        for secret in (self.AWS, self.STRIPE, self.HIGH, self.jwt("service_role")):
            self.assertNotIn(secret, raw)
            self.assertNotIn(secret, out)

    def test_only_tracked_env_files_with_real_values_are_reported(self):
        d, path, m, raw, out = self.setup_repo()
        f = self.of(m, "sec_env_committed")[0]
        self.assertEqual([e["file"] for e in f["examples"]], [".env"])   # .env.example is a template, .env.local was never committed
        self.assertNotIn(self.STRIPE, raw)

    def test_state_changing_routes_without_an_auth_check(self):
        d, path, m, raw, out = self.setup_repo()
        f = self.of(m, "sec_unauth_route")[0]
        names = {e["detail"] for e in f["examples"]}
        self.assertEqual(names, {"POST /open"})   # client-side api.post(...) calls are not routes          # /secure has middleware, /x checks req.user, GET is read-only, admin.ts has router.use(auth)
        self.assertEqual(f["severity"], "medium")

    def test_serverless_functions_with_no_auth_signal(self):
        d, path, m, raw, out = self.setup_repo()
        f = self.of(m, "sec_open_function")[0]
        self.assertEqual({e["file"] for e in f["examples"]}, {"netlify/functions/open.ts"})   # src/routes/api/*.ts is an Express route file, not a function   # ok.ts checks authorization, the webhook checks a signature

    def test_sql_built_from_strings(self):
        d, path, m, raw, out = self.setup_repo()
        f = self.of(m, "sec_sql_concat")[0]
        self.assertEqual({(e["file"], e["line"]) for e in f["examples"]}, {("src/db.ts", 2), ("svc/q.py", 2)})   # parameterised queries are fine

    def test_secrets_with_a_hardcoded_fallback(self):
        d, path, m, raw, out = self.setup_repo()
        f = self.of(m, "sec_weak_default")[0]
        self.assertEqual(f["severity"], "medium")
        self.assertEqual(self.spots(f), {("svc/settings.py", 2), ("svc/settings.py", 3), ("svc/settings.py", 4), ("src/settings.ts", 1), ("src/settings.ts", 2), ("src/settings.ts", 6)})
        # a placeholder fallback (changeme) is just as live as a clever one; non-secret names (DB_NAME, PORT, ENV_NAME), empty defaults, lookups with no default and defaults that are plainly messages (<...> or with spaces) are not flagged
        self.assertNotIn("you-will-never-guess", json.dumps(m))   # the value is never copied into the model
        self.assertNotIn("fallback-signing-secret", json.dumps(m))

    def test_dangerous_calls_tls_jwt_cors_and_client_exposure(self):
        d, path, m, raw, out = self.setup_repo()
        dang = self.spots(self.of(m, "sec_dangerous_call")[0])
        self.assertEqual(dang, {("src/danger.ts", 2), ("src/danger.ts", 3), ("src/danger.ts", 5)})   # eval, innerHTML = variable, exec(template); not the literal innerHTML or tests
        self.assertEqual(self.spots(self.of(m, "sec_tls_off")[0]), {("src/tls.ts", 1)})
        self.assertEqual(self.spots(self.of(m, "sec_jwt_unverified")[0]), {("src/server.ts", 17), ("svc/jwt_bad.py", 4), ("svc/jwt_bad.py", 5), ("svc/jwt_bad.py", 9)})   # JS decode() never verifies; Python decode() with a key does
        self.assertEqual(self.spots(self.of(m, "sec_cors_open")[0]), {("supabase/functions/hook/index.ts", 3)})
        self.assertEqual(self.of(m, "sec_cors_open")[0]["severity"], "low")
        self.assertEqual(self.spots(self.of(m, "sec_client_exposure")[0]), {("src/client.tsx", 1)})

    def test_rerun_replaces_findings_and_model_stays_valid(self):
        d, path, m, raw, out = self.setup_repo()
        n = len([f for f in m["findings"] if f["kind"].startswith("sec_")])
        self.assertEqual(run("find_security.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            m2 = json.load(f)
        self.assertEqual(len([f for f in m2["findings"] if f["kind"].startswith("sec_")]), n)
        self.assertEqual(len({f["id"] for f in m2["findings"]}), len(m2["findings"]))
        self.assertEqual(run("validate_model.py", path).returncode, 0)


class PerformanceTests(unittest.TestCase):
    FILES = {
        "src/loops.ts": "export async function a(ids, sb) {\n  for (const id of ids) {\n    const r = await sb.from('users').select('*').eq('id', id);\n  }\n}\n"
                        "export async function b(ids, sb) {\n  return Promise.all(ids.map(async (id) => sb.from('t').select('x').eq('id', id)));\n}\n"
                        "export function c(a) {\n  return Array.from(a).map((x) => Buffer.from(x));\n}\n"
                        "export function d(a, m) {\n  for (const x of a) {\n    m.get(x);\n  }\n}\n",
        "src/reads.ts": "export const all = (sb) => sb.from('events').select('*');\n"
                        "export const some = (sb) => sb.from('events').select('*').limit(50);\n"
                        "export const one = (sb) => sb.from('events').select('*').eq('id', 1).single();\n"
                        "export const ins = (sb, r) => sb.from('events').insert(r).select();\n"
                        "export const filt = (sb, ids) => sb.from('events').select('*').in('id', ids);\n"
                        "export const cnt = (sb) => sb.from('events').select('*', { count: 'exact', head: true });\n",
        "src/server.ts": "import fs from 'fs';\nconst cfg = fs.readFileSync('cfg.json');\nrouter.post('/x', (req, res) => {\n  const t = fs.readFileSync('a.txt');\n  res.send(t);\n});\n",
        "src/ui.tsx": "import _ from 'lodash';\nimport moment from 'moment';\nimport { get } from 'lodash-es';\nimport * as Icons from 'lucide-react';\n"
                      "export function A() {\n  useEffect(() => {\n    fetch('/x');\n  });\n  useEffect(() => {\n    fetch('/y');\n  }, []);\n  useEffect(() => {\n    document.title = 'x';\n  });\n  return null;\n}\n",
        "svc/loop.py": "def f(cur, xs):\n    for x in xs:\n        cur.execute('select 1')\n    total = 0\n    for x in xs:\n        total += x\n",
        "svc/app.py": "import time\nimport requests\n\n\nasync def slow():\n    time.sleep(1)\n    requests.get('http://x')\n\n\ndef fine():\n    time.sleep(1)\n",
        "supabase/migrations/001.sql": "create table public.users (id uuid primary key);\ncreate table public.orgs (id uuid primary key);\n"
                                      "create table public.orders (\n  id uuid primary key,\n  user_id uuid references public.users(id),\n  org_id uuid references public.orgs(id)\n);\n"
                                      "create index orders_org_idx on public.orders (org_id);\n"
                                      "create table public.parent (id uuid primary key);\ncreate table public.child (\n  parent_id uuid references public.parent(id),\n  id uuid,\n  primary key (parent_id, id)\n);\n"
                                      "create table public.note (id uuid primary key, owner uuid);\nalter table public.note add constraint note_owner_fk foreign key (owner) references public.users(id);\n",
    }

    def setup_repo(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for rel, text in self.FILES.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"version": "1", "name": "T", "elements": [{"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": [{"file": "src/server.ts", "line": 3}]}], "relationships": []}, f)
        r = run("find_performance.py", path, "--root", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding="utf-8") as f:
            return d, path, json.load(f)

    def spots(self, m, kind):
        fs = [f for f in m["findings"] if f["kind"] == kind]
        return {(e["file"], e["line"]) for f in fs for e in f["examples"]}

    def test_queries_inside_loops(self):
        d, path, m = self.setup_repo()
        got = self.spots(m, "perf_n_plus_one")
        self.assertEqual(got, {("src/loops.ts", 3), ("src/loops.ts", 7), ("svc/loop.py", 3)})   # Array.from / Buffer.from / Map.get in loops are fine
        f = next(f for f in m["findings"] if f["kind"] == "perf_n_plus_one")
        seq = {(e["file"], e["line"]): e["detail"] for e in f["examples"]}
        self.assertIn("one at a time", seq[("src/loops.ts", 3)])
        self.assertIn("all at once", seq[("src/loops.ts", 7)])

    def test_queries_that_read_a_whole_table(self):
        d, path, m = self.setup_repo()
        self.assertEqual(self.spots(m, "perf_unbounded_query"), {("src/reads.ts", 1)})   # limit, single, filter, insert().select() and head-count are bounded

    def test_foreign_keys_without_an_index(self):
        d, path, m = self.setup_repo()
        f = next(f for f in m["findings"] if f["kind"] == "perf_missing_fk_index")
        cols = {e["detail"] for e in f["examples"]}
        self.assertEqual(cols, {"orders.user_id", "note.owner"})   # org_id has an index, parent_id leads the primary key

    def test_blocking_calls_in_handlers_heavy_imports_and_effects(self):
        d, path, m = self.setup_repo()
        self.assertEqual(self.spots(m, "perf_blocking_call"), {("src/server.ts", 4), ("svc/app.py", 6), ("svc/app.py", 7)})   # top-level read and sync def are fine
        self.assertEqual(self.spots(m, "perf_heavy_import"), {("src/ui.tsx", 1), ("src/ui.tsx", 2), ("src/ui.tsx", 4)})
        self.assertEqual(self.spots(m, "perf_effect_no_deps"), {("src/ui.tsx", 6)})   # has deps, or does no fetching: fine

    def test_prints_survive_a_console_that_cannot_show_unicode(self):
        # Windows consoles often default to a legacy code page; the summaries contain characters like the multiplication sign
        d, path, m = self.setup_repo()
        env = dict(os.environ, PYTHONIOENCODING="ascii:strict")
        for script in ("find_performance.py", "find_quality.py", "validate_model.py"):
            args = [path] if script == "validate_model.py" else [path, "--root", d]
            r = subprocess.run([sys.executable, os.path.join(SCRIPTS, script), *args], capture_output=True, text=True, env=env)   # not -I: -I would ignore the env var
            self.assertEqual(r.returncode, 0, f"{script}: {r.stderr[-300:]}")

    def test_rerun_replaces_findings_and_model_stays_valid(self):
        d, path, m = self.setup_repo()
        n = len([f for f in m["findings"] if f["kind"].startswith("perf_")])
        self.assertGreater(n, 0)
        self.assertEqual(run("find_performance.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            m2 = json.load(f)
        self.assertEqual(len([f for f in m2["findings"] if f["kind"].startswith("perf_")]), n)
        self.assertEqual(len({f["id"] for f in m2["findings"]}), len(m2["findings"]))
        self.assertEqual(run("validate_model.py", path).returncode, 0)


class QualityTests(unittest.TestCase):
    def setup_repo(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        big = "export function huge(x) {\n" + "".join(f"  if (x === {i}) {{ console.log({i}); }}\n" for i in range(90)) + "  return x;\n}\n"
        big += "".join(f"export const k{i} = {i};\n" for i in range(600))
        files = {
            "src/good.ts": "/** adds */\nexport function add(a, b) {\n  return a + b;\n}\n",
            "src/good.test.ts": "import { add } from './good';\ntest('add', () => add(1, 2));\n",
            "lib/bad.ts": big,
        }
        for rel, text in files.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        ev = [{"file": "src/good.ts", "line": 1}]
        comp = lambda i, g: {"id": i, "type": "component", "parent": "web", "name": i, "technology": "ts", "description": "d", "status": "observed", "evidence": ev, "files": [g]}
        model = {"version": "1", "name": "T", "elements": [
            {"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": ev},
            {"id": "web", "type": "container", "parent": "sys", "name": "Web", "technology": "x", "description": "d", "status": "observed", "evidence": ev},
            comp("c_good", "src/**"), comp("c_bad", "lib/**")],
            "relationships": [],
            "findings": [{"id": "s1", "kind": "sec_secret", "severity": "high", "score": 1, "elements": [], "summary": "key", "evidence": [{"file": "lib/bad.ts", "line": 1}]}]}
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(model, f)
        self.assertEqual(run("generate_code_level.py", path, "--root", d).returncode, 0)
        r = run("find_quality.py", path, "--root", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding="utf-8") as f:
            return d, path, json.load(f)

    def comp(self, m, i):
        return next(e for e in m["elements"] if e["id"] == i)

    def test_long_functions_and_huge_files(self):
        d, path, m = self.setup_repo()
        lf = next(f for f in m["findings"] if f["kind"] == "quality_long_function")
        self.assertEqual({(e["file"], e["line"]) for e in lf["examples"]}, {("lib/bad.ts", 1)})
        self.assertIn("lines", lf["examples"][0]["detail"])
        hf = next(f for f in m["findings"] if f["kind"] == "quality_huge_file")
        self.assertEqual({e["file"] for e in hf["examples"]}, {"lib/bad.ts"})

    def test_untested_components(self):
        d, path, m = self.setup_repo()
        uf = next(f for f in m["findings"] if f["kind"] == "quality_untested")
        self.assertEqual(uf["elements"], ["c_bad"])   # c_good has good.test.ts importing it

    def test_scores_grades_and_reasons(self):
        d, path, m = self.setup_repo()
        g, b = self.comp(m, "c_good")["quality"], self.comp(m, "c_bad")["quality"]
        self.assertGreaterEqual(g["score"], 90)
        self.assertEqual(g["grade"], "A")
        self.assertLess(b["score"], 60)
        self.assertIn(b["grade"], ("D", "F"))
        self.assertTrue(any("long function" in r for r in b["reasons"]))
        self.assertTrue(any("security" in r for r in b["reasons"]))
        low = next(f for f in m["findings"] if f["kind"] == "quality_low_score")
        self.assertEqual(low["elements"], ["c_bad"])
        self.assertEqual(m["quality"]["components"], 2)

    def test_rerun_replaces_and_model_stays_valid(self):
        d, path, m = self.setup_repo()
        n = len([f for f in m["findings"] if f["kind"].startswith("quality_")])
        self.assertGreater(n, 0)
        self.assertEqual(run("find_quality.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            m2 = json.load(f)
        self.assertEqual(len([f for f in m2["findings"] if f["kind"].startswith("quality_")]), n)
        self.assertEqual(len({f["id"] for f in m2["findings"]}), len(m2["findings"]))
        self.assertEqual(run("validate_model.py", path).returncode, 0)


class PinEvidenceTests(unittest.TestCase):
    FILES = {
        "src/pages/Home.tsx": "// header\n// more\nimport x from 'y';\n\nexport function Home() {\n  return 1;\n}\nexport function Other() {\n  return 2;\n}\n",
        "src/pages/Big.tsx": "import a from 'a';\nexport const A = () => 1;\nexport const B = () => 2;\nexport const C = () => 3;\n",
        "config/app.toml": "# settings\n\n[api]\nport = 1\n",
        "lib/util.ts": "export function good() {\n  return 1;\n}\n",
        "src/pages/sub/Deep.tsx": "export const D1 = () => 1;\nexport const D2 = () => 2;\n",
        "src/pages/sub/types.ts": "export type T1 = 1;\nexport type T2 = 2;\nexport type T3 = 3;\nexport type T4 = 4;\nexport type T5 = 5;\nexport type T6 = 6;\n",
        "app/Top.ts": "export const top = () => 1;\n",
        "app/inner/Many.ts": "".join(f"export const m{i} = () => {i};\n" for i in range(5)),
        "lib/header.ts": "/** docs */\n\nexport function late() {\n  return 1;\n}\n",
    }

    def setup_repo(self, elements, relationships=()):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for rel, text in self.FILES.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        ev = [{"file": "lib/util.ts", "line": 1}]
        base = [{"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": ev},
                {"id": "web", "type": "container", "parent": "sys", "name": "Web", "technology": "x", "description": "d", "status": "observed", "evidence": [{"file": "lib/util.ts", "line": 2}]}]
        model = {"version": "1", "name": "T", "elements": base + list(elements), "relationships": list(relationships)}
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(model, f)
        r = run("pin_evidence.py", path, "--root", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding="utf-8") as f:
            return d, path, json.load(f)

    def comp(self, i, evidence, status="inferred", **kw):
        return dict({"id": i, "type": "component", "parent": "web", "name": i, "technology": "ts", "description": "d", "status": status, "evidence": evidence}, **kw)

    def ev(self, m, i):
        return next(e for e in m["elements"] if e["id"] == i)["evidence"][0]

    def test_folder_evidence_points_at_a_symbol_in_the_busiest_file(self):
        d, path, m = self.setup_repo([self.comp("pages", [{"file": "src/pages", "line": 1}], files=["src/pages/**"])])
        self.assertEqual((self.ev(m, "pages")["file"], self.ev(m, "pages")["line"]), ("src/pages/Big.tsx", 2))   # Big has 3 exports, Home 2
        self.assertEqual(next(e for e in m["elements"] if e["id"] == "pages")["status"], "observed")

    def test_the_cited_folder_wins_over_broader_globs_and_types_do_not_count(self):
        d, path, m = self.setup_repo([self.comp("sub", [{"file": "src/pages/sub", "line": 1}], files=["src/pages/**"])])
        self.assertEqual((self.ev(m, "sub")["file"], self.ev(m, "sub")["line"]), ("src/pages/sub/Deep.tsx", 1))   # not Big.tsx (outside the folder), not types.ts (6 type-only exports)

    def test_files_directly_in_the_folder_beat_deeper_ones(self):
        d, path, m = self.setup_repo([self.comp("app", [{"file": "app", "line": 1}])])
        self.assertEqual(self.ev(m, "app")["file"], "app/Top.ts")   # Many.ts has more exports but lives in a sub-folder

    def test_line_one_moves_to_the_first_symbol_or_first_real_line(self):
        d, path, m = self.setup_repo([self.comp("home", [{"file": "src/pages/Home.tsx", "line": 1}]),
                                      self.comp("cfg", [{"file": "config/app.toml", "line": 1}]),
                                      self.comp("late", [{"file": "lib/header.ts", "line": 1}])])
        self.assertEqual(self.ev(m, "home")["line"], 5)
        self.assertEqual(self.ev(m, "cfg")["line"], 3)
        self.assertEqual(self.ev(m, "late")["line"], 3)

    def test_missing_path_falls_back_to_the_component_files(self):
        d, path, m = self.setup_repo([self.comp("gone", [{"file": "src/pages/nothing-.ts", "line": 1}], files=["src/pages/**"])])
        self.assertEqual(self.ev(m, "gone")["file"], "src/pages/Big.tsx")

    def test_good_evidence_generated_and_unfindable_are_left_alone(self):
        d, path, m = self.setup_repo([self.comp("ok", [{"file": "lib/util.ts", "line": 2}], status="observed"),
                                      self.comp("gen", [{"file": "src/pages/Home.tsx", "line": 1}], tags=["generated"]),
                                      self.comp("nowhere", [{"file": "nope/none.ts", "line": 1}])])
        self.assertEqual(self.ev(m, "ok")["line"], 2)
        self.assertEqual(self.ev(m, "gen")["line"], 1)
        self.assertEqual(self.ev(m, "nowhere")["file"], "nope/none.ts")
        self.assertEqual(next(e for e in m["elements"] if e["id"] == "nowhere")["status"], "inferred")

    def test_relationships_and_rerun(self):
        ext = {"id": "ext", "type": "system", "name": "Ext", "description": "d", "external": True, "status": "observed", "evidence": [{"file": "lib/util.ts", "line": 2}]}
        rel = {"from": "web", "to": "ext", "description": "Fetches pages from", "technology": "x", "status": "observed", "evidence": [{"file": "src/pages/Home.tsx", "line": 1}]}
        d, path, m = self.setup_repo([ext], [rel])
        self.assertEqual(m["relationships"][0]["evidence"][0]["line"], 5)
        strip = lambda x: json.dumps({k: v for k, v in x.items() if k != "analysis"}, sort_keys=True)   # the run-time stamp changes every run
        before = strip(m)
        self.assertEqual(run("pin_evidence.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(strip(json.load(f)), before)   # idempotent
        self.assertEqual(run("validate_model.py", path).returncode, 0)


class AnalysisStampTests(unittest.TestCase):
    LAYERS = ["generate_code_level", "pin_evidence", "find_calls", "find_db", "find_overlaps", "find_deps", "find_cycles", "find_churn",
              "find_security", "find_performance", "find_quality"]

    def make(self, git):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        os.makedirs(os.path.join(d, "src"))
        with open(os.path.join(d, "src", "a.ts"), "w", encoding="utf-8") as f:
            f.write("export function a() {\n  return 1;\n}\n")
        os.makedirs(os.path.join(d, "migrations"))
        with open(os.path.join(d, "migrations", "1.sql"), "w", encoding="utf-8") as f:
            f.write("create table public.t (id uuid primary key);\n")
        if git:
            env = dict(os.environ, GIT_AUTHOR_NAME="A", GIT_COMMITTER_NAME="A", GIT_AUTHOR_EMAIL="a@x.io", GIT_COMMITTER_EMAIL="a@x.io")
            for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
                subprocess.run(["git", "-C", d, *args], capture_output=True, env=env, check=True)
        ev = [{"file": "src/a.ts", "line": 1}]
        model = {"version": "1", "name": "T", "elements": [
            {"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": ev},
            {"id": "web", "type": "container", "parent": "sys", "name": "Web", "technology": "x", "description": "d", "status": "observed", "evidence": ev},
            {"id": "db", "type": "container", "parent": "sys", "name": "DB", "technology": "PostgreSQL", "shape": "database", "description": "d", "status": "observed", "evidence": ev},
            {"id": "c", "type": "component", "parent": "web", "name": "C", "technology": "ts", "description": "d", "status": "observed", "evidence": ev, "files": ["src/**"]}],
            "relationships": []}
        outside = tempfile.mkdtemp()   # the model lives outside the repo so it does not count as an uncommitted change
        self.addCleanup(lambda: __import__("shutil").rmtree(outside, ignore_errors=True))
        path = os.path.join(outside, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(model, f)
        return d, path

    def load_model(self, path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def test_every_layer_stamps_when_it_ran(self):
        d, path = self.make(git=True)
        for layer in self.LAYERS:
            r = run(layer + ".py", path, "--root", d)
            self.assertEqual(r.returncode, 0, f"{layer}: {r.stderr}")
            a = self.load_model(path)["analysis"]
            at = a["layers"][layer]["at"]
            self.assertRegex(at, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
            self.assertTrue(at.endswith("Z") or "+" in at[10:] or "-" in at[10:], at)   # carries a UTC offset
            self.assertEqual(a["at"], max(v["at"] for v in a["layers"].values()))
        self.assertEqual(set(a["layers"]), set(self.LAYERS))

    def test_records_the_commit_that_was_analyzed(self):
        d, path = self.make(git=True)
        self.assertEqual(run("find_deps.py", path, "--root", d).returncode, 0)
        a = self.load_model(path)["analysis"]
        sha = subprocess.run(["git", "-C", d, "rev-parse", "--short=9", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(a["commit"], sha)
        self.assertFalse(a["dirty"])
        with open(os.path.join(d, "src", "b.ts"), "w", encoding="utf-8") as f:
            f.write("export const b = 1;\n")
        self.assertEqual(run("find_deps.py", path, "--root", d).returncode, 0)
        self.assertTrue(self.load_model(path)["analysis"]["dirty"])   # uncommitted changes were part of what was analyzed

    def test_works_outside_git_and_updates_on_rerun(self):
        d, path = self.make(git=False)
        self.assertEqual(run("find_deps.py", path, "--root", d).returncode, 0)
        a = self.load_model(path)["analysis"]
        self.assertIsNone(a.get("commit"))
        first = a["layers"]["find_deps"]["at"]
        import time
        time.sleep(1.1)
        self.assertEqual(run("find_deps.py", path, "--root", d).returncode, 0)
        self.assertGreater(self.load_model(path)["analysis"]["layers"]["find_deps"]["at"], first)
        self.assertEqual(run("validate_model.py", path).returncode, 0)

    def test_viewer_shows_when_the_analysis_ran(self):
        with open(os.path.join(ROOT, "skills", "c4-explorer", "assets", "viewer.html"), encoding="utf-8") as f:
            html = f.read()
        for needle in ("M.analysis", 'id="analyzed"', "toLocaleString"):
            self.assertIn(needle, html)


class NaturallyThinTests(unittest.TestCase):
    FILES = {
        "src/app.ts": "export function app() {}\n",
        "tests/a.test.ts": "test('a', () => {});\n",
        "tests/b.spec.ts": "test('b', () => {});\n",
        "vitest.config.ts": "export default {};\n",
        "db/001.sql": "create table t (id int);\n",
        "db/README.md": "# db\n",
        "settings/app.json": "{}\n",
        "settings/app.yml": "a: 1\n",
        "pkg/__init__.py": "",
        "mixed/a.test.ts": "test('m', () => {});\n",
        "mixed/real.ts": "export function real() {}\n",
    }

    def setup_repo(self, extra=()):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for rel, text in self.FILES.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        ev = [{"file": "src/app.ts", "line": 1}]
        comp = lambda i, g, **kw: dict({"id": i, "type": "component", "parent": "web", "name": i, "technology": "ts", "description": "d", "status": "observed", "evidence": ev, "files": g}, **kw)
        model = {"version": "1", "name": "T", "elements": [
            {"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": ev},
            {"id": "web", "type": "container", "parent": "sys", "name": "Web", "technology": "x", "description": "d", "status": "observed", "evidence": ev},
            comp("code", ["src/**"]), comp("tests", ["tests/**", "vitest.config.ts", "pkg/__init__.py"]), comp("sql", ["db/**"]), comp("cfg", ["settings/**"]),
            comp("mixed", ["mixed/**"], tags=["keep-me"]), comp("nofiles", None, evidence=[{"file": "tests", "line": 1}])] + list(extra),
            "relationships": []}
        model["elements"][-1].pop("files")
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(model, f)
        r = run("generate_code_level.py", path, "--root", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding="utf-8") as f:
            return d, path, json.load(f)

    def tags(self, m, i):
        return next(e for e in m["elements"] if e["id"] == i).get("tags") or []

    def test_components_made_only_of_tests_sql_or_config_are_tagged(self):
        d, path, m = self.setup_repo()
        self.assertIn("kind:tests", self.tags(m, "tests"))     # tests plus a vitest config and an empty __init__.py (package markers do not count as code)
        self.assertIn("kind:sql", self.tags(m, "sql"))          # .sql plus a README
        self.assertIn("kind:config", self.tags(m, "cfg"))
        self.assertIn("kind:tests", self.tags(m, "nofiles"))   # no globs: falls back to the folder its evidence cites
        for i in ("code", "mixed"):
            self.assertFalse([t for t in self.tags(m, i) if t.startswith("kind:")], i)   # real code in them
        self.assertIn("keep-me", self.tags(m, "mixed"))        # hand-written tags survive

    def test_tag_is_dropped_when_a_component_gains_real_code(self):
        d, path, m = self.setup_repo()
        os.makedirs(os.path.join(d, "lib"))
        with open(os.path.join(d, "lib", "helper.ts"), "w", encoding="utf-8") as f:
            f.write("export function helper() {}\n")
        for e in m["elements"]:
            if e["id"] == "tests":
                e["files"].append("lib/helper.ts")   # real code joins the tests component
        with open(path, "w", encoding="utf-8") as f:
            json.dump(m, f)
        self.assertEqual(run("generate_code_level.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
        self.assertNotIn("kind:tests", self.tags(m, "tests"))   # a non-test source file now lives there

    def test_validator_skips_thin_and_orphan_warnings_for_them(self):
        d, path, m = self.setup_repo()
        _, warnings = validate_model.validate(m)
        text = "\n".join(w for w in warnings if "orphan" in w or "thin code" in w)
        for i in ("tests", "sql", "cfg"):
            self.assertNotIn(f"'{i}'", text, text)
        self.assertIn("'code'", text)    # real code components still warn
        self.assertIn("'mixed'", text)


class AlembicDatabaseTests(unittest.TestCase):
    # file names are chosen so that alphabetical order is WRONG; only the down_revision chain replays correctly
    FILES = {
        "migrations/versions/x_users.py": """revision = 'a1'
down_revision = None
import sqlalchemy as sa
from alembic import op


def upgrade():
    op.create_table('user',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('username', sa.String(length=64), nullable=True),
    sa.Column('email', sa.String(length=120), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_user_email'), 'user', ['email'], unique=True)


def downgrade():
    op.drop_table('user')
""",
        "migrations/versions/y_posts.py": """revision = 'b2'
down_revision = 'a1'
import sqlalchemy as sa
from alembic import op


def upgrade():
    op.create_table('post',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('body', sa.String(length=140), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('org_id', sa.Integer(), sa.ForeignKey('org.id')),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('post', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_post_user_id'), ['user_id'], unique=False)
    op.create_table('scratch', sa.Column('id', sa.Integer(), nullable=False), sa.PrimaryKeyConstraint('id'))
    op.create_table('org', sa.Column('id', sa.Integer(), nullable=False), sa.PrimaryKeyConstraint('id'))


def downgrade():
    op.drop_table('post')
""",
        "migrations/versions/a_cols.py": """revision = 'c3'
down_revision = 'b2'
import sqlalchemy as sa
from alembic import op


def upgrade():
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.add_column(sa.Column('about_me', sa.String(length=140), nullable=True))
        batch_op.drop_column('email')
    op.add_column('post', sa.Column('language', sa.String(length=5), nullable=True))
    op.drop_table('scratch')


def downgrade():
    op.drop_table('post')
""",
        "app/models.py": "def f():\n    return 1\n",
    }

    def setup_repo(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for rel, text in self.FILES.items():
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        ev = [{"file": "app/models.py", "line": 1}]
        model = {"version": "1", "name": "T", "elements": [
            {"id": "sys", "type": "system", "name": "T", "description": "d", "status": "observed", "evidence": ev},
            {"id": "web", "type": "container", "parent": "sys", "name": "Web", "technology": "x", "description": "d", "status": "observed", "evidence": ev},
            {"id": "pg", "type": "container", "parent": "sys", "name": "Database", "technology": "SQLite", "shape": "database", "description": "d", "status": "observed", "evidence": ev},
            {"id": "c_app", "type": "component", "parent": "web", "name": "App", "technology": "py", "description": "d", "status": "observed", "evidence": ev, "files": ["app/**"]}],
            "relationships": []}
        path = os.path.join(d, "m.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(model, f)
        r = run("find_db.py", path, "--root", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding="utf-8") as f:
            return d, path, json.load(f)

    def test_python_migrations_are_replayed_in_revision_order(self):
        d, path, m = self.setup_repo()
        els = {e["id"]: e for e in m["elements"]}
        tables = {e["name"] for e in m["elements"] if e["type"] == "component" and e.get("parent") == "pg"}
        self.assertEqual(tables, {"user", "post", "org"})     # scratch was dropped; the downgrade() drops are ignored
        cols = lambda t: {e["name"].split(" ")[0] for e in m["elements"] if e.get("parent") == next(i for i, x in els.items() if x["name"] == t and x.get("parent") == "pg") and "policy" not in e["name"]}
        self.assertEqual(cols("user"), {"id", "username", "about_me"})   # email dropped, about_me added, in chain order
        self.assertEqual(cols("post"), {"id", "body", "user_id", "org_id", "language"})
        tbl = next(e for e in m["elements"] if e["name"] == "user" and e.get("parent") == "pg")
        self.assertEqual(tbl["evidence"][0]["file"], "migrations/versions/x_users.py")
        self.assertGreater(tbl["evidence"][0]["line"], 1)                 # the create_table call, not the top of the file

    def test_postgres_security_findings_are_not_raised_for_python_migrations(self):
        d, path, m = self.setup_repo()
        self.assertEqual([f["kind"] for f in m["findings"] if f["kind"].startswith("db_rls")], [])   # row-level security is a Postgres feature; Alembic alone says nothing about it

    def test_foreign_keys_and_indexes_come_through(self):
        d, path, m = self.setup_repo()
        name = {e["id"]: e["name"] for e in m["elements"]}
        fks = {(name[r["from"]], name[r["to"]]) for r in m["relationships"] if "foreign" in (r.get("technology") or "")}
        self.assertEqual(fks, {("post", "user"), ("post", "org")})      # constraint form and inline sa.ForeignKey
        self.assertEqual(run("find_performance.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            m2 = json.load(f)
        f = next(f for f in m2["findings"] if f["kind"] == "perf_missing_fk_index")
        self.assertEqual({e["detail"] for e in f["examples"]}, {"post.org_id"})   # user_id has ix_post_user_id; org_id has none

    def test_rerun_and_validation(self):
        d, path, m = self.setup_repo()
        n = len(m["elements"])
        self.assertEqual(run("find_db.py", path, "--root", d).returncode, 0)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["elements"]), n)
        self.assertEqual(run("validate_model.py", path).returncode, 0)


class OlderPythonCompatibilityTests(unittest.TestCase):
    def test_no_f_string_syntax_that_only_python_3_12_accepts(self):
        # Python 3.12 allows reusing the outer quote (or a backslash) inside an f-string expression; 3.9 to 3.11 raise a SyntaxError,
        # and ast.parse(feature_version=...) does not notice. Check every source file for it.
        import ast
        import glob
        problems = []
        files = glob.glob(os.path.join(SCRIPTS, "*.py")) + [os.path.join(ROOT, "tests", "test_scripts.py")]
        for path in files:
            with open(path, encoding="utf-8") as f:
                src = f.read()
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if not isinstance(node, ast.JoinedStr):
                    continue
                seg = ast.get_source_segment(src, node) or ""
                body = seg.lstrip("fFrRbBuU")
                quote = body[:3] if body[:3] in ('"""', "'''") else body[:1]
                for part in node.values:
                    if isinstance(part, ast.FormattedValue):
                        inner = ast.get_source_segment(src, part.value) or ""
                        if quote in inner or "\\" in inner:
                            problems.append(f"{os.path.basename(path)}:{node.lineno}: {inner[:60]!r}")
        self.assertEqual(problems, [])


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

    def test_viewer_embeds_completeness_without_changing_the_model_file(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "i.html")
            before = open(FIXTURE, encoding="utf-8").read()
            self.assertEqual(run("build_viewer.py", FIXTURE, "-o", out, "--root", d, "--no-elk").returncode, 0)
            self.assertIn('"completeness"', open(out, encoding="utf-8").read())
            self.assertEqual(open(FIXTURE, encoding="utf-8").read(), before)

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

    def test_viewer_has_findings_panel_and_model_findings_survive_build(self):
        with tempfile.TemporaryDirectory() as d:
            m = load()
            m["findings"] = [{"id": "f1", "kind": "duplicate", "score": 0.9, "elements": ["loan_create", "loan_renew"], "summary": "x", "evidence": [{"file": "a.ts", "line": 1}]}]
            src, out = os.path.join(d, "m.json"), os.path.join(d, "i.html")
            with open(src, "w", encoding="utf-8") as f:
                json.dump(m, f)
            r = run("build_viewer.py", src, "-o", out, "--root", d, "--no-elk")
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, encoding="utf-8") as f:
                html = f.read()
            for needle in ('id="bFindings"', "function renderFindings", '"findings"'):
                self.assertIn(needle, html)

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


class SkillPackagingTests(unittest.TestCase):
    ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent
    FORBIDDEN = ("mcp__", "sherpa-b", "shb_telemetry", "{{PATH.", "{{MCP", "MCP_FULL")

    def skills(self):
        return sorted(p.parent for p in (self.ROOT / "skills").glob("*/SKILL.md"))

    def test_frontmatter_names_match_folders(self):
        for d in self.skills():
            head = (d / "SKILL.md").read_text(encoding="utf-8").split("---")[1]
            self.assertIn("name: " + d.name + "\n", head, d.name)
            self.assertIn("description:", head, d.name)

    def test_workflow_skills_are_standalone(self):
        for name in ("ideation", "begin-coding", "review-my-code", "finish-coding"):
            for f in (self.ROOT / "skills" / name).rglob("*"):
                if f.is_file():
                    text = f.read_text(encoding="utf-8")
                    for bad in self.FORBIDDEN:
                        self.assertNotIn(bad, text, f"{f.name} mentions {bad}")

    def test_read_file_targets_exist(self):
        import re
        for name in ("ideation", "begin-coding", "review-my-code", "finish-coding"):
            d = self.ROOT / "skills" / name
            text = (d / "workout.yaml").read_text(encoding="utf-8")
            for m in re.finditer(r'^\s+(?:path|template): "([^"]+)"', text, re.M):
                self.assertTrue((d / m.group(1)).exists(), f"{name}: missing {m.group(1)}")

    def test_manifests_agree(self):
        import json
        plug = json.loads((self.ROOT / ".claude-plugin/plugin.json").read_text())
        mk = json.loads((self.ROOT / ".claude-plugin/marketplace.json").read_text())
        self.assertEqual(plug["name"], mk["plugins"][0]["name"])
        self.assertEqual(plug["version"], mk["plugins"][0]["version"])


if __name__ == "__main__":
    unittest.main()
