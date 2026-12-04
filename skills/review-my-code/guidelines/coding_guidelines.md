# Coding Guidelines

General conventions to check a change against. If the project has its own style guide or lint rules, those win.

## Keep it simple
- Fewest lines that do the job; no over-engineering.
- Straightforward over clever; clarity over micro-optimisation.

## DRY
- Reuse existing utilities, libraries and framework components before writing new ones.
- Extract repeated logic into one function; repeated UI markup into one component.

## Structure
- One responsibility per file; related code together; consistent naming.

## Comments
- Prefer clear names over comments. Comment the non-obvious "why", not the "what".
- Never delete a comment unless its code goes; update comments you make stale.

## Errors: fail loud
- Prefer explicit errors over silent fallbacks or invented defaults.
- Don't swallow errors: log and propagate. Throw when required config is missing rather than guessing.

## Input validation
- Validate types, shape and ids early, before side effects. Keep validation consistent across layers.

## Security basics
- No secrets in code or logs. Parameterise queries. Escape output. Check authorisation on every protected route.
