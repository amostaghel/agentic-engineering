# Mode: update (refresh an existing model after the code changed)

Goal: keep `docs/architecture/c4/c4-model.json` truthful with the smallest possible diff.

## Steps

1. Read the current model. Run `scripts/validate_model.py` and note existing errors.
2. Find what changed: `git log --since` / `git diff <last model commit>..HEAD --stat` (the commit that last touched the model), or ask the user what changed.
3. For every `evidence` entry, check the file still exists and the line still shows the claim. Fix moved lines, remove dead evidence, and downgrade to `assumption: true` anything you can no longer prove.
4. Look for **new** runtime pieces, external systems and relationships in the changed area only (use the discovery list in `mode-document-code.md`).
5. Look for **removed** pieces: delete the element and every relationship that references it.
6. Keep ids stable. Rename `name` freely; change an `id` only if the element is genuinely a different thing.
7. Show the user a change list (added / changed / removed / now-unproven) and ask before writing.
8. Write, validate, regenerate outputs (workflow steps 4-6), and summarise the diff.

Never rewrite the whole model from scratch in this mode.
