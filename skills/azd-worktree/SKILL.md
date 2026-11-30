---
name: azd-worktree
description: Use before running Azure Developer CLI (azd) from a linked Git worktree to share .azure environment state with the main checkout.
---

# Shared azd environments for Git worktrees

azd stores environments in `.azure` next to `azure.yaml`. Because `.azure` is
usually gitignored, a new worktree has none. azd 1.37.3 and later reject a
`.azure` directory, or an environment directory inside it, that is a symbolic
link, so a worktree cannot link to the main checkout's `.azure`. Hard links do
not work either, because azd replaces `.env` when saving it.

Instead, the `az-azd` wrapper keeps a real `.azure` in the worktree and syncs
it with `<main-checkout>/.azure` around each `azd`, `shell`, and `exec`
invocation. See the "Git worktrees" section of the `az-azd` skill.

## Workflow

1. Run every azd command from a linked worktree through the `az-azd` wrapper,
   with `--cwd` set to the worktree's azd project directory. Do not run raw
   `azd` in a worktree.
2. If `<worktree>/.azure` is a symbolic link left by an earlier version of this
   skill, remove only the link, not its target, before using azd.
3. If the wrapper reports a conflict, run `worktree-sync status`, inspect both
   copies of the environment, and ask the user which one should win before
   running `worktree-sync push --force` or `worktree-sync pull --force`.

## Notes

- Environments created in a worktree are copied to the main checkout so other
  worktrees can use them. The main checkout's default environment is not
  changed.
- Use `--no-worktree-sync` when a worktree must keep an environment private,
  such as one for a different tenant.
- Native worktree support in azd is proposed in
  [Azure/azure-dev#8841](https://github.com/Azure/azure-dev/issues/8841).
  Prefer it over this sync once it ships.
