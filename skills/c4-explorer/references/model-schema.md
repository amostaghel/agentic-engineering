# c4-model.json schema

Machine-readable version: `schema/c4-model.schema.json` in the plugin repo. Validate with `scripts/validate_model.py`.

```json
{
  "version": "1",
  "name": "Bookshelf",
  "description": "One-sentence purpose of the system in scope.",
  "elements": [ ... ],
  "relationships": [ ... ]
}
```

The model is **flat**: nesting is expressed with `parent`, so every element has a stable `id` and any view can be derived.

## Element

| Field | Required | Notes |
|---|---|---|
| `id` | yes | `^[a-z][a-z0-9_]*$`, unique. Short and readable: `api`, `loan_svc`. |
| `type` | yes | `person` · `system` · `container` · `component` · `code` |
| `parent` | for container/component/code | container→system, component→container, code→component. Persons and systems have none. |
| `name` | yes | Noun phrase. |
| `description` | recommended | One sentence about responsibility. |
| `technology` | container, component | `Node.js / Express`, `PostgreSQL`. |
| `external` | no | `true` only for **systems** we do not own. Never set it on people. |
| `shape` | no | `box` (default) · `person` · `database` · `queue` · `webapp` · `mobile` |
| `status` | recommended | `observed` or `inferred` |
| `assumption` | no | `true` when there is no direct evidence. |
| `evidence` | unless assumption | `[{ "file": "api/src/server.ts", "line": 12, "note": "…" }]` |
| `tags` | no | Free labels. Generated code elements carry `generated`. |
| `files`, `files_exclude` | components | Globs (relative to the repo root) of the source files the component owns; read by `generate_code_level.py`. |
| `group` | generated code | The file a code element lives in; the viewer draws one frame per file. |
| `exported` | generated code | Whether the symbol is exported/public. |

## Relationship

| Field | Required | Notes |
|---|---|---|
| `from`, `to` | yes | Element ids. `from` initiates. Prefer leaf elements; parents are rolled up automatically. |
| `description` | yes | Verb phrase; never bare "Uses". |
| `technology` | recommended | Protocol/mechanism. |
| `status`, `assumption`, `evidence` | same rules as elements | |

## How the views are derived

- **Context** (no focus): every top-level element; relationships are rolled up to the owning person/system.
- **Container view** of system S: S's containers inside a boundary, plus the people/systems they touch.
- **Component view** of container C: C's components, plus sibling containers, systems and people they touch.
- **Code view** of component K: K's code elements, plus the other components, containers and systems they touch.
- Only relationships that touch the element being opened are drawn; unrelated edges are omitted.
- If several lower-level relationships collapse into one arrow, the viewer shows the first description plus "(+N more)" and lists all in a tooltip.

## Code-level elements

Optional. Use `code` elements for a handful of functions/classes/files worth naming, with `evidence` pointing to the exact line. Structurizr has no code level, so they are skipped in `workspace.dsl` (noted in a comment); Mermaid shows them as components.

The generator also writes a top-level `coverage` object (`files_total`, `files_assigned`, `percent`, `code_elements`, `unassigned_by_folder`).

A complete example: `examples/bookshelf.json`.

Generated call relationships (from `find_calls.py`) carry `generated: true`, `confidence` (`high`|`medium`) and `count` (call sites). Code elements may carry the tags `unreferenced` or `tests_only`; they are candidates to check, not proof (entry points and public APIs look the same).

## analysis (written by the scripts, do not edit by hand)
`analysis.at` is when the analysis last ran (ISO-8601 with UTC offset); `analysis.layers.<script>.at` is when each step ran; `analysis.commit` / `analysis.dirty` say which git commit was analysed and whether uncommitted changes were included. The viewer shows this in the header so readers know how fresh the map is.
