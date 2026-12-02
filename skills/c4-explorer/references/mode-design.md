# Mode: design (model a system that does not exist yet)

Goal: a shared, reviewable C4 model of the intended architecture. Everything is intent, so **every element is `assumption: true`** (status `inferred`) with a `description` that says why it exists.

## Interview (max 5 questions per batch)

Batch 1, the context:
1. What problem does the system solve and for whom (who are the people)?
2. What existing systems must it talk to (auth, payments, data sources, internal tools)?
3. What are the 3-5 main things users will do?
4. Hard constraints: cloud/runtime, language, compliance, team size, budget.
5. What is the riskiest or least-understood part?

Batch 2, the containers: propose a first cut (web/mobile client, API, worker, datastores, queues) and ask the user to correct it. Prefer fewer containers; justify each by a different runtime or scaling/ownership reason.

Batch 3 (optional), components for the riskiest container only.

## Rules

- Offer 2 options when a decision is genuinely open (e.g. monolith vs split worker), with one line on the trade-off, and let the user choose. Record the decision in the element `description`.
- Use technology the user named. If they did not, write `TBD` in `technology`, never guess a favourite.
- Relationships still need verb phrases and a protocol (or `TBD`).
- At the end, list the open decisions as questions for the user.

Then follow steps 3-6 of the workflow in `SKILL.md`. In the summary, say the model is a design, not a record of code, and suggest running `update` mode once code exists.
