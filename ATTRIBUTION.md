# Attribution

C4 Explorer is an original implementation. The skill's guidance borrows *ideas* (not code) from these MIT-licensed projects, which we reviewed in December 2026:

- **cheriftj/c4-model-skill**: mode router, references loaded on demand, question batches, approve-before-write, Assumptions discipline.
- **lmammino/c4-codebase-architecture-skill**: Observed vs Inferred labelling, per-repo-shape heuristics.
- **microsoft/hve-core** (`c4-architecture` skill, MIT / CC-BY-4.0): evidence rules (ownership decides internal vs external; same container ≠ relationship; ask when docs and code disagree).
- **jrjsmrtn/c4-skills**: notation rules and named anti-patterns (no bare "Uses", SPA = two containers, missing middle, code structure mirror).
- **ythalorossy/architecture-skills**: evidence on every element (`file:line` or assumption) and scripts-do-the-deterministic-part.

The four workflows (`skills/ideation`, `begin-coding`, `review-my-code`, `finish-coding`) are adapted from the Sherpa-B workouts by Aggregate Intellect, published here with their permission. Telemetry, server calls and cohort steps were removed so they run standalone.

Further reading: Simon Brown, *c4model.com*; Structurizr AI/MCP docs (docs.structurizr.com/ai); LikeC4 agent skills (github.com/likec4/likec4).

C4 model © Simon Brown, CC BY 4.0.
