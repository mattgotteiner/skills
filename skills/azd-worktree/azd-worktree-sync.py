#!/usr/bin/env python3
"""
Sync Azure Developer CLI (azd) environments between a linked Git worktree and the main checkout.

azd rejects symlinked .azure directories, so each worktree keeps a real .azure that is copied
from the main checkout before azd runs (pull) and copied back after azd changes it (push).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WorktreeAzure:
    worktree_azure: Path
    main_azure: Path
    state_file: Path


SYNC_STATE_FILE_NAME = "azd-worktree-sync.json"


def git_output(cwd: Path, *arguments: str) -> str | None:
    try:
        completed = subprocess.run(["git", *arguments], cwd=cwd, check=False, capture_output=True, text=True)
    except FileNotFoundError:
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def find_worktree_azure(cwd: Path) -> WorktreeAzure | None:
    """Return the worktree and main-checkout .azure paths when cwd is in a linked Git worktree."""
    toplevel = git_output(cwd, "rev-parse", "--show-toplevel")
    git_dir = git_output(cwd, "rev-parse", "--path-format=absolute", "--git-dir")
    common_dir = git_output(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not toplevel or not git_dir or not common_dir:
        return None
    if Path(git_dir).resolve() == Path(common_dir).resolve():
        return None
    worktree_list = git_output(cwd, "worktree", "list", "--porcelain") or ""
    main_root_line = next((line for line in worktree_list.splitlines() if line.startswith("worktree ")), None)
    if main_root_line is None:
        return None
    main_root = Path(main_root_line[len("worktree ") :]).resolve()
    worktree_root = Path(toplevel).resolve()
    if main_root == worktree_root:
        return None

    # azd keeps .azure next to azure.yaml, which may be in a subdirectory of the repo.
    project_dir = cwd.resolve()
    while not (project_dir / "azure.yaml").exists() and not (project_dir / "azure.yml").exists():
        if project_dir == worktree_root or project_dir.parent == project_dir:
            return None
        project_dir = project_dir.parent
    relative_project = project_dir.relative_to(worktree_root)
    return WorktreeAzure(
        worktree_azure=project_dir / ".azure",
        main_azure=main_root / relative_project / ".azure",
        state_file=Path(git_dir) / SYNC_STATE_FILE_NAME,
    )


def hash_environment(directory: Path) -> str | None:
    if not directory.is_dir():
        return None
    digest = hashlib.sha256()
    for path in sorted(p for p in directory.rglob("*") if p.is_file() and not p.name.endswith(".lock")):
        digest.update(path.relative_to(directory).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def environment_names(azure_dir: Path) -> set[str]:
    if not azure_dir.is_dir():
        return set()
    return {p.name for p in azure_dir.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")}


def replace_environment(source: Path, destination: Path) -> None:
    """Copy an environment directory as real files, swapping it into place to avoid partial copies."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    shutil.copytree(source, temporary, ignore=shutil.ignore_patterns("*.lock"))
    backup = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.old")
    if destination.exists():
        destination.rename(backup)
    temporary.rename(destination)
    shutil.rmtree(backup, ignore_errors=True)


def load_sync_state(state_file: Path) -> dict[str, str]:
    try:
        return json.loads(state_file.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_sync_state(state_file: Path, state: dict[str, str]) -> None:
    state_file.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


def check_no_symlinked_azure(wt: WorktreeAzure) -> bool:
    if wt.worktree_azure.is_symlink():
        print(
            f"{wt.worktree_azure} is a symbolic link, which azd rejects. Remove the link (not its target) "
            "so the worktree can use a synced local copy.",
            file=sys.stderr,
        )
        return False
    return True


def worktree_pull(wt: WorktreeAzure) -> None:
    """Copy environments from the main checkout into the worktree unless the worktree has unpushed changes."""
    if not check_no_symlinked_azure(wt):
        return
    if not wt.main_azure.is_dir():
        return
    state = load_sync_state(wt.state_file)
    if not wt.worktree_azure.exists():
        wt.worktree_azure.mkdir(parents=True)
        main_config = wt.main_azure / "config.json"
        if main_config.is_file():
            shutil.copy2(main_config, wt.worktree_azure / "config.json")
    for name in sorted(environment_names(wt.main_azure)):
        main_hash = hash_environment(wt.main_azure / name)
        local_hash = hash_environment(wt.worktree_azure / name)
        base_hash = state.get(name)
        if main_hash == local_hash:
            state[name] = main_hash
        elif local_hash is None or local_hash == base_hash:
            replace_environment(wt.main_azure / name, wt.worktree_azure / name)
            state[name] = main_hash
            print(f"azd-worktree: pulled azd environment '{name}' from {wt.main_azure}", file=sys.stderr)
        elif main_hash != base_hash:
            print(
                f"azd-worktree: azd environment '{name}' changed in both this worktree and {wt.main_azure}; "
                "keeping the worktree copy. Resolve with 'pull --force' or 'push --force'.",
                file=sys.stderr,
            )
    save_sync_state(wt.state_file, state)


def worktree_push(wt: WorktreeAzure, force: bool = False) -> None:
    """Copy changed worktree environments back to the main checkout unless the main copy changed meanwhile."""
    if not check_no_symlinked_azure(wt):
        return
    state = load_sync_state(wt.state_file)
    for name in sorted(environment_names(wt.worktree_azure)):
        local_hash = hash_environment(wt.worktree_azure / name)
        main_hash = hash_environment(wt.main_azure / name)
        base_hash = state.get(name)
        if local_hash == main_hash:
            state[name] = local_hash
        elif force or main_hash is None or main_hash == base_hash:
            replace_environment(wt.worktree_azure / name, wt.main_azure / name)
            state[name] = local_hash
            print(f"azd-worktree: pushed azd environment '{name}' to {wt.main_azure}", file=sys.stderr)
        else:
            print(
                f"azd-worktree: azd environment '{name}' in {wt.main_azure} changed since this worktree last synced; "
                "not overwriting it. Use 'push --force' to overwrite or 'pull --force' to discard local changes.",
                file=sys.stderr,
            )
    save_sync_state(wt.state_file, state)


def worktree_force_pull(wt: WorktreeAzure) -> None:
    if not check_no_symlinked_azure(wt):
        return
    state = load_sync_state(wt.state_file)
    for name in sorted(environment_names(wt.main_azure)):
        replace_environment(wt.main_azure / name, wt.worktree_azure / name)
        state[name] = hash_environment(wt.main_azure / name)
        print(f"azd-worktree: pulled azd environment '{name}' from {wt.main_azure}", file=sys.stderr)
    save_sync_state(wt.state_file, state)


def worktree_status(wt: WorktreeAzure) -> None:
    state = load_sync_state(wt.state_file)
    print(f"worktree .azure: {wt.worktree_azure}")
    print(f"main .azure:     {wt.main_azure}")
    for name in sorted(environment_names(wt.worktree_azure) | environment_names(wt.main_azure)):
        local_hash = hash_environment(wt.worktree_azure / name)
        main_hash = hash_environment(wt.main_azure / name)
        base_hash = state.get(name)
        if local_hash == main_hash:
            status = "in sync"
        elif main_hash is None:
            status = "only in worktree (will push)"
        elif local_hash is None:
            status = "only in main (will pull)"
        elif local_hash == base_hash:
            status = "main changed (will pull)"
        elif main_hash == base_hash:
            status = "worktree changed (will push)"
        else:
            status = "conflict: changed in both"
        print(f"  {name}: {status}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("action", choices=("status", "pull", "push"), help="Show sync state, copy from main, or copy to main.")
    parser.add_argument("--cwd", type=Path, default=Path.cwd(), help="azd project directory inside the worktree.")
    parser.add_argument("--force", action="store_true", help="Overwrite the destination even if both copies changed.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    wt = find_worktree_azure(args.cwd.resolve())
    if wt is None:
        print(f"{args.cwd} is not inside an azd project in a linked Git worktree; nothing to sync.")
        return 0
    if args.action == "status":
        worktree_status(wt)
        return 0
    if not check_no_symlinked_azure(wt):
        return 1
    if args.action == "pull":
        worktree_force_pull(wt) if args.force else worktree_pull(wt)
    else:
        worktree_push(wt, force=args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
