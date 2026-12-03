# Mode: document-code (map an existing codebase)

Goal: a validated `c4-model.json` whose every claim points at a file you opened.

## 1. Scope

Confirm in one line: which repo or sub-folder, which system is "ours", and the depth wanted (default: context + containers, plus components for the 1-3 containers that matter most). If the repo is a monorepo, ask which apps are in scope.

## 2. Discover runtime building blocks (containers)

Look for what **runs**, in this order:

1. `docker-compose*.yml`, `Dockerfile*`, `k8s/`, `helm/`, `fly.toml`, `Procfile`, `serverless.yml`, `vercel.json`, Terraform: each service/image/function is a candidate container.
2. Build manifests with an entrypoint: `package.json` (`scripts.start`, `bin`, workspaces), `pyproject.toml`, `pom.xml`, `go.mod` + `cmd/*`, `Cargo.toml`.
3. Frontends: framework config (`next.config.*`, `vite.config.*`) → a web app container, separate from the API it calls.
4. Data stores: connection strings/ORM config/migrations → database containers. Caches, queues, buckets likewise.
5. Background work: queue consumers, cron/scheduler definitions, worker entrypoints.

Repo shape hints:

- **Monolith:** usually one app container + data stores; put the substance in components.
- **Monorepo:** each deployable app is a container; shared packages are not.
- **Serverless:** group functions by responsibility into 1-3 containers; do not make one per function.
- **Microservices:** one container per owned service; show messaging infra once.
- **Library/CLI:** the system is the library; containers may be just "CLI" and "Library API". Say so.

## 3. Discover external systems and people

- External systems: SDK imports with a call site, webhook handlers, OAuth providers, payment/email/storage/LLM APIs. Cite the import/call.
- People: auth roles, admin routes, docs. Otherwise one or two plausible roles marked `assumption: true`.

## 4. Discover relationships

- Between containers: HTTP clients/fetch base URLs, DB connections, queue publish/consume, env var wiring in compose/config.
- Between components: imports + a real call site. Keep the few that explain the flow.
- Cite `file:line` for each.

## 5. Components (only for chosen containers)

Group by responsibility, not by folder. Name them from the domain (`Loan Service`), not the file. Aim for 4-12 per container.

## 6. Code level: complete, generated from the files each component owns

There is **no cap**. The goal is a complete picture of the codebase, so you decide *which files belong to which component* and a script generates every code element, with exact lines. Do not pick symbols by hand.

1. **Assign every source file to exactly one component.** Add a `files` list (paths or globs relative to the repo root; `**` works) to each component in `c4-model.json`:
   `"files": ["src/services/messaging/**", "src/routes/api/stripe.ts"]`, optionally `"files_exclude": [...]`.
   If some files fit nowhere, create a component for them (for example "Shared utilities"). Never leave files out: coverage is how completeness is measured.
2. **Generate the code level:**
   `python3 -I scripts/generate_code_level.py docs/architecture/c4/c4-model.json --root "$PWD" --scan <source folders>`
   It creates one `code` element for every function, method, class, type, route and exported constant, grouped by file, with the exact `file:line` and the doc-comment as description. Re-running replaces earlier generated elements and keeps hand-written ones.
3. **Read the coverage report** it prints (files owned vs total, biggest unassigned folders). Adjust `files` and add components until about 95% or more of the real source files are owned. What remains unassigned should be only things that are not source you wrote (generated code, vendored files, config).
4. **Find the calls:** `python3 -I scripts/find_calls.py docs/architecture/c4/c4-model.json --root "$PWD"`
   It reads every function body, follows imports (relative, `@/` aliases, barrel re-exports, Python modules), and writes one relationship per caller/callee pair with the call-site line, marked `generated`, with a `confidence` (`high` = same file or import-resolved; `medium` = unique name, drawn dashed). Ambiguous names and external packages are skipped, never guessed. It also tags code nothing references (`unreferenced`, `tests_only`) and prints the most-called functions. Re-running replaces earlier generated relationships.
4b. **Pin vague evidence:** run `python3 -I scripts/pin_evidence.py docs/architecture/c4/c4-model.json --root "$PWD"`. Components that cite a folder, a missing path or line 1 get the line that shows the code exists (the first exported symbol of the busiest file in the cited folder, or the first real line of a config file); an `inferred` box pinned to a real symbol becomes `observed`. Safe to re-run. Still prefer citing a `file:line` yourself.
5. **Database layer (if the repo has SQL migrations):** make sure the model has a database container, then run `python3 -I scripts/find_db.py docs/architecture/c4/c4-model.json --root "$PWD"`. It replays every `.sql` file and every Alembic migration (Python files with `upgrade()`, in `down_revision` order), adds one component per table and view (columns, policies and triggers as code elements) plus a "Database functions" component, links tables by foreign key, links application code to the tables it reads and writes (`.from()`, `.rpc()`), and writes `db_*` findings: RLS off, open policies, SECURITY DEFINER without search_path, tables created outside migrations, tables the code uses that no migration creates, tables nothing references. Run it after `generate_code_level.py` (it needs the code elements) and re-run it whenever that is re-run.
6. **Overlaps:** `python3 -I scripts/find_overlaps.py ...` writes the duplicate, similar-name and competing-mechanism findings (it keeps the `db_*` ones).
7. **More analysis layers (each writes findings into the model; run any or all, re-running replaces that layer's findings):**
   - `find_deps.py`: declared vs imported packages, two libraries for one job, version drift.
   - `find_cycles.py`: import loops between files, call loops between components (run after `find_calls.py`).
   - `find_churn.py`: git history: most-changed files, files patched again and again, busy files that also have other findings (needs a git repo).
   - `find_security.py`: hardcoded secrets (never echoed), committed `.env` files, routes and functions with no visible auth, SQL built from strings, eval/innerHTML/shell, TLS off, unverified JWTs, open CORS, secrets in the browser bundle. It is a pattern scan, not a penetration test. Tell the user to rotate any real credential it reports.
   - `find_performance.py`: database or HTTP calls inside loops (one at a time vs all at once), Supabase selects that read a whole table, foreign keys with no index, blocking calls in handlers and async code, whole-library imports in client code, `useEffect` with no dependency array. Pattern leads, not profiling; one-off `scripts/` folders are skipped for loops and whole-table reads.
   - `find_quality.py` (run last): grades each component A-F from long functions, huge files, missing tests, undocumented exports and the findings above; the reasons are listed per component. A heuristic for where to look first, not a verdict.
8. **Extras by hand (optional):** add relationships for flows the finder cannot see (events, DB-mediated, dynamic dispatch), citing the line. A hand-written relationship for the same pair wins over a generated one.
9. Re-run the validator.

The viewer handles very large components itself (compact boxes grouped into a frame per file), so do not split components just to keep them small. Split them only when they mix unrelated responsibilities.

## 7. Present, then write

Show the user: systems, containers (name, technology, one line each), the 5-8 key relationships, and your questions (max 5). Wait for approval. Then follow steps 3-6 of the workflow in `SKILL.md`.

## Large repos

If there are more than about 50 source files, delegate the scan to an Explore subagent. Ask it for a table: `candidate | kind (container/component/external/person) | evidence file:line | confidence`. You then decide the model; do not let the subagent write the JSON.

The viewer's **Map completeness** button lists where the map itself is thin (evidence on a folder or line 1, inferred boxes, unconnected boxes, empty code levels). It is computed by `build_viewer.py` from the validator's warnings each build; the model file is not changed.
