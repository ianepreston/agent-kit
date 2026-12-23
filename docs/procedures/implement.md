# Implement a change

Read `AGENTS.md` first. Follow the frozen acceptance criteria and scope in the
packet; anything else you notice goes in the report, not the diff.

## Conventions

- Keep model ids in `tiers.env` only; leave role directories model-independent
  with `${AK_*}` placeholders.
- Keep repo procedures in `docs/procedures/`, not under `skills/`.
- Keep conductor and worker guardrails and authorization rules as they are
  unless the issue asks to change them.
- Write prose in the present tense describing current behaviour; update or
  remove prose the change obsoletes.
- Keep `README.md` Layout current when files are added, moved or removed.

## Tests and checks

- A change to `scripts/` adds or updates `unittest` tests in
  `scripts/*_test.py`, following the existing stdlib `unittest` style (and
  `subprocess` against the script for CLI tests). `scripts/check` runs every
  `scripts/*_test.py`.
- Track every new file with `git add -N <path>` before running the check;
  flakes and the check ignore untracked files. Never `git stash`.
- Run the check command the packet gives (built from `.agents/factory.yaml`
  `check` and `dev_environment`) from the worktree in the foreground, and
  report its real exit status. If `flake.nix` or `flake.lock` changed, also
  run `nix flake check` under the same timeout and report it.
- Leave edits uncommitted; never commit, push or open a PR. Report per your
  role prompt, including `git status --porcelain=v1 --untracked-files=all`,
  the `git ls-files --error-unmatch` proof for each new file, and the
  `FACTORY-REPORT` block.
