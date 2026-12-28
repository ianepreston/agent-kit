# Repo manifest: `.agents/factory.yaml` (schema version 2)

A repo that agent-kit works in describes itself in `.agents/factory.yaml`.
agent-kit's prompts and skills name a **phase**; the manifest maps it to the
repo's own procedure. An eval can then supply a different procedure layer
on top of older code without touching agent-kit.

`delegate` reads `version`, `agents_md` and `phases`, the optional `inspect`
section for scout host inspection, and `dev_environment.command_prefix` when a
packet runs a command under it.
`issue-pipeline` also
needs `grants`, `check`, `dev_environment`, `validation_host` and
`phases.publish`; it reads the optional `risk` section through
`scripts/risk_route.py`. `scope` reads `agents_md`, `phases.scope` and the
optional `inspect` section.
`factory` also reads `readiness`, `repo`,
`publish.account`, `labels.operator_required`, `preflight` and
`claims.build`; `issue-pipeline` run on its own does not apply those six. A version 1
manifest (only `version: 1`, `agents_md`, `phases`) still works with
`delegate`; `issue-pipeline` asks the user when a v1 manifest lacks a field it
needs instead of guessing. In a v2 manifest, omitting `dev_environment` means
plain `git commit` and omitting `validation_host` means the repo has no dev
validation host; a missing phase means no procedure, so the conductor asks.
The `factory`, `risk`, `claims` and `inspect` fields are optional v2 fields;
omitting one keeps its stated default, and no `version` bump is needed. A
missing `inspect` section means no host inspection.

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
  scope: skills/write-issue/SKILL.md # optional: issue writing
check:                           # the repo's check command
  command: cargo test
  timeout: 1800                  # seconds, run as `timeout <timeout> <command>`
dev_environment:                 # prefix for commits in a fresh worktree
  command_prefix: devbox run --
  apply_to_check: false          # true: also prefix check.command
validation_host: dev-1           # the dev host for the validate phase
inspect:                         # optional: read-only host inspection for scouts
  procedure: skills/inspect/SKILL.md # repo path to the inspection procedure
  hosts: [dev-1]                 # hosts a scout may inspect when granted
repo: owner/name                 # optional: OWNER/NAME; default derived from origin
publish:                         # optional: publication identity
  account: <gh-login>            # gh account publication commands must run as
labels:                          # optional: intake label policy
  operator_required: <label>     # intake skips issues carrying this label
preflight: <read-only command>   # optional: host preflight before live validation
claims:                          # optional: factory command claims
  build:                         # the one build slot covers these commands
    commands:                    # shell-style globs on the bare command string
      - "nix build*"
      - "make build*"
    exclude:                     # cheap checks excluded even when matched
      - "git diff --check*"
      - "shellcheck *"
readiness:                       # optional: ready-to-merge conditions
  generators:                    # commands that regenerate checked-in files
    - <command>
  affected_checks: >-            # rule for which checks a diff affects
    <rule>
risk:                            # optional: review-routing rules
  ignore: ["**/generated/**"]    # optional path globs skipped entirely
  security:                      # any rule group match sets level: high
    paths: ["**/sops*", "**/firewall*"]
    keywords: ["openFirewall", "privileged: true"]
  backup:                        # the backup group also sets backup: true
    paths: ["**/restic*"]
    keywords: ["retention", "prune"]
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
  `validate`, `publish` and the optional `scope`. Values are file paths
  relative to the repo root, usually a `SKILL.md`, so a worker reads one file
  and follows its links. A missing phase means the repo has no procedure for
  it; the conductor asks rather than guessing. `publish` is the repo's
  commit-message, PR-body and privacy procedure. Point it at a procedure that
  covers only those: the conductor follows `issue-pipeline`'s publication
  rules (push only over an operator-opened ControlMaster with no transport
  fallback, verify by tree rather than SHA, leave the worktree in place), and
  they win over any conflicting step in the procedure. `scope` is the repo's
  issue-writing procedure: the layout, wording and templates of an issue,
  naming any template file by its path. Only the [`scope`
  skill](../../scope/SKILL.md) reads it, at the researched SHA, and that
  skill's publication rules (exact text approved by the user, published by
  sha256) win over the procedure.
- `check`: the repo's check command and its timeout in seconds. The command
  runs in the task worktree as `timeout <timeout> <command>`, prefixed by
  `dev_environment.command_prefix` when `dev_environment.apply_to_check` is
  `true`.
  A timeout (exit 124) or a missing check result is a failed check.
- `dev_environment`: the command prefix that prepares a fresh worktree's
  environment, used for `git commit`:
  `<command_prefix> git commit ...` from the worktree. `apply_to_check` is
  optional and defaults to `false`; when `true`, the check command also runs
  under the prefix. The prefix can run a hook installer in the dev
  environment (for example, git-hooks.nix in a dev shell) that rewrites the
  shared git hooks directory (`<checkout>/.git/hooks/`, or `core.hooksPath`
  when set) even from a linked worktree; that rewrite is an accepted side
  effect of the prefix. The conductor enters the dev environment once in
  each fresh worktree before a worker runs there (the warm-up) and commits
  under the prefix; it hashes the shared hooks directory before and after
  each and reports any change per
  [publishing](../../issue-pipeline/references/publishing.md#dev-environment-hook-rewrites),
  without reverting it or skipping the prefix. In a v2 manifest, omitting
  `dev_environment` means plain `git commit`; in a v1 manifest the answer is
  unknown, so ask.
- `validation_host`: the dev host the `validate` phase deploys to and
  validates on. In a v2 manifest, omitting it means the repo has no dev
  validation host; ask if the validate procedure needs one.
- `inspect`: optional mapping for read-only host inspection by a scout. Both
  fields are required when the section is present: `procedure` is a repo path,
  relative to the repo root, to the repo's host-inspection procedure (it names
  the approved non-interactive access check and read-only query commands), and
  `hosts` is a list of host names a scout may inspect. A missing section means
  no host inspection.
  - **Grant:** a host may be inspected only when it is in `inspect.hosts`, the
    repo's authorization rules (`grants` and `AGENTS.md`) allow inspection of
    it, and the scout's packet names it. Without all three, including a missing
    section or an unlisted host, the conductor dispatches no host command for
    it. Start with development hosts; add production only once the host itself
    enforces read-only access, for example a restricted account with a fixed
    command broker.
  - **Access check:** before dispatch the conductor reads `inspect.procedure`
    and runs its bounded, non-interactive access check for each granted host:
    a timeout, bounded output, no prompt or TTY, and no new interactive
    connection. When access needs a PIN, touch or a new connection, the
    conductor asks the operator; if usable access remains unavailable, the
    host is not granted and the query is deferred. Scouts never start
    interactive authentication.
  - **Read-only boundary:** the procedure and the scout prompt restrict
    granted inspections to read-only queries with a timeout and bounded
    output: no `sudo`, writes, restarts, activation, forwarding or secret
    reads. This boundary is enforced by prompt, not by policy; `read_only_os`
    and `blast_radius` do not make remote commands read-only.
  - **Declared or running:** declared configuration comes from the repo or its
    evaluator; the host supplies runtime state only.
  - **Evidence and failure:** host evidence records the host, the exact
    command, the UTC time, the query window and the deployed revision when
    available, and says when that revision differs from the researched SHA.
    An unreachable host is reported as unreadable, the scout continues with
    repo evidence and lists the deferred query. Return the smallest useful
    excerpt: host output reaches the scout's model provider and must be
    checked before it enters a public issue.
- `readiness`: optional mapping for the ready-to-merge gate. `generators` is a
  list of commands that regenerate checked-in files; each runs at the
  published head and must leave no diff. `affected_checks` is the repo's rule
  for which checks a diff affects; the conductor applies it to select the
  affected checks for the diff. If `readiness`, or either subfield, is absent
  there are no generator commands or no diff-to-check rule: the manifest
  `check` is the check at the reviewed tree, and the absence is recorded as a
  qualifier rather than inventing commands.
- `risk`: optional review-routing rules. `scripts/risk_route.py` reads the
  section from `.agents/factory.yaml` at the base commit (unless given a
  manifest file directly), compares it with the diff between base and
  snapshot, and prints JSON with `level` (`standard` or `high`), `backup`
  (boolean), `rules` (matched group names) and `matched` (the path or keyword
  rule entries that matched). Each key other than `ignore` is a rule group
  with optional `paths` (globs where `**` crosses path separators and `*` and
  `?` stay within one path segment) and `keywords` (substrings matched on
  added and removed diff lines). Any group match sets `level: high`; a
  `backup` group match also sets `backup: true`. `ignore` is an optional list
  of path globs for generated files: matched paths and their content are
  skipped. Renames and deletes match on the old path too; binary files match
  by path without line scanning. With no `risk` section, or no match, every
  change is `level: standard` with `backup: false`. Rules live in each repo;
  agent-kit holds no repo-specific paths.
- `repo`: optional `OWNER/NAME` for the target repository. At batch intake
  `factory` resolves the checkout's `origin` with
  `gh repo view --json nameWithOwner`; when `repo` is set the two must match
  (case-insensitively), and a mismatch or an unresolved repo stops and asks.
  When omitted, the `origin` value is used. Never guess from the checkout
  directory name.
- `publish.account`: optional mapping whose `account` is the GitHub login
  publication must run as. Before handing an issue to `issue-pipeline`'s
  publish step, and again right before `gh pr create`, `factory` compares
  `gh api user --jq .login` with it. A failed read or a different login stops
  the issue: at the first check before any commit, push or PR, and at the
  second before the PR, reporting the commit and push already done. When
  omitted, the active
  authenticated account publishes and the report names it.
- `labels.operator_required`: optional label name. `factory` intake skips
  issues carrying it; never pick one at random or ignore the label.
- `preflight`: optional read-only host preflight command for `validation_host`.
  Before each live validation run, not once per batch, `factory` puts it in
  the validate packet as the required first step; the worker runs it before
  any activation and reports its exit status, and a non-zero exit (or no
  report of it) stops the issue before publication. The report must be
  current for that live run and snapshot; an earlier report is not reused. It
  must not modify the host.
- `claims.build`: optional mapping that tells `factory` which commands need
  the one `build` slot across a batch
  ([build claim](../factory/references/build-claim.md)). `commands` is a
  required list of shell-style glob patterns matched against the bare command
  string (outer whitespace trimmed, inner whitespace kept):
  `*` matches any characters including spaces and slashes, `?` one
  character, and `[seq]` a character set (`fnmatchcase`). Before matching, the
  allowed leading wrappers are stripped from the exact command passed to
  `build-grant --command`: one `cd <dir> &&`, then a `timeout <seconds> `
  wrapper and, when the manifest sets `dev_environment.command_prefix`, that
  exact prefix followed by whitespace, in either order. Write each pattern
  for one simple command: a compound command is split at its shell operators
  and is covered when any part is, and each covered part is granted alone
  ([grantable form](../factory/references/build-claim.md#compound-commands-and-the-grantable-form)).
  The grant states both the bare matched
  `command` and the exact wrapped `run` string the worker may run; wrappers
  other than these are part of the bare command and normally do not match.
  `exclude` is an optional list of the same globs for cheap checks excluded
  even when a `commands` pattern matches; a match there wins over `commands`
  for that simple command.
  Thus `nix build*` covers `nix build .#x`, `timeout 600 nix build .#x` and,
  with `command_prefix: "nix develop -c"`, `nix develop -c timeout 600 nix
  build .#x`, without agent-kit knowing what nix is. Omitting `claims`, or
  having no `build` mapping, covers no commands. The script
  `scripts/build_claim.py` parses and checks this field, and
  `batch_state.py build-grant` refuses any command outside it. Unknown keys
  inside `claims.build` and an absent `commands` list are invalid.
- An eval can supply a different manifest and procedure files on top of
  older code; nothing in agent-kit hardcodes a repo's paths, commands, host
  or grants.
