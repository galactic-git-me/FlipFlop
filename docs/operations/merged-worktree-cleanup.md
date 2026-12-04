# Merged branch worktree cleanup

The `Clean up merged branch worktree` workflow runs when a pull request is merged into `dev` or `main`. It runs on the Windows self-hosted GitHub Actions runner that owns the local FlipFlop worktrees; GitHub-hosted runners cannot access them.

## Runner configuration

- Register a repository-scoped Windows runner with the label `flipflop-coding-cleanup`.
- Set the repository Actions variable `FLIPFLOP_CLEANUP_REPO` to the shared Git checkout that registers the worktrees. On this PC use `D:\CodexWorktrees\FlipFlop-dev`.
- Keep `FLIPFLOP_WORKTREE_REPO` separate: it selects the existing DEV deployment checkout/runtime and must not be changed as part of worktree cleanup configuration.
- Run the runner under the Windows account that owns the checkout and worktrees. On this PC it is registered as `flipflop-coding-cleanup-prometheus` under `PROMETHEUS\mclar`, installed at `C:\Users\mclar\actions-runner`, and started by the `FlipFlop GitHub Cleanup Runner` logon task.
- The runner is available while `PROMETHEUS\mclar` is signed in. This setup uses a user-level logon task, not a Windows service.

This runner executes repository workflow code on the local machine. Keep it repository-scoped, use GitHub's runner service account with access only to the required checkout, and do not enable it for workflows triggered by untrusted fork pull requests.

## Removal safeguards

The cleanup script removes a worktree only when its registered branch and HEAD exactly match the merged PR, it is below the parent of `FLIPFLOP_CLEANUP_REPO` (`D:\CodexWorktrees` on this PC), and Git reports no tracked or untracked changes. It uses `git worktree remove` without `--force`; locked, dirty, ambiguous, moved, or otherwise unremovable worktrees are preserved. It never removes the primary checkout or deletes the remote branch.

Only linked Git worktrees registered with the configured shared checkout are candidates. Independent clones, dated backups, release snapshots, and folders from other projects are not removed by this workflow.
