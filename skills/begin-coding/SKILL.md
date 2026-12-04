---
name: begin-coding
description: select the right issue to work on, create a branch, write tests first, and implement the solution
disable-model-invocation: true
---

Run the **Begin Coding** workout. The workout is `workout.yaml` in this skill folder; read it in full and follow it state by state, starting at `initial_state`. Follow its `workout_execution_instructions`.

**Requirements:** A git repo with a GitHub remote, `gh` installed and signed in (`gh auth login`), and at least one open GitHub issue to work on.

**How to read the workout file.** It was written for a larger system, so a few operation types need explaining:
- `bash_command`: run the command. `store_as` names what you remember from the result; `required: false` means carry on if it fails.
- `read_file`: read the file at `path`, relative to this skill folder, and keep its contents under `store_as`.
- `set_value`: keep the given text under `store_as`.
- `prompt_execution`: do what the `instruction` (or the stored `prompt_source` text) says, in the conversation with the participant.
- `task`: do it with a sub-agent if one is available, otherwise do it yourself.
- `file_write`: write the file.
- `retention_policy`, `store_as`, `required`, `on_error`: bookkeeping. Remember the values for later states; you don't need to persist them anywhere.
- `user_context`: what to ask the participant for, what you give them, and the question to confirm with before moving to `on_success`.
- Paths such as `reports/` and `specs/` are relative to the current project folder.
- There is no server, telemetry or progress tracking. If a step refers to anything like that, skip it.
- Do not ask the participant to run anything beyond what the workout lists.
