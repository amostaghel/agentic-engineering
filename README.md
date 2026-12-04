# Agentic Engineering toolkit

A Claude Code plugin for the [agentic engineering workshop](https://sherpa-b.com/workshops/agentic-engineering/). It has four coding workflows and C4 Explorer.

## Commands

| Command | What it does | Needs |
|---|---|---|
| `/ideation` | frame the change you want to make, explore how to build it, plan how to validate it | nothing |
| `/begin-coding` | pick a GitHub issue, create a branch, write tests first, implement | git repo, GitHub remote, `gh auth login` |
| `/review-my-code` | review your own changes against quality guidelines before asking for review | git repo with commits |
| `/finish-coding` | update specs, file follow-ups, clean up, mark the PR ready | git repo, GitHub remote, `gh` |
| `/c4-explorer` | map the codebase into a click-through C4 model (also starts from a plain request) | Python 3 |

The four workflows run only when you type them. Commands also work with the plugin name in front, for example `/agentic-engineering:ideation`.

# C4 Explorer

A Claude Code skill that maps a codebase into **one** evidence-backed C4 model and lets you **click through every level** (system context → containers → components → code) in an offline HTML viewer. On top of the map it runs a set of checks (duplicated code, security, performance, dependencies, history and more) and shows the results next to the boxes they are about.

## Install

You need [Claude Code](https://claude.com/claude-code) and Python 3 on your PATH (`python3`, or `python` / `py -3` on Windows). Nothing else: no Docker, Java or npm.

```
/plugin marketplace add amostaghel/agentic-engineering
/plugin install agentic-engineering@agentic-engineering-marketplace
```

Then, in any repo, ask Claude: **"Document this codebase as an interactive C4 architecture model I can click through, and tell me what problems it finds."**

Output lands in `docs/architecture/c4/`:

| File | What |
|---|---|
| `c4-model.json` | the single source of truth (edit it, then regenerate) |
| `index.html` | click-through explorer; open from disk, no server, no internet |
| `diagrams.md` | Mermaid C4 diagrams that render on GitHub |
| `workspace.dsl` | Structurizr DSL (on request) |

If `python3` is not found on your machine, tell Claude which command runs Python 3 (for example `python`) and it will use that.

## What you get

**The map.** Click a box to go one level deeper; `ⓘ` shows details and `file:line` evidence (opens in VS Code); `Esc` goes up; `/` searches; select a box to focus its neighbours; "highlight assumptions" shows what was guessed rather than seen; pan, zoom, export SVG/PNG, light and dark. Views are deep-linkable (`index.html#/api`). The header says when the analysis ran and which git commit it covered.

**The checks.** Each one is a script that adds findings to the model; the viewer's **Findings** panel can filter them by section, severity and text:

| Section | What it looks for |
|---|---|
| Duplicates & mechanisms | copied files and folders, near-duplicate functions, similar names, several ways of doing the same job (for example three auth systems) |
| Database | tables, columns and policies replayed from SQL migrations or Alembic (Python) migrations: row-level security off, open policies, tables the code uses that no migration creates, tables nothing uses |
| Dependencies | declared but never imported, imported but not declared, two libraries for one job, version drift |
| Circular | files that import each other in a loop, components that call each other in a loop |
| History | most-changed files, files patched again and again (from git) |
| Security | hardcoded secrets (never echoed), committed env files, routes with no visible auth check, secrets that fall back to a hardcoded value when the environment variable is missing, SQL built from strings, dangerous calls, TLS off, unverified JWTs, open CORS |
| Performance | calls inside loops, queries that read a whole table, foreign keys with no index, blocking calls, heavy imports, effects that run on every render |
| Quality | long functions, huge files, components no test mentions, and an A to F grade per component with the reasons |

The **Map completeness** button lists where the map itself is thin (evidence on a folder, guesses, unconnected boxes) so you know which boxes to trust less.

## Read this before you trust it

- The checks are **pattern-based leads, not verdicts**. A "duplicate" may be deliberate; "no visible auth check" may be handled somewhere the scan cannot see; the security scan is not a penetration test.
- The boxes (systems, containers, components) are written by Claude from reading the code. Each has `file:line` evidence or is marked as an assumption, and a validator enforces that, but check the assumptions.
- Secret values are never copied into the model, only where they are. If the scan reports a real credential, rotate it.
- The model contains file paths and names from your code. Think before publishing one for a private repository.

## Design

- One flat model; every view and export is derived from it, and parent-level arrows are rolled up from child relationships so levels never disagree.
- Every element and relationship has `file:line` evidence or an explicit `assumption`; the validator enforces it, plus verb-phrase relationships, correct parent levels and technology on containers and components.
- Python 3 standard library only.

## Development

```
python3 -I -m unittest discover -s tests -v
python3 -I skills/c4-explorer/scripts/validate_model.py tests/fixtures/sample-model.json
python3 -I skills/c4-explorer/scripts/build_viewer.py tests/fixtures/sample-model.json -o /tmp/index.html
```

Layout uses elkjs (layered, orthogonal edge routing), inlined into each `index.html` (~1.6 MB); `--no-elk` builds a small file with a simpler fallback layout. elkjs is EPL-2.0, see `THIRD_PARTY_NOTICES.md`.

Known limits: the database layer reads `.sql` files and Alembic migrations only (not Django or Rails migrations or ORM models), and it does not link application code to tables when queries go through an ORM; Mermaid's C4 syntax is experimental upstream; code-level elements are skipped in the Structurizr export; edge labels sit near, not on, their arrows in dense views; every check is a scan for known patterns.

See `ATTRIBUTION.md` and `THIRD_PARTY_NOTICES.md` for the projects whose ideas informed the skill. MIT licensed.
