#!/usr/bin/env python3
"""Composite prep helpers for the issue-pipeline conductor.

Each command replaces a multi-step chain the conductor runs from its shell:
task-prep (task and procedure worktrees, base record, task worktree warm-up),
warm-up (shared hooks hash, dev-environment entry, hooks record),
snapshot (snapshot SHA and tree of a worktree's uncommitted work),
review-prep (snapshot, review worktree, warm-up, snapshot SHA and tree) and
validate-prep (detached validate worktree, warm-up, approved tree).
"""

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import error_text  # noqa: E402
import task_state  # noqa: E402

DEFAULT_ROOT = task_state.DEFAULT_ROOT


class PipelineError(Exception):
    pass


class CommandFailed(Exception):
    def __init__(self, returncode, message):
        super().__init__(message)
        self.returncode = returncode


def run_git(args, cwd=None, env=None, check=True):
    command = ["git", *args]
    process = subprocess.run(
        command,
        cwd=None if cwd is None else str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and process.returncode != 0:
        detail = process.stderr.strip() or process.stdout.strip()
        message = f"{' '.join(command)} failed (exit {process.returncode})"
        if detail:
            message += f": {detail}"
        raise PipelineError(message)
    return process


def state_directory(args, required=True):
    repo = getattr(args, "repo", None)
    task = getattr(args, "task", None)
    if not repo and not task:
        if required:
            raise PipelineError("--repo and --task are required")
        return None
    if not repo or not task:
        raise PipelineError("--repo and --task go together")
    directory = task_state.task_dir(args.root, repo, task)
    task_state.read_events(directory)
    return directory


def hooks_state(worktree):
    """Hash the shared hooks directory's regular files, like the recipe."""
    hooks_dir = Path(
        run_git(
            ["rev-parse", "--path-format=absolute", "--git-path", "hooks"],
            cwd=worktree,
        ).stdout.strip()
    )
    files = {}
    if hooks_dir.is_dir():
        for entry in hooks_dir.iterdir():
            try:
                mode = os.lstat(entry).st_mode
            except OSError:
                continue
            if not stat.S_ISREG(mode):
                continue
            files[entry.name] = hashlib.sha256(entry.read_bytes()).hexdigest()
    return hooks_dir, files


def hook_display(worktree, hooks_dir, name):
    file_path = hooks_dir / name
    try:
        common = Path(
            run_git(
                ["rev-parse", "--path-format=absolute", "--git-common-dir"],
                cwd=worktree,
            ).stdout.strip()
        )
    except PipelineError:
        common = None
    if common is not None and common.name == ".git":
        checkout = common.parent
        try:
            return file_path.resolve().relative_to(checkout.resolve()).as_posix()
        except ValueError:
            pass
    return str(file_path)


def warm_up_worktree(worktree_path, worktree_display, prefix, directory=None):
    if not worktree_path.is_dir():
        raise PipelineError(f"worktree does not exist: {worktree_path}")
    if not prefix.strip():
        raise PipelineError("--prefix must not be empty")
    hooks_dir, before = hooks_state(worktree_path)
    command = f"{prefix} true"
    result = subprocess.run(
        command,
        shell=True,
        cwd=str(worktree_path),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        output = (result.stdout or "") + (result.stderr or "")
        message = f"warm-up command failed (exit {result.returncode}): {command}"
        if output.strip():
            message += "\n" + output.rstrip()
        raise CommandFailed(result.returncode, message)
    _, after = hooks_state(worktree_path)
    names = sorted(
        {
            name
            for name in set(before) | set(after)
            if before.get(name) != after.get(name)
        },
        key=lambda name: name.encode(),
    )
    changed = [hook_display(worktree_path, hooks_dir, name) for name in names]
    outcome = "changed" if changed else "unchanged"
    if directory is not None:
        task_state.append_event(
            directory,
            {
                "event": "hooks",
                "step": "warm-up",
                "worktree": worktree_display,
                "outcome": outcome,
                "changed": changed,
            },
        )
    return {
        "step": "warm-up",
        "worktree": worktree_display,
        "hooks_dir": str(hooks_dir),
        "outcome": outcome,
        "changed": changed,
    }


def resolve_worktree(checkout, value):
    path = Path(value)
    if not path.is_absolute():
        path = checkout / path
    path = path.resolve()
    if not path.is_dir():
        raise PipelineError(f"worktree does not exist: {value}")
    try:
        display = path.relative_to(checkout.resolve()).as_posix()
    except ValueError:
        display = str(path)
    return path, display


def verify_worktree(path, expected_head, label="worktree"):
    toplevel = Path(
        run_git(["rev-parse", "--show-toplevel"], cwd=path).stdout.strip()
    ).resolve()
    if toplevel != path.resolve():
        raise PipelineError(
            f"{label} {path} root is {toplevel}, expected {path.resolve()}"
        )
    head = run_git(["rev-parse", "HEAD"], cwd=path).stdout.strip().lower()
    if head != expected_head.lower():
        raise PipelineError(
            f"{label} {path} HEAD is {head}, expected {expected_head.lower()}"
        )


def snapshot_worktree(worktree):
    """Turn uncommitted work into a commit without moving any ref or index."""
    index_path = Path(
        run_git(
            ["rev-parse", "--path-format=absolute", "--git-path", "index"],
            cwd=worktree,
        ).stdout.strip()
    )
    if not index_path.is_file():
        raise PipelineError(f"worktree index not found: {index_path}")
    with tempfile.TemporaryDirectory(prefix="agent-kit-snapshot-") as temp:
        temp_index = Path(temp) / "index"
        shutil.copy2(index_path, temp_index)
        env = os.environ.copy()
        env["GIT_INDEX_FILE"] = str(temp_index)
        run_git(["add", "-A"], cwd=worktree, env=env)
        tree = run_git(["write-tree"], cwd=worktree, env=env).stdout.strip()
        if not tree:
            raise PipelineError("git write-tree printed no tree")
        snapshot = run_git(
            ["commit-tree", "-p", "HEAD", "-m", "review snapshot", tree],
            cwd=worktree,
            env=env,
        ).stdout.strip()
        if not snapshot:
            raise PipelineError("git commit-tree printed no snapshot SHA")
    return snapshot.lower()


def tree_of(worktree, revision):
    tree = run_git(
        ["rev-parse", f"{revision}^{{tree}}"], cwd=worktree
    ).stdout.strip()
    if not tree:
        raise PipelineError(f"could not resolve tree of {revision}")
    return tree.lower()


def resolve_commit(cwd, value, label="--snapshot"):
    process = run_git(
        ["rev-parse", "--verify", f"{value}^{{commit}}"],
        cwd=cwd,
        check=False,
    )
    if process.returncode != 0:
        detail = process.stderr.strip() or process.stdout.strip()
        raise PipelineError(
            f"{label} {value!r} does not resolve to a commit"
            + (f": {detail}" if detail else "")
        )
    return process.stdout.strip().lower()


def checkout_directory(value):
    checkout = Path(value).resolve()
    if not checkout.is_dir():
        raise PipelineError(f"checkout does not exist: {value}")
    return checkout


def cmd_warm_up(args):
    directory = state_directory(args, required=False)
    worktree_path, display = resolve_worktree(Path.cwd(), args.worktree)
    summary = warm_up_worktree(
        worktree_path, display, args.prefix, directory if directory else None
    )
    print(json.dumps(summary))
    return 0


def cmd_snapshot(args):
    worktree, display = resolve_worktree(Path.cwd(), args.worktree)
    toplevel = Path(
        run_git(["rev-parse", "--show-toplevel"], cwd=worktree).stdout.strip()
    ).resolve()
    if toplevel != worktree:
        raise PipelineError(
            f"worktree {args.worktree} root is {toplevel}, expected {worktree}"
        )
    snapshot = snapshot_worktree(worktree)
    print(
        json.dumps(
            {
                "snapshot": snapshot,
                "tree": tree_of(worktree, snapshot),
                "worktree": display,
            }
        )
    )
    return 0


def cmd_task_prep(args):
    directory = task_state.task_dir(args.root, args.repo, args.task)
    events = task_state.read_events(directory)
    if any(event["event"] == "base" for event in events):
        raise task_state.StateError("base is already recorded for this task")
    if not args.branch.strip():
        raise PipelineError("--branch must not be empty")
    if not args.base_branch.strip():
        raise PipelineError("--base-branch must not be empty")
    if args.base_branch == args.branch:
        raise PipelineError(
            f"--branch {args.branch!r} must differ from --base-branch"
        )
    if not args.base.strip():
        raise PipelineError("--base must not be empty")
    base_sha = task_state.check_sha(args.base_sha, "--base-sha", full=False)
    checkout = checkout_directory(args.checkout)
    resolved = resolve_commit(checkout, args.base, "--base")
    if not resolved.startswith(base_sha.lower()):
        raise PipelineError(
            f"--base-sha {base_sha} does not match --base {args.base!r} "
            f"({resolved})"
        )
    task_rel = f".worktrees/{args.task}"
    procedure_rel = f".worktrees/{args.task}-base"
    task_path = checkout / task_rel
    procedure_path = checkout / procedure_rel
    if task_path.exists():
        raise PipelineError(f"task worktree already exists: {task_path}")
    if procedure_path.exists():
        raise PipelineError(f"procedure worktree already exists: {procedure_path}")
    run_git(
        ["worktree", "add", "-b", args.branch, task_rel, resolved],
        cwd=checkout,
    )
    verify_worktree(task_path, resolved, "task worktree")
    branch = run_git(
        ["symbolic-ref", "--short", "HEAD"], cwd=task_path
    ).stdout.strip()
    if branch != args.branch:
        raise PipelineError(
            f"task worktree branch is {branch!r}, expected {args.branch!r}"
        )
    task_state.append_event(
        directory,
        {"event": "base", "branch": args.base_branch, "sha": base_sha},
    )
    run_git(["worktree", "add", "--detach", procedure_rel, resolved], cwd=checkout)
    verify_worktree(procedure_path, resolved, "procedure worktree")
    hooks = None
    if args.prefix is not None:
        hooks = warm_up_worktree(task_path, task_rel, args.prefix, directory)
    print(
        json.dumps(
            {
                "worktree": task_rel,
                "worktree_abs": str(task_path),
                "procedure_worktree": procedure_rel,
                "procedure_worktree_abs": str(procedure_path),
                "base": {"branch": args.base_branch, "sha": base_sha},
                "hooks": hooks,
            }
        )
    )
    return 0


def cmd_review_prep(args):
    directory = task_state.task_dir(args.root, args.repo, args.task)
    task_state.read_events(directory)
    if args.cycle < 1:
        raise PipelineError("--cycle must be a positive integer")
    checkout = checkout_directory(args.checkout)
    worktree, _ = resolve_worktree(checkout, args.worktree)
    if args.snapshot:
        snapshot = resolve_commit(worktree, args.snapshot)
    else:
        snapshot = snapshot_worktree(worktree)
    tree = tree_of(worktree, snapshot)
    review_rel = f".worktrees/{args.task}-review-{args.cycle}"
    review_path = checkout / review_rel
    run_git(
        ["worktree", "add", "--detach", review_rel, snapshot],
        cwd=checkout,
    )
    verify_worktree(review_path, snapshot, "review worktree")
    hooks = None
    if args.prefix is not None:
        hooks = warm_up_worktree(review_path, review_rel, args.prefix, directory)
    print(
        json.dumps(
            {
                "snapshot": snapshot,
                "tree": tree,
                "worktree": review_rel,
                "worktree_abs": str(review_path),
                "hooks": hooks,
            }
        )
    )
    return 0


def cmd_validate_prep(args):
    directory = task_state.task_dir(args.root, args.repo, args.task)
    task_state.read_events(directory)
    if args.cycle < 1:
        raise PipelineError("--cycle must be a positive integer")
    checkout = checkout_directory(args.checkout)
    snapshot = resolve_commit(checkout, args.snapshot)
    tree = tree_of(checkout, snapshot)
    validate_rel = f".worktrees/{args.task}-validate-{args.cycle}"
    validate_path = checkout / validate_rel
    run_git(
        ["worktree", "add", "--detach", validate_rel, snapshot],
        cwd=checkout,
    )
    verify_worktree(validate_path, snapshot, "validate worktree")
    hooks = None
    if args.prefix is not None:
        hooks = warm_up_worktree(validate_path, validate_rel, args.prefix, directory)
    print(
        json.dumps(
            {
                "snapshot": snapshot,
                "tree": tree,
                "worktree": validate_rel,
                "worktree_abs": str(validate_path),
                "hooks": hooks,
            }
        )
    )
    return 0


def add_state_args(parser, required=True):
    parser.add_argument(
        "--root",
        default=str(DEFAULT_ROOT),
        help=f"task state root (default: {DEFAULT_ROOT})",
    )
    parser.add_argument("--repo", required=required, help="OWNER/NAME")
    parser.add_argument("--task", required=required, help="task name")


def build_parser():
    parser = argparse.ArgumentParser(
        description="Composite prep helpers for the issue-pipeline conductor."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "warm-up",
        help="hash shared hooks, warm the dev environment, hash and record outcome",
    )
    add_state_args(p, required=False)
    p.add_argument("--worktree", required=True)
    p.add_argument("--prefix", required=True, help="dev_environment.command_prefix")
    p.set_defaults(handler=cmd_warm_up)

    p = sub.add_parser(
        "snapshot",
        help="commit a worktree's uncommitted work without moving refs; print SHA and tree",
    )
    p.add_argument("--worktree", required=True)
    p.set_defaults(handler=cmd_snapshot)

    p = sub.add_parser(
        "task-prep",
        help="create task and procedure worktrees, record base, warm up task worktree",
    )
    add_state_args(p)
    p.add_argument("--checkout", required=True)
    p.add_argument("--branch", required=True, help="new task branch")
    p.add_argument(
        "--base-branch", required=True, help="base (default) branch to record"
    )
    p.add_argument("--base", required=True, help="base ref or commit to start from")
    p.add_argument("--base-sha", required=True, help="freshly fetched base SHA")
    p.add_argument("--prefix", help="dev_environment.command_prefix")
    p.set_defaults(handler=cmd_task_prep)

    p = sub.add_parser(
        "review-prep",
        help="snapshot work, create review worktree, warm up, print SHA and tree",
    )
    add_state_args(p)
    p.add_argument("--checkout", required=True)
    p.add_argument("--worktree", default=None)
    p.add_argument("--cycle", type=int, default=1)
    p.add_argument("--prefix", help="dev_environment.command_prefix")
    p.add_argument("--snapshot", help="use an already-created snapshot commit")
    p.set_defaults(handler=cmd_review_prep)

    p = sub.add_parser(
        "validate-prep",
        help="create detached validate worktree at the approved snapshot and warm it",
    )
    add_state_args(p)
    p.add_argument("--checkout", required=True)
    p.add_argument("--snapshot", required=True)
    p.add_argument("--cycle", type=int, default=1)
    p.add_argument("--prefix", help="dev_environment.command_prefix")
    p.set_defaults(handler=cmd_validate_prep)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "review-prep" and args.worktree is None:
        args.worktree = f".worktrees/{args.task}"
    try:
        return args.handler(args)
    except CommandFailed as error:
        print(error_text.error_line(error, prefix="pipeline"), file=sys.stderr)
        return error.returncode if error.returncode else 1
    except (PipelineError, task_state.StateError, OSError) as error:
        print(error_text.error_line(error, prefix="pipeline"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
