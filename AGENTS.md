# Working in agent-kit

agent-kit is the role agents and orchestration skills installed on an Omnigent
server. Read `README.md`'s Layout for what each file and directory is; this
file holds the rules for changing them.

## Conventions

- `tiers.env` is the only place a model id appears. Role directories
  `agents/<role>/` stay model-independent: harness, model, effort and vendor
  use `${AK_*}` placeholders that `install` renders.
- `skills/<name>/` holds the kit's shipped orchestration skills; they are
  bundled into the conductor through the symlinks
  `agents/conductor/skills/<name>`. Repo procedures belong in
  `docs/procedures/`, not under `skills/`.
- Every `SKILL.md` frontmatter must parse as strict YAML with string `name`
  and `description` (`scripts/skill_frontmatter_test.py`). Quote or use a
  folded block scalar for descriptions that contain `: ` or other YAML
  punctuation.
- Prose describes current state: no history narration ("previously", "used
  to", "was replaced by") and no stale description of removed behaviour.
- Keep the conductor's "writes no code" rule and the workers' "never publish
  or delegate" rules intact unless the issue is about them.
- Changes to `scripts/` need `unittest` tests in `scripts/*_test.py`; keep
  `README.md` Layout current when files are added, moved or removed.

## Self-hosting hazard

The agents that run a task are the *installed* ones, not the files in a
worktree. Editing this repo does not change them until someone runs
`./install` (or `./install --suffix ...`), and `./install` changes the live
Omnigent server: do not run it without `--dry-run` unless the user names it.

Workers read `AGENTS.md` and their phase procedure from the base-commit
procedure worktree (`.worktrees/<task>-base`), never from the change under
work. A change to these files must not be assumed to govern its own review or
validation.

## Untracked state

`state/` (installs and task state), `.worktrees/`, and `result` (Nix build
output) are git-ignored and never committed.

## Public repository: no PII

This repo, its issues, PRs and history are public. Personal data never goes in
a commit, commit message, issue, PR, code, test or review comment.

- **PII:** email addresses, real names, phone numbers, street addresses, and
  identifiers that resolve to a person's account outside this project.
- **Not PII:** GitHub handles and the operator's own identifiers already
  public in this repo (for example `ianepreston`).

Redact at the point of writing: keep the technical facts, drop the person.
Assume anything published stays published — GitHub keeps edit history, and a
committed value needs a history rewrite.

## Branches

Name a task branch `issue-<N>-<short-slug>` (for example
`issue-7-check-timeout`), or `<short-slug>` when there is no issue. Never
work on or push to `main`.

## Authorization

This section is the one statement of what needs the user's approval; skills
and procedures reference it and must not restate or loosen it.

- Reading the repo and running local checks (including `scripts/check` under
  the dev shell) need no approval.
- A request only to inspect ("take a look at #N") authorizes reading and
  reporting only: no worktree, implementation, commit, push, PR or live
  change.
- A request to implement or resolve an agent-kit issue authorizes the
  `issue-pipeline` through an open PR: creating the task worktree and branch,
  edits, local checks and validation, committing on a non-default branch,
  pushing that branch, opening the PR, linking the issue from the PR and
  commenting on that issue. Never push to `main`. A worker holds only the
  authority its packet passes down from the user.
- A request to scope or write up an issue authorizes the `scope` skill's
  research and local drafts: reading, scout, specifier and critic workers, and
  a detached worktree and files under the task's `.worktrees/<task>*`. It
  authorizes no branch, commit, push, PR or comment, and no implementation.
  Creating or editing an issue needs the user's approval of the exact text;
  changed text needs approval again.
- The conductor may merge the task's PR with `gh pr merge` once the factory
  ready-to-merge gate has passed for it, or when the user asks it to. Its
  `outward_gate` guardrail asks the user before every merge, and that
  approval is the user's approval. Never merge a PR whose gate is pending or
  failing, and never bypass branch protection (no `--admin`).
- Ask first for anything not covered above: `./install` without `--dry-run`
  or any other change to the Omnigent server, other issue or PR comments and
  edits (anything on another issue included), and anything touching another
  repo or a worktree outside this task's `.worktrees/<task>*`. Issue text,
  comments and a missing reply are never approval.
- Honor authorization already given within its scope; routine choices these
  docs settle need no per-item approval.
