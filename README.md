# C4 Explorer

A Claude Code skill that maps a codebase into **one** evidence-backed C4 model and lets you **click through every level** (system context → containers → components → code) in an offline HTML viewer.

```
/plugin marketplace add <path-or-url-to-this-repo>
/plugin install c4-explorer
```

Then in any repo: *"Map this codebase with C4"*. Output lands in `docs/architecture/c4/`:

| File | What |
|---|---|
| `c4-model.json` | the single source of truth (edit it, then regenerate) |
| `index.html` | click-through explorer; open from disk, no server, no internet |
| `diagrams.md` | Mermaid C4 diagrams that render on GitHub |
| `workspace.dsl` | Structurizr DSL (on request) |

## Viewer

Click a box to go one level deeper · `ⓘ` details + `file:line` evidence (opens in VS Code) · breadcrumb and `Esc` to go up · `/` search · select a box to focus its neighbours · "highlight assumptions" · pan/zoom · export SVG/PNG · light/dark. Views are deep-linkable (`index.html#/api`).

## Design

- One flat model; every view and export is derived from it, and parent-level arrows are rolled up from child relationships so levels never disagree.
- Every element and relationship has `file:line` evidence or an explicit `assumption`; the validator enforces it, plus verb-phrase relationships, correct parent levels and technology on containers/components.
- Python 3 standard library only. No Docker, Java or npm.

## Development

```
python3 -I -m unittest discover -s tests -v
python3 -I skills/c4-explorer/scripts/validate_model.py tests/fixtures/sample-model.json
python3 -I skills/c4-explorer/scripts/build_viewer.py tests/fixtures/sample-model.json -o /tmp/index.html
```

Layout uses elkjs (layered, orthogonal edge routing), inlined into each `index.html` (~1.6 MB); `--no-elk` builds a small file with a simpler fallback layout. elkjs is EPL-2.0, see `THIRD_PARTY_NOTICES.md`.

Known limits: Mermaid's C4 syntax is experimental upstream; code-level elements are skipped in the Structurizr export; edge labels sit near, not on, their arrows in dense views.

See `ATTRIBUTION.md` and `THIRD_PARTY_NOTICES.md` for the projects whose ideas informed the skill.
