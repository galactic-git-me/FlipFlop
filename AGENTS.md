# Workspace map

Read the router for the area involved before opening implementation files. Keep exploration scoped to that area; follow deeper references only when the task requires them.

- `docs/routers/product-router.md` — requirements, product decisions, plans, and design language.
- `docs/routers/engineering-router.md` — frontend, backend, admin, and application implementation.
- `docs/routers/data-router.md` — databases, migrations, catalogue exports, and data-processing code.
- `docs/routers/operations-router.md` — local startup, Docker, deployment, monitoring, and maintenance.
- `docs/routers/integrations-router.md` — eBay, Amazon, sourcing, cross-listing, OAuth, and external services.

Completion criterion: the relevant router has been read and only the files it points to are opened for the current task.

## FlipFlop Git and DEV delivery

- The canonical FlipFlop checkout is `D:\CodexWorktrees\FlipFlop-dev` on branch `dev`. Keep new task work under `D:\CodexWorktrees`; do not create new FlipFlop checkouts under `C:\Users\mclar\CODING`.
- For a code task, preserve pre-existing changes and commit only files changed for that task. Run the relevant checks, push the task branch, and open or update one pull request targeting `dev`.
- Queue DEV auto-merge with `gh pr merge <number> --auto --merge` once the PR is open and CI has started. This uses the authenticated local GitHub CLI; the Actions auto-queue workflow currently has no merge token configured. GitHub will merge only after required checks pass.
- After merge, verify the exact merged SHA passed DEV deployment. Return the working checkout to `dev` and remove a completed task worktree only when it is clean. Never combine unrelated worktrees into one PR.
- Keep production promotion within the existing explicit release policy; a DEV task does not authorize an unrequested LIVE change.
