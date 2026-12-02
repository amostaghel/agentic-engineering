---
name: c4-explorer
description: Build an interactive, click-through C4 architecture model of a codebase (system context → containers → components → code) from one evidence-backed JSON model. Use when the user wants architecture diagrams, a C4 model, a system map, onboarding docs for a repo, to understand or document how a codebase fits together, to design a new system in C4 terms, or to review/update an existing C4 model. Produces an offline HTML explorer plus Mermaid and Structurizr exports.
---

# C4 Explorer

You build **one** C4 model, `c4-model.json`, and generate every view from it. The user then explores the levels by clicking through an offline HTML viewer. Mermaid and Structurizr DSL are exports of the same model, never hand-written separately.

Scripts live in `scripts/` beside this file (use this skill's base directory path). They need only Python 3 (standard library). Use whichever of `python3`, `python` or `py -3` exists (Windows often has only `python` or `py`); if none does, tell the user to install Python 3 and stop. The commands below are written with `python3`.

## Output (in the user's repo)

```
docs/architecture/c4/
  c4-model.json     source of truth (edit this, then regenerate)
  index.html        click-through explorer, opens offline from disk
  diagrams.md       Mermaid C4, renders on GitHub / VS Code
  workspace.dsl     Structurizr DSL (only when asked, or when Docker is available)
```

## Step 1: pick a mode

| The user… | Mode | Read |
|---|---|---|
| has a codebase and wants it mapped / documented | document-code | `references/mode-document-code.md` |
| is planning a system that doesn't exist yet | design | `references/mode-design.md` |
| wants an existing model or diagram critiqued | review | `references/mode-review.md` |
| changed the code or wants the model refreshed | update | `references/mode-update.md` |

If unclear, ask one question. Read only the mode file you need.

## Step 2: always apply these rules

Read `references/notation-rules.md` and `references/evidence-rules.md` before writing any model. In short:

1. **Level discipline.** Context = people + systems. Containers = separately deployable/runnable units (a web app, an API, a database, a worker), *not* Docker containers and *not* folders or libraries. Components = major structural building blocks inside one container. Code = the exported functions, classes and routes of each component, found with `scripts/scan_symbols.py` (6-20 per component); **always add them in document-code mode**, otherwise the viewer cannot open the component and the diagram stays shallow.
2. **One element, one level.** Never repeat an element at two levels; nest it with `parent`.
3. **Every relationship is a sentence with a mechanism.** `"Reads loan rows from"` + `"SQL/TCP"`. Bare "Uses", "Calls", "Reads" are rejected by the validator.
4. **Evidence or assumption.** Every element and relationship has `evidence: [{file, line}]` you actually opened, or `assumption: true`. Never invent actors, systems or technologies. People are usually assumptions.
5. **Ownership decides internal vs external.** If we own or deploy its code/schema it is inside; if we just call it, it is an external *system* (`external: true`). People are never marked external: leave `external` off for every person.
6. **Containment is not a relationship.** Do not draw arrows between a parent and its own children.

## Step 3: workflow (all modes)

1. **Gather** facts (mode file explains how). Keep a scratch list: element, evidence, observed/inferred.
2. **Show your findings first**, in chat: the proposed systems, containers and the main flows, plus what you are unsure about. Ask **at most 5 questions** per batch. **Do not write files until the user approves** or says to proceed.
3. **Write** `docs/architecture/c4/c4-model.json` (for the code level, run `scripts/scan_symbols.py` first; see `references/mode-document-code.md` step 6) (schema: `references/model-schema.md`; worked example: `references/examples/bookshelf.json`).
4. **Validate and fix:** `python3 -I scripts/validate_model.py docs/architecture/c4/c4-model.json`. Fix every ERROR and re-run until clean (stop after 4 rounds and tell the user what is still failing). Treat WARNs as a to-do list.
5. **Generate:**
   - `python3 -I scripts/build_viewer.py docs/architecture/c4/c4-model.json -o docs/architecture/c4/index.html --root "$PWD"`
   - `python3 -I scripts/export_mermaid.py docs/architecture/c4/c4-model.json -o docs/architecture/c4/diagrams.md`
   - Only if asked: `python3 -I scripts/export_structurizr.py docs/architecture/c4/c4-model.json -o docs/architecture/c4/workspace.dsl`
6. **Hand over:** tell the user to run `open docs/architecture/c4/index.html` (macOS) or open it in a browser, and how to use it: click a box to go one level deeper, `ⓘ` for details, `Esc` to go up, `/` to search. Then summarise in ≤8 lines: what the system is, the containers, and **every assumption** you made.

## Sizing

- Context ≤ ~10 elements, container view ≤ ~12, component view ≤ ~15. If a level is bigger, group, or split by container.
- Do not model every file. A 40-file repo may need only 4 containers and 6 components, but each component still gets a real code level (scan, don't guess). Never skip it in document-code mode: it is what makes components clickable and the model comprehensive.
- For repos with more than about 50 files, hand the discovery scan to an Explore subagent and ask it to return facts with `file:line`, not prose.

## Things that go wrong

- Treating folders, npm packages or classes as containers.
- Listing every library as a component.
- Inventing a message broker, cache or user type because the architecture "usually" has one.
- Describing technology you never saw in a file.
- Editing `index.html`, `diagrams.md` or `workspace.dsl` by hand. Edit the JSON and regenerate.
