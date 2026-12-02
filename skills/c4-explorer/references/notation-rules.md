# C4 notation rules

## The four levels

| Level | Shows | Rule of thumb |
|---|---|---|
| 1 System Context | People and software systems around the system in scope | Audience: anyone. No technology. |
| 2 Container | Runnable/deployable units inside one system | A container is something you can start: SPA, API, worker, DB, queue, mobile app, serverless function group. |
| 3 Component | Major building blocks inside one container | Groups of code with a clear responsibility (controller, service, repository, adapter). |
| 4 Code | Classes/functions inside one component | Only when it teaches something. Usually generated or skipped. |

Simon Brown's golden rule: **Context + Container are enough for most teams.** Add components only for the containers people actually need to understand.

## Container: what it is and is not

- It **is** a separately runnable/deployable process or data store.
- It is **not** a Docker container, a folder, a package, a shared library, or a class.
- A single-page app and the API that serves it are **two** containers (browser runtime vs server runtime), even if one repo builds both.
- Shared libraries, SDKs and design systems are **not** containers: fold them into the components that use them, or mention them in a description.
- One broker is one container; do not draw each topic or queue as its own container.
- A database shared by several services is one container; do not duplicate it per service.

## Elements

- `name`: a noun phrase. `Loan Service`, not `service/loans.ts`.
- `description`: one short sentence about responsibility, not implementation.
- `technology`: required on containers and components (`Node.js / Express`, `PostgreSQL`, `React SPA`).
- `shape`: `person`, `box`, `database`, `queue`, `webapp`, `mobile`.
- `external: true` only on software systems we do not own. People are never external; they keep the person colour.

## Relationships

- Direction = who initiates the interaction, not data flow. The web app calls the API (arrow web → api) even though data flows back.
- Description is a verb phrase that says **why**: `Looks up members in`, `Sends reminder emails via`. Never bare `Uses`, `Calls`, `Reads`, `Writes`, `Talks to`.
- `technology` is the protocol or mechanism: `HTTPS/JSON`, `SQL/TCP`, `AMQP`, `function call`.
- No bidirectional arrows. If both sides initiate, make two relationships.
- Relate leaf elements (usually components or containers). The viewer rolls them up to the parent level for you, so do **not** also write a parent-level duplicate.
- No relationship between an element and its own parent or child.

## Anti-patterns

- **Code structure mirror:** one component per file or folder. Components are responsibilities, not directory listings.
- **Missing middle:** jumping from "system" straight to classes. Make sure containers exist first.
- **Everything talks to everything:** if a component has more than ~6 relationships, you are probably listing imports; keep only the interactions that matter.
- **Layers as containers:** "Controller layer", "Business layer" are components inside one container.
- **Tech soup in context view:** no technology names on people or systems at Level 1.
- **Unlabelled people:** people are assumptions unless the code shows roles (auth roles, admin routes). Mark them `assumption: true`.
