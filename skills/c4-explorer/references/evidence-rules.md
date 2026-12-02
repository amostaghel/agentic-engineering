# Evidence rules

The model is only useful if the reader can tell what is known from what is guessed.

## Every element and relationship carries one of

- `evidence: [{ "file": "api/src/server.ts", "line": 12, "note": "optional" }]`, with `status: "observed"`. You opened the file and saw it. Paths are relative to the repo root; `line` points at the declaration, import, config entry or call that proves it. **Line 1 is almost never the proof** (the validator warns); find the real line with grep before citing it. Line 1 is fine only for manifests such as `package.json` or `docker-compose.yml`.
- `assumption: true`, with `status: "inferred"`. A reasonable inference with no direct proof (typical for people, external systems mentioned only in docs, intent).

Never both. An element with `assumption: true` must not be `observed`. The validator checks this.

## What counts as evidence

| Strong | Weak (use `inferred`) |
|---|---|
| `docker-compose.yml` services, Dockerfiles, k8s manifests, Procfile, `fly.toml`, serverless config | README prose with no matching config |
| Build manifests (`package.json`, `pom.xml`, `go.mod`, `pyproject.toml`) showing a runnable entrypoint | Folder names |
| Route/handler registrations, queue consumers, cron definitions | Variable names |
| Migrations, ORM models, connection strings (never record secret values) | Comments saying "TODO talk to X" |
| SDK imports + a call site (Stripe, S3, Mailgun) | A dependency listed but never imported |

## Rules

1. **Do not infer data ownership from the hosting platform.** A Postgres instance on Supabase is a database container if we own its schema; it is not an "external system" just because someone else hosts it.
2. **Internal vs external is about ownership.** Do we own or deploy its schema or code? Inside. Do we just call it? External system.
3. **Same container does not mean a relationship.** Two components in one container only get an arrow if you saw one call the other (import + call site, event publish/subscribe).
4. **Never invent.** No brokers, caches, gateways, or user types that you did not see. Silence in the code is "unknown", not "none": say so in the description or ask.
5. **Docs vs code disagree?** Stop and ask the user which is current. Record the answer.
6. **Secrets.** Never copy keys, tokens or connection strings into the model or evidence notes.
7. **Dynamic wiring** (DI containers, plugin registries, reflection): mark the relationship `assumption: true` and say how you inferred it.

## Reporting

In your final summary list every `assumption: true` item. The viewer shows these with an amber **?** and dashed arrows, and the "highlight assumptions" filter dims everything else.
