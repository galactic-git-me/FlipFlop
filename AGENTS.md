# Workspace map

Read the router for the area involved before opening implementation files. Keep exploration scoped to that area; follow deeper references only when the task requires them.

- `docs/routers/product-router.md` — requirements, product decisions, plans, and design language.
- `docs/routers/engineering-router.md` — frontend, backend, admin, and application implementation.
- `docs/routers/data-router.md` — databases, migrations, catalogue exports, and data-processing code.
- `docs/routers/operations-router.md` — local startup, Docker, deployment, monitoring, and maintenance.
- `docs/routers/integrations-router.md` — eBay, Amazon, sourcing, cross-listing, OAuth, and external services.

Completion criterion: the relevant router has been read and only the files it points to are opened for the current task.

## FlipFlop Git, one-task-branch workflow, and DEV delivery

- The canonical FlipFlop checkout is `C:\Users\mclar\CODING\FlipFlop`.
- Use GitHub for source control and PRs. Keep `main` as the only long-lived code branch, with exactly one active task branch and one open task PR at a time. Merge or close the current task PR before creating another task branch. Existing release/promotion PRs continue through their guarded workflow.
- Before creating a task branch, refresh GitHub state and confirm there is no open task PR. Branch from current `main` using `fix/<short-purpose>` or `feat/<short-purpose>`. If a task is already open, continue on that branch; do not make a parallel branch or worktree.
- Use this canonical checkout and one DEV server pair for routine work. Do not create a worktree or second server checkout unless isolation is needed to preserve active work. Stop DEV servers before switching branches, then restart them from this checkout.
- Preserve existing edits and commit only files for the current task. Never sweep unrelated working-tree files into a PR. Push the task branch and open/update its single PR targeting `main`; require checks and never bypass protected branch rules.
- After merge, verify the exact merged SHA passed DEV deployment. Return the canonical checkout to `main` before starting the next task. Remove an exceptional task worktree only after confirming it is clean.
- Preserve existing edits and local worktrees. Save a reviewable local source snapshot under `C:\Users\mclar\CODING\FlipFlop\.snapshots\<timestamp>` before handing off a completed change. Record the source branch/SHA and dirty state in the snapshot manifest. Exclude Git internals, credentials/environment files, dependencies, caches, logs, and runtime state.
- Verify changes with local checks and report what was and was not verified. A local snapshot is a recovery copy, not a DEV or LIVE deployment.
- Do not promote to LIVE without the user's explicit request.
