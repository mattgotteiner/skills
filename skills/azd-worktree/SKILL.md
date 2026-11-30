---
name: azd-worktree
description: Use when running Azure Developer CLI (azd) from a linked Git worktree to share .azure environment state with the main checkout.
---

# Shared azd environments for Git worktrees

azd stores environments in `.azure` next to `azure.yaml`. Because `.azure` is
usually gitignored, a new worktree has none. azd 1.37.3 and later reject a
`.azure` directory, or an environment directory inside it, that is a symbolic
link, so a worktree cannot link to the main checkout's `.azure`. Hard links do
not work either, because azd replaces `.env` when saving it.

Instead, the adjacent `azd-worktree-sync.py` script keeps a real `.azure` in the
worktree and copies environments to and from `<main-checkout>/.azure`.

## Workflow

Locate `azd-worktree-sync.py` beside the loaded `SKILL.md` and run it with
Python 3.10+ (`python` on Windows). Pass the worktree's azd project directory,
the directory containing `azure.yaml`, as `--cwd`.

1. Before every azd command in the worktree, pull:

   ```shell
   python3 /path/to/azd-worktree/azd-worktree-sync.py pull --cwd /path/to/worktree
   ```

2. Run the azd command, through the `az-azd` skill when it is available.
3. After every azd command, even one that failed, push:

   ```shell
   python3 /path/to/azd-worktree/azd-worktree-sync.py push --cwd /path/to/worktree
   ```

Skip both steps when the user wants a worktree's environments kept private,
such as one for a different tenant.

If `<worktree>/.azure` is a symbolic link left by an earlier version of this
skill, remove only the link, not its target, before pulling.

## Behavior

- `pull` copies environments from the main checkout into the worktree. When the
  worktree has no `.azure` yet, it also copies `config.json`; afterward each
  worktree keeps its own default environment.
- `push` copies environments changed in the worktree back to the main checkout,
  including newly created ones. It never changes the main `config.json`.
- `status` lists each environment as in sync, changed on one side, or in
  conflict.
- The last-synced hash of each environment is stored in the worktree's private
  Git directory (`azd-worktree-sync.json`). If an environment changed in both
  places, `pull` and `push` keep both copies and print a warning.
- Deleting an environment in a worktree does not delete it from the main
  checkout.
- In the main checkout or outside a Git repository, the script does nothing.

## Conflicts

When the script reports a conflict, run `status`, inspect both copies of the
environment, and ask the user which should win. Then run `push --force` to keep
the worktree copy or `pull --force` to keep the main checkout's copy.

## Scope

This skill only syncs `.azure` environment state. It does not authenticate,
select tenants or subscriptions, create environments, provision resources, or
deploy applications. Use the `az-azd` skill for those operations.

Native worktree support in azd is proposed in
[Azure/azure-dev#8841](https://github.com/Azure/azure-dev/issues/8841). Prefer it
over this script once it ships.
