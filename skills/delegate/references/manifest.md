# Repo manifest: `.agents/factory.yaml` (schema version 2)

A repo that agent-kit works in describes itself in `.agents/factory.yaml`.
agent-kit's prompts and skills name a **phase**; the manifest maps it to the
repo's own procedure. An eval can then supply a different procedure layer
on top of older code without touching agent-kit.

`delegate` reads `version`, `agents_md` and `phases`. `issue-pipeline` also
needs `grants`, `check`, `dev_environment`, `validation_host` and
`phases.publish`. A version 1 manifest (only `version: 1`, `agents_md`,
`phases`) still works with `delegate`; `issue-pipeline` asks the user when a
v1 manifest lacks a field it needs instead of guessing. In a v2 manifest,
omitting `dev_environment` means plain `git commit` and omitting
`validation_host` means the repo has no dev validation host; a missing phase
means no procedure, so the conductor asks.

Readers ignore fields they do not know.

```yaml
version: 2
agents_md: AGENTS.md             # the repo's rules; read before any phase
grants: AGENTS.md#authorization  # pointer to where grants are stated
phases:                          # phase -> procedure, relative to the repo root
  implement: skills/implement/SKILL.md
  review: skills/review/SKILL.md
  validate: skills/validate/SKILL.md
  publish: skills/publish/SKILL.md
check:                           # the repo's check command
  command: cargo test
  timeout: 1800                  # seconds, run as `timeout <timeout> <command>`
dev_environment:                 # prefix for commits in a fresh worktree
  command_prefix: devbox run --
  apply_to_check: false          # true: also prefix check.command
validation_host: dev-1           # the dev host for the validate phase
```

- `version`: `2` for this schema. `1` is the earlier `agents_md` + `phases`
  form.
- `agents_md`: the repo's rules file, usually `AGENTS.md`. Every worker
  reads it before its phase procedure.
- `grants`: a pointer, `<path>#<anchor>` (or just `<path>`), to the place in
  the repo where authorization and grants are stated. It is a pointer, never
  a copy of the grants. Read it at the base commit; do not cache its text in
  agent-kit. `issue-pipeline` uses it, with the procedures the pointed-to
  text delegates authority to, to decide whether the user's request covers
  the `validate` phase's deployment/validation actions and publication.
- `phases`: keys are agent-kit's phase names: `implement`, `review`,
  `validate`, `publish`. Values are file paths relative to the repo root,
  usually a `SKILL.md`, so a worker reads one file and follows its links. A
  missing phase means the repo has no procedure for it; the conductor asks
  rather than guessing. `publish` is the repo's commit-message, PR-body and
  privacy procedure. Point it at a procedure that covers only those: the
  conductor follows `issue-pipeline`'s publication rules (push only over an
  operator-opened ControlMaster with no transport fallback, verify by tree
  rather than SHA, leave the worktree in place), and they win over any
  conflicting step in the procedure.
- `check`: the repo's check command and its timeout in seconds. The command
  runs in the task worktree as `timeout <timeout> <command>`, prefixed by
  `dev_environment.command_prefix` when `dev_environment.apply_to_check` is
  `true`.
  A timeout (exit 124) or a missing check result is a failed check.
- `dev_environment`: the command prefix that prepares a fresh worktree's
  environment, used for `git commit`:
  `<command_prefix> git commit ...` from the worktree. `apply_to_check` is
  optional and defaults to `false`; when `true`, the check command also runs
  under the prefix. In a v2 manifest, omitting `dev_environment` means plain
  `git commit`; in a v1 manifest the answer is unknown, so ask.
- `validation_host`: the dev host the `validate` phase deploys to and
  validates on. In a v2 manifest, omitting it means the repo has no dev
  validation host; ask if the validate procedure needs one.
- An eval can supply a different manifest and procedure files on top of
  older code; nothing in agent-kit hardcodes a repo's paths, commands, host
  or grants.
