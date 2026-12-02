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

## 6. Code level (comprehensive, required for every component)

The viewer opens a component only if it has `code` children, and a code view with two or three boxes tells the reader almost nothing. Cover each component properly, and take every line number from the scanner, never from memory.

1. List the component's files, then run the scanner on exactly those files:
   `python3 -I scripts/scan_symbols.py <files or folder> --root "$PWD" --exported-only`
   (drop `--exported-only` for small components; add `--summary` first to see which files are big).
2. Create one `code` element for **every exported function, class, route/handler and key type that does real work**. Skip trivial types, one-line getters and pure re-exports. Target **6-20 per component**.
   - `name`: exactly as in the code (`createLoan()`, `LoanService`, `POST /chat`).
   - `description`: one sentence on what it does and why it matters, not a restatement of the name.
   - `evidence`: the scanner's `file:line` for that symbol.
   - Routes from the scanner (`route` rows) become code elements named `GET /path`; mention the handler in the description.
3. If a component has more than about 20 candidates, group closely related small functions into one element named for the feature or file (line of the first), say how many it stands for in the description, and keep the entry points and public API as individual elements.
4. **Add code-level relationships** for calls you actually saw, citing the call line:
   - between code elements in the same component (`handler` → `validatePayload`);
   - from a code element to something in another component, container or system (`createLoan()` → the database, `sendReminder()` → the email provider). These roll up automatically to the higher levels, so when you add them, drop the equivalent component-level relationship instead of keeping both.
   - Aim for at least one relationship on every code element that has one; entry points should show what they call.
5. Re-run the validator: it warns on components with fewer than 3 code elements.

## 7. Present, then write

Show the user: systems, containers (name, technology, one line each), the 5-8 key relationships, and your questions (max 5). Wait for approval. Then follow steps 3-6 of the workflow in `SKILL.md`.

## Large repos

If there are more than about 50 source files, delegate the scan to an Explore subagent. Ask it for a table: `candidate | kind (container/component/external/person) | evidence file:line | confidence`. You then decide the model; do not let the subagent write the JSON.
