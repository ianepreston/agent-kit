# Task state (`scripts/task_state.py`) and prep helpers

The conductor records issue-pipeline task state in agent-kit's checkout,
outside the target repo and worktree:

```text
<agent-kit>/state/tasks/<owner>/<repo>/<task>/
  events.jsonl    append-only event log, one JSON object per line
  issue.md        the frozen issue text and design-changing comments
```

`<owner>` and `<repo>` are lowercased and nested so `a-b/c` and `a/b-c`
cannot collide; `state/` is git-ignored. Record state only by running
`python3 "$kit/scripts/task_state.py" <command> --repo <owner>/<repo> --task
<task> ...` from your shell (file-writing tools are denied). Never edit
`events.jsonl` by hand or put credentials, secrets or private logs in it.
All commands accept `--root <dir>` (default `<agent-kit>/state/tasks`). The
scripts use only the Python 3 standard library.

Commands that take text (`intake`, `freeze-issue`, `risk`, `run`,
`record-turn`, `usage`) read stdin with `--input -` or `--report -`, because
you cannot write a file; feed them a pipe from `gh`/a tool result or a quoted
heredoc (`<<'EOF'`, so `$0.12` stays as written) with a delimiter absent from
the text. Never use an unquoted heredoc, `echo` or a temporary file.

## Prep helpers (`scripts/pipeline.py`)

`pipeline.py` runs the git and dev-environment chains the conductor would
otherwise run step by step. It writes only git worktrees/objects for a
snapshot and task state under `state/`; it needs no temporary input file and
prints JSON on stdout. Task commands accept `--root`, `--repo` and `--task`.

- `task-prep --repo --task --checkout <checkout> --branch <branch>
  --base-branch <default> --base <ref> --base-sha <sha> [--prefix
  "<command_prefix>"]` creates `.worktrees/<task>` on the new task branch
  `<branch>` at the resolved base, verifies its root, branch and HEAD,
  records the base (`--base-branch` and `--base-sha`, like `base`), creates detached
  `.worktrees/<task>-base` at the base SHA, and with `--prefix` warms the
  task worktree and records the hooks outcome. It refuses an existing base,
  an existing worktree path, or a `<branch>` equal to `--base-branch`.
  Prints the worktree paths, base and hooks outcome.
- `base-sync --repo --task --checkout <checkout> [--worktree
  .worktrees/<task>] [--base-branch <default>]` fetches
  `origin/<default>` in the checkout, checks it exits 0, and makes the task
  branch contain the fetched base without rewriting commits: it
  fast-forwards a branch still at its old base or merges the fetched base
  into a branch that has task commits. Uncommitted work is integrated by a
  three-way merge (`git merge-tree`), so non-overlapping edits in a file the
  base also changed are kept as unstaged/untracked work over the synced
  branch. It refuses a detached or default-branch worktree, a base-branch
  mismatch, a failed fetch or a true conflict, leaving the branch, index and
  worktree as they were. It records a `base-sync` event (`branch`,
  `task_branch`, `base`, `previous`, `head`, `tree`, `updated`) and prints
  the same fields with `worktree`; an up-to-date branch is still recorded,
  with `updated: false`. Run it before the final review, final checks and any
  live validation ([base freshness](../SKILL.md#base-freshness)); a sync that
  updates the tree invalidates evidence from before it.
- `warm-up --worktree <path> --prefix "<command_prefix>" [--repo --task]`
  hashes the shared hooks directory before and after
  `(<command_prefix> true)` in the worktree, records one `hooks` event with
  step `warm-up` when `--repo --task` are given (otherwise only prints), and
  prints `outcome` (`unchanged` or `changed`), `changed` paths and
  `hooks_dir`. A non-zero command exits with its status after printing the
  command and output and records nothing.
- `snapshot --worktree <path>` commits the worktree's uncommitted work
  (tracked, untracked and index-only changes) through a temporary copy of
  its real index, with the worktree's HEAD as parent, moving no ref or index
  entry, and prints `snapshot`, `tree` and `worktree`. It creates no
  worktree, runs no warm-up, records nothing and refuses a path that is not
  a worktree root. Run it after each implement turn
  ([step 3.4](../SKILL.md#3-implement)).
- `review-prep --repo --task --checkout <checkout> [--worktree
  .worktrees/<task>] [--cycle <n>] [--prefix "<command_prefix>"]
  [--snapshot <sha>]` creates detached `.worktrees/<task>-review-<n>` at
  `--snapshot` (the turn's snapshot from `snapshot` or a repo procedure's
  own recipe) or, without it, at a new snapshot taken like `snapshot`,
  warms it when `--prefix` is given, and prints `snapshot`, `tree`,
  `worktree`, `worktree_abs` and `hooks`.
- `validate-prep --repo --task --checkout <checkout> --snapshot <sha>
  [--cycle <n>] [--prefix "<command_prefix>"]` creates detached
  `.worktrees/<task>-validate-<n>` at the approved snapshot, warms it when
  `--prefix` is given, and prints `snapshot`, `tree`, `worktree`,
  `worktree_abs` and `hooks`. It never resolves a branch instead of the
  snapshot SHA.

`warm-up` hashes the regular files directly in the shared hooks directory
resolved from the linked worktree (`git rev-parse --path-format=absolute
--git-path hooks`, respecting `core.hooksPath`), as the read-only recipe in
[publishing](publishing.md#dev-environment-hook-rewrites) does. Changed paths
are relative to the checkout when the hooks directory is under it (for
example `.git/hooks/pre-commit`), otherwise absolute.

## Commands

### `intake`

```sh
gh issue view <N> --repo <owner>/<repo> --json title,body,comments --jq '
  "# " + .title + "\n\n" + .body
  + ([.comments[] | select(.id == "<id1>" or .id == "<id2>")
      | "\n\n## Comment " + .id + " by " + .author.login + "\n\n" + .body]
     | join(""))' |
  python3 "$kit/scripts/task_state.py" intake --repo <owner>/<repo> \
    --task <task> --input - --source <issue-url> \
    --comment <id1> --comment <id2> \
    --dir <checkout>/.worktrees/<task>.inputs
```

Initializes the task, freezes the title/body/selected comments as `issue.md`
with its sha256 and included comment ids, copies it to `<dir>/issue.md` for
workers and records the copy in one call. With no included comments, drop
the `+ ([.comments[] ...])` term and every `--comment`. It creates `<dir>`
and leaves report files there alone; it refuses an initialized task or an
existing copy with different content.

### `init`

```sh
task_state.py init --repo <owner>/<repo> --task <task> \
  [--base-branch <branch> --base-sha <sha>]
```

Creates the task directory and `events.jsonl`; refuses an initialized task.
With both base options, records the base too.

### `base`

```sh
task_state.py base --repo <owner>/<repo> --task <task> \
  --branch <default-branch> --sha <origin-default-sha>
```

Records the base branch and freshly fetched base SHA; refuses to change a
base already recorded.

### `freeze-issue`

```sh
task_state.py freeze-issue --repo <owner>/<repo> --task <task> \
  --input <file or -> [--source <issue-url>] [--comment <id>]...
```

Copies the assembled frozen issue text into `issue.md`, computes its
SHA-256 and records the sha256, source and included comment ids (repeat
`--comment`). Re-freezing with different content is refused; identical
content and comments are idempotent.

### `inputs`

```sh
task_state.py inputs --repo <owner>/<repo> --task <task> \
  --dir <checkout>/.worktrees/<task>.inputs
```

Copies the frozen `issue.md` to `<dir>/issue.md` after checking its sha256,
records the copy and prints `{"file": ..., "sha256": ...}`. Workers run in
the checkout and opencode-native's directory gate can refuse paths outside
it, so the worker copy lives in `.worktrees/` and report files share its
directory as `.worktrees/<task>.inputs/<session>-report.md`
([report contract](../../delegate/references/report.md#report-file)).
Running again is a no-op; a differing copy is refused.

### `procedure` and `procedures`

```sh
task_state.py procedure --repo <owner>/<repo> --task <task> \
  --phase implement|review|validate|publish --path <path> --repo-commit <sha>
task_state.py procedures --repo <owner>/<repo> --task <task> \
  --repo-commit <sha> --procedure <phase>=<path> [--procedure ...]
```

Record resolved procedure path(s) (repo-relative) and the target repo commit
they were read at (the base SHA, since workers read from the procedure
worktree). `procedures` records several phases in one call in the order
given; each phase appears once with a non-empty path, and nothing is
appended on a bad pair.

### `risk`

```sh
python3 "<kit>/scripts/risk_route.py" --checkout <checkout> \
  --base <base-sha> --snapshot <snapshot> |
  python3 "$kit/scripts/task_state.py" risk --repo <owner>/<repo> \
    --task <task> --base <base-sha> --snapshot <snapshot> --input -
```

Records the deterministic risk-route result for the base and snapshot from
`risk_route.py`'s JSON on stdin (or `--input <file>`), and prints the stored
result. `level` must be `standard` or `high`, `backup` a boolean, and `rules`
and `matched` lists; nothing is appended on bad input. Record it for every
review cycle's snapshot; `show` exposes the latest as `risk` with `base`,
`snapshot`, `level`, `backup`, `rules` and `matched`.

### `check`

```sh
task_state.py check --repo <owner>/<repo> --task <task> \
  [--session <conversation_id>] \
  [--phase implement|review|validate|publish] --command <exact command> \
  (--exit <n> | --deferred <reason>) [--expect <m>] \
  [--timeout <seconds>] [--agent <dispatched agent>] [--head <sha>]
```

Records one check command with its real exit status, expected passing exit
status (`--expect`, default 0) and derived `passed` flag (exit equals
expected). Pass `--expect <m>` for a report's `(expected <m>)` suffix, or
`--deferred <reason>` for a check not run (not a pass; cannot take
`--expect`). A timeout (124) is a failed check unless 124 is expected.
Record every check a report reports (`record-turn` imports them) and every
conductor-run check; without a report use `check`. Give each implement
turn's checks `--head <snapshot>` (the turn's `pipeline.py snapshot` SHA)
so `missing` can count failed checks once per distinct head for
`second-fix-cycle`.

For a worker-reported check, `--session <conversation_id>` derives agent,
phase and conversation id from the dispatch; a given `--agent`/`--phase`
must agree. Without `--session`, `--agent` must name an agent of a
dispatched session. Checks with neither (for example `git diff --check`
with `--phase publish`) need no dispatch. Records written without
`expected` replay with expected 0. Nothing is appended on refusal. See
[Checks](../SKILL.md#checks) for the review decisions.

### `operator-validation`

```sh
task_state.py operator-validation --repo <owner>/<repo> --task <task> \
  --command <exact command> --exit <n> --head <sha> [--note <text>]
```

Records a validation command the operator ran outside a worker session, as
a distinct event with role `operator`, exact command, real exit status,
head SHA and optional note (put no personal data in the note). The
conductor records it when the user reports a command result a worker could
not run. It is validation evidence in `missing`: a validate session with an
`operator-validation` record needs no validate check; publication still
requires the validation to have passed.

### `dispatch`

```sh
task_state.py dispatch --repo <owner>/<repo> --task <task> \
  --session <conversation_id> --agent <roster agent name> \
  --phase implement|review|validate --title <title> \
  [--escalate-from <agent> --escalate-to <agent> \
   --trigger second-fix-cycle|hard-at-intake|quota-fallback]
```

Records one worker session. Run it right after `sys_session_create`
returns, before the first `sys_session_send`, with the conversation id,
roster agent name (with any suffix), phase and title. Same values are
idempotent; different values are refused. Every dispatched session needs a
run record and `run`/`record-turn` refuse an undispatched session.
`--escalate-from`, `--escalate-to` and `--trigger` (all three together)
record an escalation immediately before the dispatch in one call;
repeating it is a no-op and adding an escalation after dispatch is refused.
Record every escalation before the dispatch it causes. `second-fix-cycle`
escalates to `builder-strong` when a second fix cycle is needed;
`hard-at-intake` starts on `builder-strong`; `quota-fallback` falls back to
`builder-fallback` when a Claude-tier implementer turn fails on the
exhausted usage window, with `--escalate-from` the quota-failed agent after
that session's `run --verdict BLOCKED --cause quota-exhausted`.

### `record-turn`

```sh
task_state.py record-turn --repo <owner>/<repo> --task <task> \
  --report <report-path> [--head <snapshot>] --input - <<'EOF'
AGENT-KIT-RUN
...
END-AGENT-KIT-RUN
EOF
```

Records a reported worker turn in one call. It validates the run block and
the worker's report `FACTORY-REPORT` (all required fields, END line, role
matching the phase, valid verdict), takes the report's verdict (an optional
`--verdict` must agree), cross-checks a named `head` against the run block's
`repo:` head (`head: none` is not compared; a review report always names a
SHA), appends the run record and imports the report's `checks:` lines as
check records for the session, applying `--head <snapshot>` to them. It
creates the session's dispatch when `--session --agent --phase --title` are
supplied; an existing dispatch must agree with any supplied field, and with
it already recorded its flags are optional (the session comes from the run
block). A `--session` must match the run block's session.
`--cause boot-failure|quota-exhausted` records a boot failure or a Claude
usage-window failure alongside a `BLOCKED` verdict and is refused for any
other verdict. A malformed or inconsistent report is
refused with exit 2 and appends nothing. Use `run` for a session with no
report file or to re-record the same report without importing checks again.
Use `close` to record the session's close outcome per
[`delegate` step 8](../../delegate/SKILL.md#8-report-and-clean-up) without
re-recording the run.

### `run`

```sh
task_state.py run --repo <owner>/<repo> --task <task> \
  --from-report <report-path> [--import-checks [--head <snapshot>]] \
  [--cause boot-failure|quota-exhausted] --input - <<'EOF'
AGENT-KIT-RUN
...
END-AGENT-KIT-RUN
EOF
```

(`--field KEY=VALUE`, repeated, is the alternative to `--input`.) With
`--from-report`, validates the report, takes its verdict (an optional
`--verdict` must agree), requires the report's `head` to equal the run
block's `repo:` head when the report names a SHA (except `head: none`), and
refuses any malformed or inconsistent report with exit 2, appending nothing.
`--import-checks` appends one check event per report `checks:` line for the
same session: `none` appends none, `exit <n>` records exit with expected 0,
`(expected <m>)` records expected `<m>`, and `deferred: <reason>` records a
deferred check (`passed: false`). `--head` goes with `--import-checks` and
sets imported checks' head. Pass `--import-checks` only on the first `run`
for each new report, or recording it again duplicates its checks. Without
`--from-report`, `--verdict` is required (`APPROVE`, `REQUEST_CHANGES` or
`BLOCKED` for review; `DONE` or `BLOCKED` for implement or validate); use it
for a session with no report file, `--verdict BLOCKED`.
`--cause boot-failure` records a boot failure alongside a `BLOCKED` verdict;
`--cause quota-exhausted` records an implementer turn that failed on the
exhausted Claude usage window and made no change, before the
`quota-fallback` escalation from that session's agent (a cause with any
other verdict is refused); `show` exposes each run record's `cause`.

The run record fields are all required: `task`, `session`, `agent`,
`agent-kit`, `intended`, `resolved`, `usage`, `mismatch`, `procedure`,
`repo`, `refs`, `corrections`, `base-checkout`, `escalations`, `closed`.
`resolved` must be `<harness> <model> effort <effort>` from the session info,
not the tier file; write `default` for the effort when the session reports no
`reasoning_effort` (`opencode-native` with `default` effort).
`escalations` is `none` or `<from> -> <to>: <trigger>; ...`. `closed` is
`yes (<reason>)` after `sys_session_close` closed the finished session or
`no (<reason>)` when it stays open for a possible fix cycle or correction or
the close failed (for example `no (fix cycle may continue)`,
`no (close failed: TimeoutError)`); the reason must be non-empty.
Record again after every later turn of the same session (a correction,
continuation or fix turn): `show` keeps the latest record per session with
`updates` counting replacements, and `events.jsonl` keeps every version.
An escalation starts a new session with its own record. A `close` event
updates the latest run record's `closed` field in place without counting an
update or changing its `first_seq`, `last_seq`, verdict or `cause`.

### `close`

```sh
task_state.py close --repo <owner>/<repo> --task <task> \
  --session <conversation_id> --closed "yes (<reason>)"   # or "no (<reason>)"
```

Records a dispatched worker session's close outcome on its latest run record,
per [`delegate` step 8](../../delegate/SKILL.md#8-report-and-clean-up).
`--closed` takes `yes (<reason>)` after `sys_session_close` closed the
session or `no (<reason>)` when the session stays open for a possible fix
cycle or correction or the close failed; the reason must be non-empty. It
refuses an undispatched session, a session with no run record, or a malformed
value, appending nothing. Repeated calls update `closed` without replacing
the run record, so turn ordering, verdict and `cause` are preserved.

### `escalation`

```sh
task_state.py escalation --repo <owner>/<repo> --task <task> \
  --from <agent> --to <agent> \
  --trigger second-fix-cycle|hard-at-intake|quota-fallback
```

Records one escalation and its trigger; `--from`/`--to` are roster agent
names as the run records give them. Record it before the dispatch it causes.
`second-fix-cycle` and `quota-fallback` need evidence recorded before the
escalation (see [`missing`](#missing)); `hard-at-intake` needs none.

### `hooks`

```sh
task_state.py hooks --repo <owner>/<repo> --task <task> \
  --step warm-up|commit --worktree <path> \
  (--unchanged | --changed <hook path> [--changed <hook path>]...)
```

Records the outcome of one step that runs the dev-environment prefix: a
warm-up of a fresh worktree or the commit, with shared hooks hashed before
and after per
[publishing](publishing.md#dev-environment-hook-rewrites). `--worktree` is
the worktree as the conductor names it (for example
`.worktrees/<task>-review-1`). `--unchanged` when the listings match, or one
`--changed` per hook path whose hash changed, appeared or disappeared
(duplicates once). Record every warm-up and commit, unchanged too; records
are appended, each step run gets its own, and `missing` does not require
them. A step with no record is reported as `not recorded`, never `none`.

### `head`

```sh
task_state.py head --repo <owner>/<repo> --task <task> --sha <sha> --tree <tree>
```

Records the final head SHA and its tree SHA; the latest record is final.

### `publish`

```sh
task_state.py publish --repo <owner>/<repo> --task <task> --pr <url> \
  --published-head <sha> --published-tree <tree> \
  --reviewed-head <sha> --reviewed-tree <tree>
```

Records the publication and compares published tree with reviewed tree (not
head SHAs). Exits 1 when they differ, after appending; record it only after
the tree verification in
[publishing](publishing.md#verify-by-tree-not-by-sha).

### `usage`

```sh
task_state.py usage --repo <owner>/<repo> --task <task> \
  --input - [--session <conversation_id>] <<'EOF'
<sys_session_get_info JSON, or its usage object>
EOF
```

Records the conductor session's own usage at publish as an append-only
event. Get the input from `sys_session_get_info(session_id=...,
include_usage=true)` and pass the whole JSON or its `usage` object on stdin
with `--input -`. The conductor session id is required: `--session`, or the
input's `session_id` when `--session` is absent.

The input is the session's running total (session plus sub-agents), so one
conductor session driving several tasks reports earlier tasks too. The
event keeps three views:

- `cumulative`: the raw snapshot, `total` and per-model `by_model` tokens
  (`tokens`, `in`, `out`, `cache_read`) and cost (`cost_usd`, or `null` when
  unpriced, hidden or 0) for the session so far;
- `baseline` and `segment`: the latest earlier snapshot of the same session
  in any task log of the repo with the most tokens this snapshot still
  contains, recorded as `task`, `at` and `tokens`, and this snapshot minus
  it. With no earlier snapshot (`baseline: null`, the usual one-task
  session) the segment is the whole snapshot. A cost difference is `null`
  when either side is unpriced; an earlier snapshot not contained here is
  not used and is named in `notes`;
- `total` and `by_model`: the task's own usage, the sum of every `usage`
  event's segment in this task. For each model, `by_model` also records
  `workers` (from the latest run record of every worker session) and
  `conductor` (task usage minus workers).

Fields that cannot be split are `null` and named in `notes` (unpriced model,
priced run-record line without a token breakdown, workers above task usage).
Usage between two snapshots belongs to the task that records the later one;
record usage whenever a task's work in the session ends (each publish, and
again after resumed work on a published task). Recording again appends a
later event; `show` exposes the latest.

### `show`

```sh
task_state.py show --repo <owner>/<repo> --task <task>
```

Replays `events.jsonl` into one JSON summary: `base`, `issue`, `inputs`,
`procedures`, `checks`, `operator_validations`, `runs` (one per session,
with `verdict`, `cause` and its run record fields including `closed`),
`escalations`, `hooks` (each in order with
`step`, `worktree`, `outcome`, `changed`), `base_syncs` (each in order with
`seq`, `branch`, `task_branch`, `base`, `previous`, `head`, `tree`,
`updated`) and `base_sync` (the latest, or null), `risk` (latest route
result with `base`, `snapshot`, `level`, `backup`, `rules`, `matched`),
`usage` (latest
event with `session`, `baseline`, `cumulative`, `total`, `by_model` including
`workers`/`conductor`, `notes`), `head`, `publish` and `events`. Exits 2 if
the task does not exist.

### `missing`

```sh
task_state.py missing --repo <owner>/<repo> --task <task>
```

Reports missing Evaluability-required fields for a task that reached a PR:

```json
{"repo": "owner/name", "task": "...", "reached_pr": true,
 "complete": false, "missing": ["..."]}
```

Exits 0 when complete, 1 when missing anything, 2 if the task does not
exist. It checks:

- base SHA and branch; frozen `issue.md` matching its sha256 with an
  included comments list; `implement` and `review` procedure paths and repo
  commits (and any recorded `validate`/`publish` procedure);
- at least one check with a command and exit status; every check has an
  exit status or deferral reason;
- a `base-sync` before the final review, and when any sync reported
  `updated: true`, a passing implement check, the last review session and
  any validation evidence (validate checks, validate runs,
  `operator-validation`) after the latest such sync; evidence recorded before
  an updating sync is not reused for the new tree, while an `updated: false`
  no-op sync does not stale it;
- every run record has all `AGENT-KIT-RUN` fields, valid `resolved` and
  `closed` (`yes (<reason>)` or `no (<reason>)`), phase, valid verdict for
  that phase, parseable `escalations`, and a valid `cause` only when the
  verdict is `BLOCKED`;
- every dispatched session has a run record and every run record belongs
  to a dispatched session; at least one `implement` and one `review`
  session; a `validate` session when validate checks exist, and a validate
  check or `operator-validation` record when a validate session exists;
- operator records: role `operator`, command, exit status and head SHA;
- review after the last change: the last review session is dispatched
  after the latest implement run, has verdict `APPROVE`, and at publication
  its run record's `repo:` head equals the reviewed head;
- escalations agree both ways: each escalation has a trigger in the
  vocabulary (`second-fix-cycle`, `hard-at-intake`, `quota-fallback`), an
  implement session of its `--to` agent dispatched after it, and that agent's
  run record lists it; each listed escalation has a matching event;
  `second-fix-cycle` has prior evidence of two fix-cycle triggers, counting
  `REQUEST_CHANGES` reviews and distinct `--head` values of failed implement
  checks; `quota-fallback` has an implement session of its `--from` agent
  dispatched before it whose run record is `BLOCKED` with cause
  `quota-exhausted`; `hard-at-intake` needs none;
- final head SHA and tree; publication PR URL, published/reviewed
  head/tree, `tree_match` true, reviewed tree equal to final head tree;
- a conductor `usage` event for a published task.
