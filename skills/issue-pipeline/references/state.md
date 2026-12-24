# Task state (`scripts/task_state.py`)

The conductor records issue-pipeline task state in agent-kit's checkout,
outside the target repo and its worktree:

```text
<agent-kit>/state/tasks/<owner>/<repo>/<task>/
  events.jsonl    append-only event log, one JSON object per line
  issue.md        the frozen issue text and design-changing comments
```

`<owner>` and `<repo>` are lowercased (GitHub names are case-insensitive)
and nested rather than joined, so `a-b/c` and `a/b-c` cannot collide.
`state/` is git-ignored in agent-kit. The conductor's file-writing tools are
denied, so it records state only by running the script from its shell. The
kit checkout path is rendered into the conductor's prompt by `install`; use
that path for `<kit>`. Never edit `events.jsonl` by hand, and never put
credentials, secret values or private logs in it.

Every command that takes text (`freeze-issue`, `run`, `usage`) reads it from
stdin with `--input -`, because the conductor cannot write a file. Feed it with
a quoted heredoc (`<<'EOF'`, so the shell expands nothing: a `$0.12` in a
`usage:` line stays as written) whose delimiter does not occur in the text, or
with a pipe from `gh ... --jq` or a tool result.

Run from any target repo:

```sh
kit=<agent-kit checkout path from your prompt>
python3 "$kit/scripts/task_state.py" <command> --repo <owner>/<repo> --task <task> ...
```

`<task>` is a short name for the task, for example `issue-<N>` or the task
branch slug; use the same value in every command. `--repo` is `owner/name`.
All commands accept `--root <dir>` (default: `<agent-kit>/state/tasks`) for
tests. The script uses only the Python 3 standard library.

## Commands

### `init`

```sh
task_state.py init --repo <owner>/<repo> --task <task> \
  [--base-branch <branch> --base-sha <sha>]
```

Creates the task directory and `events.jsonl`. Refuses an already
initialized task: to continue a task use its existing state (`show`); to
start over, use a new task name (see
[reruns](../SKILL.md#reruns-resume-or-start-over)). With `--base-branch` and
`--base-sha`, also records the base (both or neither).

### `base`

```sh
task_state.py base --repo <owner>/<repo> --task <task> \
  --branch <default-branch> --sha <origin-default-sha>
```

Records the base branch and the freshly fetched base SHA. Refuses to change
a base already recorded.

### `freeze-issue`

```sh
task_state.py freeze-issue --repo <owner>/<repo> --task <task> \
  --input <file or -> [--source <issue-url>] [--comment <id>]...
```

Copies the assembled frozen issue text into `issue.md`, computes its
SHA-256, and records the sha256, source and the list of included comment
identifiers (repeat `--comment`; none is recorded as an empty list). The
conductor passes `--input -` and feeds stdin (a file path also works, for
tests). The input is the issue body plus the design-changing comments
selected at intake, verbatim. Re-freezing with different content is
refused; identical content is idempotent.

### `inputs`

```sh
task_state.py inputs --repo <owner>/<repo> --task <task> \
  --dir <checkout>/.worktrees/<task>.inputs
```

Copies the frozen `issue.md` to `<dir>/issue.md` for workers, after
checking it still matches its recorded sha256, records the copy's path, and
prints `{"file": ..., "sha256": ...}`. Workers run in the target checkout,
and an opencode-native worker's directory gate can refuse a path outside it,
so the worker copy lives inside the checkout but outside every tracked tree (`.worktrees/` is git-ignored in
target repos). Worker report files live in the same directory as
`.worktrees/<task>.inputs/<session>-report.md`
([report contract](../../delegate/references/report.md#report-file)); `inputs`
creates the directory and leaves report files alone. The task state's
`issue.md` stays the canonical copy. Running `inputs` again with the same
content is a no-op; a copy that differs is refused.

### `procedure`

```sh
task_state.py procedure --repo <owner>/<repo> --task <task> \
  --phase implement|review|validate|publish --path <path> --repo-commit <sha>
```

Records the resolved procedure path (repo-relative) and the target repo
commit (a 7-40 character hex SHA, not a branch name) it was read at: the
base SHA, since every worker reads its procedure from the procedure
worktree at the base commit.

### `check`

```sh
task_state.py check --repo <owner>/<repo> --task <task> \
  [--session <conversation_id>] \
  [--phase implement|review|validate|publish] --command <exact command> \
  (--exit <n> | --deferred <reason>) [--expect <m>] \
  [--timeout <seconds>] [--agent <dispatched agent>] [--head <sha>]
```

Records one check command with its real exit status, an expected passing exit
status (`--expect`, default 0), and the derived `passed` flag (the exit
status equals the expected status). Pass `--expect <m>` when the worker's
`checks:` line has the `(expected <m>)` suffix for a check whose passing exit
status is nonzero; a check whose exit matches its expected status passes and
one that differs fails. Or record `--deferred <reason>` for a
`checks: <command> => deferred: <reason>` line (a check not run; it is not a
pass and cannot take `--expect`). Record every check a worker reports in its
`FACTORY-REPORT` and every check the conductor runs (for example
`git diff --check` at publish). `run --from-report <path> --import-checks`
imports the report's `checks:` lines as check records for that session
without retyping, per [run](#run); use `check --session` for a check not
coming from a report. A timeout (124) is a failed check unless 124
is its expected status; record it. Give each implement turn's checks `--head
<snapshot of that turn>`: `missing` counts failed implement checks once per
distinct `--head` when it looks for a `second-fix-cycle` (checks without
`--head` count as one). Records written without `expected` replay with an
expected status of 0.

For a worker-reported check, pass `--session <conversation_id>`: the check
record takes that dispatched session's agent, phase and conversation id from
its `dispatch` record. An undispatched conversation id is refused. A given
`--agent` or `--phase` must agree with the dispatch record and is refused
otherwise; nothing is appended on refusal. Without `--session`, `--agent`
must be the exact name of an agent of some dispatched session in the task
(roster name, with any suffix), and an undispatched name is refused. Checks
with neither `--agent` nor `--session` (for example conductor-run checks such
as `git diff --check` at publish) need no dispatch record.

### `operator-validation`

```sh
task_state.py operator-validation --repo <owner>/<repo> --task <task> \
  --command <exact command> --exit <n> --head <sha> [--note <text>]
```

Records a validation command the operator ran outside a worker session, as a
distinct `operator-validation` event (not a `check` record): role `operator`,
the exact command, its real exit status, the head SHA it ran at and an optional
note. Put no personal data (names, accounts, contact details) in the note; who
ran it is the `operator` role. The conductor records it when the user reports
the result of a command a worker could not run or a denied action. It is
validation evidence in `missing`: a validate session with an
`operator-validation` record needs no validate check, while a recorded validate
check still needs its validate session. Publication still requires the
validation to have passed (exit 0).

### `dispatch`

```sh
task_state.py dispatch --repo <owner>/<repo> --task <task> \
  --session <conversation_id> --agent <roster agent name> \
  --phase implement|review|validate --title <title>
```

Records one worker session. Run it right after `sys_session_create`
returns, before the first `sys_session_send`, with the returned
`conversation_id`, the roster agent name (with any suffix, as the run
record's `agent:` field will give it), the phase the session is for and its
title. Running it again for the same conversation id with the same values
is a no-op; different values are refused. Every dispatched session must
get a run record, and `run` refuses a record for a session that was not
dispatched; this is how `missing` knows every session the task had.
### `run`

```sh
task_state.py run --repo <owner>/<repo> --task <task> \
  --from-report <report-path> --import-checks [--head <snapshot>] \
  --input - <<'EOF'
AGENT-KIT-RUN
...
END-AGENT-KIT-RUN
EOF
```

(`--field KEY=VALUE`, repeated for every field, is the alternative to
`--input`.) The worker's report file holds its report body and
`FACTORY-REPORT` block; the `AGENT-KIT-RUN` block is conductor-built from the
session, packet and base-checkout check
([run record](../../delegate/references/report.md#run-record)). The session
(the conversation id, the first word of `session:`) must have a `dispatch`
record, the record's `agent:` name must match the dispatched agent, and the
phase comes from the dispatch.

With `--from-report <path>` the command reads the worker's report file,
parses the last `FACTORY-REPORT` block ([report
contract](../../delegate/references/report.md#factory-report)) and validates
it: every required field (`role`, `head`, `pr`, at least one `checks:` line,
`verdict`, `still-running`), its `END-FACTORY-REPORT` line with no content
after it, no unknown or duplicate fields, valid `checks:` line syntax, a role
matching the session's phase, a `head` that is a commit SHA or `none` (a
review report names a SHA), and a verdict valid for the role. It takes the
verdict from the report, so `--verdict` is not retyped; with both,
`--verdict` must agree with the report. When the report's `head` names a
SHA, it must equal the `head` in the run record's `repo:` line
(case-insensitive). A report `head: none` is not compared: an implementer
handing off uncommitted edits reports `none` while the run record's `repo:`
head is the conductor's snapshot. A review report always names a SHA, so it
is always compared. The command refuses a malformed or incomplete report, or
a disagreement, with a clear error and exit 2, appending nothing. A missing report file or a malformed
report is treated as a missing report per `delegate` step 6.

`--import-checks` (which requires `--from-report`) appends one `check` event
per report `checks:` line for the same session: `checks: none` appends none,
`<command> => exit <n>` records exit `<n>` with expected 0,
`(expected <m>)` records expected `<m>`, and `<command> => deferred:
<reason>` records a deferred check (`passed: false`). `--head <snapshot>`
with `--import-checks` sets the head on every imported check (needed for
implement turns, as in [check](#check)). Pass `--import-checks` only on the
first `run` for each new report: recording the same report again with it
appends its checks a second time.

Without `--from-report`, `--verdict` is required and is checked against
[the report contract](../../delegate/references/report.md#factory-report):
`APPROVE`, `REQUEST_CHANGES` or `BLOCKED` for a review session; `DONE` or
`BLOCKED` for an implement or validate session. Use it when a session ends
with no report file, with `--verdict BLOCKED`.

Parses the last `AGENT-KIT-RUN` block (fields from
[the run record](../../delegate/references/report.md#run-record)) and
appends it. There is one run record per worker **session**, as `delegate`
defines it: record it after the session's first collected report, and
record it again after every later turn of the same session (a correction,
a continuation, a fix turn: its usage and verdict change). The latest record
of an implement session marks the final implement turn, so record it before
the next review is dispatched. `show` keys runs by the session's
conversation id (the first word of `session`) and keeps the latest record
for each, with `updates` counting the replaced ones; `events.jsonl` keeps
every version. An escalation starts a new session, so it gets its own
record. Every field is required: `task`, `session`, `agent`,
`agent-kit`, `intended`, `resolved`, `usage`, `mismatch`, `procedure`,
`repo`, `refs`, `corrections`, `base-checkout`, `escalations`. `resolved`
must have the form `<harness> <model> effort <effort>`; those values come
from the session's own info (`sys_session_get_info`), not from the tier
file. `escalations` must be `none` or `<from> -> <to>: <trigger>; ...`; the
escalated-to session's record lists the escalation that started it. Every
dispatched session still needs its run record, and `missing` reports any
without one.

### `escalation`

```sh
task_state.py escalation --repo <owner>/<repo> --task <task> \
  --from <agent> --to <agent> \
  --trigger check-failing|blocking-finding|second-fix-cycle|hard-at-intake
```

Records one escalation with its trigger. Record it before the dispatch it
causes. Record every move from `builder` to `builder-strong` and the
trigger that caused it. `--from` and `--to` are the agent names exactly as
the run records' `agent:` field gives them (the roster names, with any
suffix), so `missing` can match the escalation to the sessions. Each
trigger except `hard-at-intake` needs evidence recorded before the
escalation (see `missing`).

### `hooks`

```sh
task_state.py hooks --repo <owner>/<repo> --task <task> \
  --step warm-up|commit --worktree <path> \
  (--unchanged | --changed <hook path> [--changed <hook path>]...)
```

Records the outcome of one conductor step that runs the dev-environment
prefix: a `warm-up` of a fresh worktree or the `commit`, with the shared git
hooks hashed before and after it per
[publishing](publishing.md#dev-environment-hook-rewrites). `--worktree` is
the worktree the step ran in, as the conductor names it (for example
`.worktrees/<task>-review-1`). Give `--unchanged` when the two hash
listings match, or one `--changed` per hook path whose hash changed,
appeared or disappeared (duplicates are recorded once). Exactly one of the
two is required, and empty paths are refused. Record every warm-up and
commit, unchanged ones too, right after the after-hash: a resuming
conductor rebuilds the final report and PR body's hooks field from these
records alone. Records are appended, one per step run; a step run again (a
second commit, a warm-up redone after a resume) gets its own record.
`missing` does not require them: whether a warm-up ran depends on the
manifest, which task state does not read. A step with no record is
reported as not recorded, never as `none`
([PR body](publishing.md#open-the-pr)).

### `head`

```sh
task_state.py head --repo <owner>/<repo> --task <task> --sha <sha> --tree <tree>
```

Records the final head SHA and its tree SHA. The latest record is the
final head.

### `publish`

```sh
task_state.py publish --repo <owner>/<repo> --task <task> --pr <url> \
  --published-head <sha> --published-tree <tree> \
  --reviewed-head <sha> --reviewed-tree <tree>
```

Records the publication. It computes `tree_match` by comparing the
published tree with the reviewed tree, not the head SHAs; the command exits
1 when they differ (the record is still appended). Record this only after
the verification commands in
[publication](publishing.md#verify-by-tree-not-by-sha).

### `usage`

```sh
task_state.py usage --repo <owner>/<repo> --task <task> \
  --input - [--session <conversation_id>] <<'EOF'
<sys_session_get_info JSON, or its usage object>
EOF
```

Records the conductor session's own usage as an append-only `usage` event.
Record it at publish, after `task_state publish`. Get the input from
`sys_session_get_info(session_id=..., include_usage=true)` and pass the whole
JSON or just its `usage` object on stdin with `--input -` (a file path also
works, for tests). The conductor session id is required: `--session`, or the
input's `session_id` when `--session` is absent.

The input is the session's running total (the session plus its sub-agents)
from its start, so one conductor session that drives several tasks in turn
(a factory batch) reports every earlier task in it too. The event therefore
keeps three views:

- `cumulative`: the raw snapshot, `total` and per-model `by_model` tokens
  (`tokens`, `in`, `out`, `cache_read`) and cost (`cost_usd`, or `null` when
  the model is unpriced, hidden or cost 0) for the session so far.
- `baseline` and `segment`: the latest earlier snapshot of the same session
  in any task log of the repo (this task's included), found as the one with
  the most tokens that this snapshot still contains, recorded as `task`, `at`
  and `tokens`; and this snapshot minus it. With no earlier snapshot
  (`baseline: null`, the usual standalone run of one task per session) the
  segment is the whole snapshot. A cost difference is `null` when either side
  is unpriced. An earlier snapshot of the session that this one does not
  contain is not used and is named in `notes`.
- `total` and `by_model`: the task's own usage, the sum of the segments of
  every `usage` event in this task. For each model `by_model` also records
  `workers` (summed from the latest run record of every worker session in
  the task) and `conductor` (the task's usage minus its workers).

A field that cannot be split is `null` and named in `notes`: an unpriced
model has no conductor cost share, a priced run-record line has no token
breakdown so conductor tokens cannot be split, and worker usage above the
task's usage is reported instead of going negative. Usage between two
snapshots belongs to the task that records the later one, so record usage
whenever a task's work in the session ends (each publish, and again after
resumed work on an already published task). Recording it again appends a
later event; `show` exposes the latest.

### `show`

```sh
task_state.py show --repo <owner>/<repo> --task <task>
```

Replays `events.jsonl` into one JSON summary: `base`, `issue`, `inputs`,
`procedures`, `checks`, `operator_validations`, `runs` (one per session),
`escalations`, `hooks` (every hooks record in order, with `step`,
`worktree`, `outcome` and `changed` paths), `usage` (the latest usage event,
with `session`, `baseline`, `cumulative`, the task's `total` and `by_model`
including `workers` and `conductor`, and `notes`),
`head`, `publish`, plus the list of event types seen. Exits 2 if the task does
not exist.

### `missing`

```sh
task_state.py missing --repo <owner>/<repo> --task <task>
```

Reports which Evaluability-required fields are still missing for a task
that reached a PR. Prints JSON:

```json
{"repo": "owner/name", "task": "...", "reached_pr": true,
 "complete": false, "missing": ["..."]}
```

Exits 0 when nothing is missing and 1 when something is missing. A task
that does not exist is an error like any other: exit 2 with the reason on
stderr and no JSON. It checks:

- base SHA and base branch;
- frozen `issue.md` present, matching its recorded sha256, with an included
  comments list;
- `implement` and `review` procedure paths with the repo commit they were
  read at (and any recorded `validate`/`publish` procedure has both);
- at least one check with a command and exit status, and every check has an
  exit status or a deferral reason (a deferred check has `passed: false`);
- every run record has all `AGENT-KIT-RUN` fields, `resolved` harness,
  model and effort, a phase, a verdict valid for that phase, and a
  parseable `escalations` field;
- sessions: every dispatched session has a run record and every run record
  belongs to a dispatched session (matched by conversation id); at least
  one `implement` and one `review` session; a `validate` session whenever a
  `validate` check is recorded, and a `validate` check or an
  `operator-validation` record whenever a `validate` session is recorded;
- operator-run validation records: role `operator`, command, exit status and
  head SHA (the note is optional);
- review after the last change: the last review session is dispatched
  after the latest implement run record, its verdict is `APPROVE`, and at
  publication its run record's `repo:` head is the publication's reviewed
  head;
- escalations agree both ways: every escalation event has a trigger, an
  `implement` session of its `--to` agent is dispatched after it, and that
  agent's run record lists it in `escalations`; every escalation a run
  record lists has a matching escalation event (same from, to and trigger);
- each escalation's trigger is shown by what was recorded before it:
  - `blocking-finding`: a review session dispatched before it whose
    verdict is `REQUEST_CHANGES`;
  - `check-failing`: a failed (not `passed`: exit status differs from its
    expected status) implement check;
  - `second-fix-cycle`: at least two fix-cycle triggers, counting each
    `REQUEST_CHANGES` review session and each distinct `--head` among
    failed implement checks;
  - `hard-at-intake`: none needed (the user said so at intake);
- final head SHA and tree;
- publication PR URL, published head/tree, reviewed head/tree, tree match
  true, and a reviewed tree equal to the final head tree;
- a conductor usage event at publish: a published task with no `usage` event
  is missing it (`task_state.py usage`).
