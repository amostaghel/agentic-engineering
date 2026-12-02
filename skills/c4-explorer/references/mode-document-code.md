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

## 6. Code level (required for every component you modelled)

The viewer opens a component only if it has `code` children, so a model without them stops at the component view. For **each** component, add 2-6 `code` elements: the functions, classes or files a newcomer should read first (the entry point, the main public function, the core class). Each needs:

- `type: "code"`, `parent: <component id>`, a `name` like `createLoan()` or `loans.ts`, and a one-sentence `description`.
- `evidence` pointing at the **declaration line** (grep for it; never line 1 unless the file really starts there).
- No `technology` needed. Relationships between code elements are optional; add one only when you saw the call.

Do not list every function: pick the few that explain the component. If a component is too thin to have code worth naming (a single re-export), say so in its description and give it one code element for its file.

## 7. Present, then write

Show the user: systems, containers (name, technology, one line each), the 5-8 key relationships, and your questions (max 5). Wait for approval. Then follow steps 3-6 of the workflow in `SKILL.md`.

## Large repos

If there are more than about 50 source files, delegate the scan to an Explore subagent. Ask it for a table: `candidate | kind (container/component/external/person) | evidence file:line | confidence`. You then decide the model; do not let the subagent write the JSON.
