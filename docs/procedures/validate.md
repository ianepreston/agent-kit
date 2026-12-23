# Validate a change

Read `AGENTS.md` first. Validation is **local only**: the manifest has no
`validation_host`, and nothing here deploys to or changes the Omnigent
server. Confirm the worktree is a detached worktree at the packet's approved
snapshot SHA, its tree matches, and it is clean
(`git status --porcelain=v1 --untracked-files=all` empty). Make no edits,
commits, pushes or PRs.

## Run

1. Run the check command the packet gives (built from
   `.agents/factory.yaml` `check` and `dev_environment`) exactly as given,
   from the worktree in the foreground, and record its real exit status. It
   runs every `scripts/*_test.py`, `bash -n install`, shellcheck on
   `install` and `scripts/check`, and the `.agents/factory.yaml` shape check.
2. If the change touches `flake.nix` or `flake.lock`, also run
   `nix flake check` under the same timeout and record its exit status.

## Not part of validation

- `./install --dry-run` is **not** run in validation. `install` executes
  `mkdir -p "$kit/state"` before its dry-run branch, so even `--dry-run`
  writes into the kit checkout (it creates `state/`; it appends nothing to
  `state/installs.jsonl` and runs no `omnigent agent add`). Validation edits
  nothing in the repo or kit checkout. A real `./install` (with or without
  `--suffix`) changes the live Omnigent server and is never part of
  validation; it runs only when the user names it for that task.
- There is no host to preflight or activate. If the change needs live server
  validation, report `BLOCKED` and the user action required instead of
  performing it.

## Evidence

Report in `FACTORY-REPORT` under `checks:` each command with its real exit
status (or `deferred: <reason>`), the approved `head` SHA, `verdict: DONE`
only when every required check passed, and in the report body the tree
validated, what each check covered, and any check skipped or deferred with
why. Report any change left in the worktree; do not clean it.
