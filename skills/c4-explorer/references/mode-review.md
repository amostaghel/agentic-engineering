# Mode: review (critique an existing C4 model or diagram)

Input can be a `c4-model.json`, a Structurizr DSL file, a Mermaid/PlantUML diagram, an image, or prose. Do **not** change anything; produce findings.

## Steps

1. If it is a `c4-model.json`, run `scripts/validate_model.py` first and include its output.
2. Check each level against `notation-rules.md`:
   - Right level? (containers that are really libraries or folders; components that are really files)
   - Count: too many elements per view?
   - Relationships: verb + mechanism, direction = initiator, no bidirectional arrows, no parent/child arrows.
   - Missing middle, code-structure mirror, layers-as-containers.
   - Technology present where required and absent where not (Level 1).
3. Check evidence (if a codebase is available): spot-check 5-8 claims against the code. List any that are wrong or unsupported.
4. Check usefulness: could a new developer answer "what talks to what, and where do I look?" from the diagrams alone?

## Output

A short report:

- **Verdict** (one line).
- **Must fix** (wrong or misleading), **Should fix**, **Nice to have**, each item `location: problem → suggested fix`.
- **What is good** (1-3 lines).

Offer to apply the fixes in `update` mode. Do not apply them unasked.
