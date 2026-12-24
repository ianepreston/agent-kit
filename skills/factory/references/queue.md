# Batch queue and state (`scripts/batch_state.py`)

The conductor records a serial factory batch in agent-kit's checkout, outside
the target repo and its worktree:

```text
<agent-kit>/state/batches/<owner>/<repo>/<batch>/
  events.jsonl    append-only event log, one JSON object per line
```

`<owner>` and `<repo>` are lowercased and nested so `a-b/c` and `a/b-c` cannot
collide. `state/` is git-ignored in agent-kit. The conductor's file-writing
tools are denied, so it records state only by running the script from its
shell. Call the agent-kit checkout `<kit>` (the path in the conductor's
prompt) and run:

```sh
python3 "<kit>/scripts/batch_state.py" <command> --repo <owner>/<repo> \
  --batch <batch> ...
```

All commands accept `--root <dir>` (default `<agent-kit>/state/batches`) for
tests. The script uses only the Python 3 standard library. Never edit
`events.jsonl` by hand, and never put credentials, secrets or personal data in
it.

## Plan metadata and the cap

`init` records the plan once:

```sh
batch_state.py init --repo <owner>/<repo> --batch <batch> \
  --cap <max-issues> --issue <N1> --issue <N2> ... \
  --supervisor <supervisor-session>
```

- `--issue` repeats in plan and triage order. Issue numbers must be positive
  integers, unique and no more than `--cap` issues long.
- `--cap` is the batch cap: a positive integer bounding the planned issue list.
  There is no command to add an issue later; a larger batch is a new batch.
- `--supervisor` is the current supervisor conversation id (one word).
- `init` refuses an already initialized batch, a missing issue list, duplicate
  or non-positive issue numbers, a non-positive cap, a list longer than the
  cap and a bad repo/batch/session name.

A batch's issues have statuses `queued`, `running`, `awaiting_decision`,
`awaiting_manual`, `blocked`, `published`, `done` and `skipped`. Only `done`
and `skipped` are terminal for the completeness check.

## Issue claims

Every claimed issue is identified by its claim key `issue:<N>` and the
issue-pipeline task name used for its task state:

```sh
batch_state.py claim --issue <N> --task <task>
```

`claim` moves a `queued` issue to `running` and records `issue:<N>`, the
`--task` name, the current supervisor session and the timestamp. It refuses:

- an issue not in the batch plan;
- an already claimed issue (any status other than `queued`, including
  `skipped`);
- a skipped issue;
- a claim while another issue is `running` (the batch is serial: at most one
  `running` issue at a time);
- a bad `--task` name.

The batch cap bounds the plan; claims are bounded by the planned issues. There
are no worker tokens, slots or build claims in this state.

## Status transitions

`running` is the only status that occupies the serial active slot. Releasing
it lets the loop claim the next queued issue.

### stop

```sh
batch_state.py stop --issue <N> \
  --status awaiting_decision|awaiting_manual|blocked \
  --resume-condition "<condition>"
```

Allowed from `running` or `published`; refused from `queued`, a stopped status,
`done` or `skipped`. `--resume-condition` must be non-empty. The condition is
stored with the stop and is required before a resume. The stop event also
records the issue's pre-stop status (`from`: `running` or `published`), shown
as `stopped_from` while the issue is stopped.

### resume

```sh
batch_state.py resume --issue <N>
```

Allowed only from `awaiting_decision`, `awaiting_manual` or `blocked`. It
refuses a status that is not stopped and an issue with no recorded resume
condition. Resume restores the pre-stop status recorded on the stop and
records it on the resume event (`status`):

- An issue stopped while `running` becomes `running` again. This resume is
  refused while another issue is `running`.
- An issue stopped while `published` becomes `published` again, with its PR
  URL and published head unchanged, so it returns to the ready-to-merge gate
  (`pr-state`, `evidence`, `ready`, `done`) without republishing. It does not
  occupy the serial active slot, so this resume is allowed while another issue
  is `running`. It is refused if the log has no published head for the issue.

The condition used is kept as `last_resume_condition`.

### publish

```sh
batch_state.py publish --issue <N> --pr <pr-url> --head <published-head-sha>
```

Allowed from `running`; refused otherwise. `--head` must be a full 40-hex
commit SHA. It records the PR URL and published head and moves the issue to
`published`.

### done

```sh
batch_state.py done --issue <N> [--note "<note>"]
```

Allowed from `published`; refused otherwise. Marks the issue complete (for
example the ready-to-merge gate passed or PR-state reconcile shows it merged).

### skip

```sh
batch_state.py skip --issue <N> --reason "<reason>"
```

Allowed from `queued`, a stopped status or `published`; refused from
`running`, `done` and `skipped`. `--reason` must be non-empty.

## Supervisor takeover

```sh
batch_state.py takeover --session <new-session> [--note "<reason>"]
```

Records a new supervisor conversation id, its predecessor and an optional
note. It refuses the session already recorded as supervisor and a session id
that is not one word. Later claim, stop, resume, publish, done, skip, PR-state
and evidence events record the current supervisor as their session. See
[resume](resume.md#takeover-and-reconciliation) for the reconciliation steps
that accompany a takeover.

## PR state from `gh`

```sh
batch_state.py pr-state --issue <N> --pr <pr-url> \
  --state open|merged|closed --head <pr-head-sha> [--note "<text>"]
```

Records input read from `gh pr view` for an issue that already has a published
PR. The URL must match the issue's recorded PR, the state is normalized to
lowercase (`open`, `merged` or `closed`) and the head is a full 40-hex SHA.
It records history; the latest entry is the reconciled state. The command does
not change the issue status by itself. See [resume](resume.md#takeover-and-reconciliation).

## Ready-to-merge evidence per head SHA

```sh
batch_state.py evidence --issue <N> --head <published-head-sha> \
  --condition <name> --status pass|fail --detail "<what was observed>" \
  [--qualifier "<note>"]
```

Allowed only for a `published` issue and only at its recorded published head.
`--condition` is a one-word identifier (for example `ci`, `generated`,
`affected` or a repo-specific extra condition), `--detail` is non-empty
evidence text and `--qualifier` is optional. The latest entry for a condition
at that head wins; a later `fail` overrides an earlier `pass`. Qualifiers are
recorded with the evidence and never turn a fail or missing condition into a
pass. See [ready-to-merge](ready-to-merge.md).

## `ready`

```sh
batch_state.py ready --issue <N> --head <published-head-sha> \
  [--require <condition>]...
```

Evaluates the batch-side ready-to-merge gate for that issue and head, printing
JSON with `ready`, `required`, `missing` and the latest `evidence` at that
head. Without `--require`, the required conditions are `ci`, `generated` and
`affected`. It exits 0 when ready, 1 when any gap is missing (closed PR, head
mismatch, missing or failed evidence) and 2 on invalid arguments or unknown
issues. It does not replace the task-state publication/review/validation check
in [ready-to-merge](ready-to-merge.md).

## `usage`

```sh
batch_state.py usage --repo <owner>/<repo> --batch <batch> \
  --input - [--tasks-root <task-state-root>] <<'EOF'
<sys_session_get_info JSON, or its usage object>
EOF
```

Records the supervisor session's usage at batch handoff as a `usage` event
with the same `total`, `by_model` (per-model `workers` and `conductor` split)
and `notes` shape as [task state's `usage`](../../issue-pipeline/references/state.md#usage).
Its `total` is the whole supervisor session so far (session plus
sub-agents), covering every task the session drove; the per-task share is
in each task's own `usage` event. It reads the claimed issues' task logs under `--tasks-root` (default
`<root>/../tasks`, which for the default root is `<agent-kit>/state/tasks`),
takes the latest run record per worker session, and subtracts their usage
from the session total per model. A claimed issue with no readable task log
is named in `notes`, and the conductor share is computed from the workers
that were found. Unpriced models and priced run-record lines without a token
breakdown leave the affected conductor field `null` with a note saying it
cannot be split. Recording it again appends a later event; `show` exposes the
latest.

## `show`

```sh
batch_state.py show --repo <owner>/<repo> --batch <batch>
```

Replays `events.jsonl` into one JSON summary: `state_dir`, `repo`, `batch`,
`cap`, `issue_order`, `issues` (per issue: `status`, `claim`, `task`,
`claimed_by`, `claimed_at`, `resume_condition`, `last_resume_condition`,
`stopped_from`, `pr`, `published_head`, `done_note`, `skip_reason` and related fields),
`supervisor`, `takeovers`, `pr_states`, `evidence`, `usage` (the latest usage
event with `total`, `by_model` including `workers` and `conductor`, and
`notes`) and the list of event types seen. Exits 2 if the batch does not
exist.

## `missing`

```sh
batch_state.py missing --repo <owner>/<repo> --batch <batch>
```

Reports the gaps a partial run leaves. Prints JSON:

```json
{"repo": "owner/name", "batch": "...", "complete": false,
 "issues": {"1": "awaiting_decision"},
 "missing": ["..."]}
```

It exits 0 when nothing is missing, 1 when gaps remain and 2 if the batch does
not exist or its log is corrupt. It reports:

- a missing cap, issue list or supervisor session;
- `queued` issues not claimed;
- a `running` issue (not published or stopped);
- a stopped issue (`awaiting_decision`, `awaiting_manual` or `blocked`) with
  its recorded resume condition, or the gap that it has no recorded resume
  condition;
- a claimed issue missing its task name;
- a `published` issue as not done, and any missing/failed ready-to-merge
  evidence at its published head (the same check `ready` runs with the default
  required conditions, prefixed `ready-to-merge:`);
- a `published` or `done` issue missing its recorded PR URL or published head,
  and a `done` issue with no publication record;
- a `skipped` issue with no reason.
