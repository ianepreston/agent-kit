# Batch queue and state (`scripts/batch_state.py`)

The conductor records a factory batch in agent-kit's checkout, outside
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
  [--child-cap <max-running>] [--pair <A>,<B>]... \
  --supervisor <supervisor-session>
```

- `--issue` repeats in plan and triage order. Issue numbers must be positive
  integers, unique and no more than `--cap` issues long.
- `--cap` is the batch cap: a positive integer bounding the planned issue list.
  There is no command to add an issue later; a larger batch is a new batch.
- `--child-cap` is the child cap: the maximum number of issues `running` at
  once. It defaults to 1, or to 2 when at least one `--pair` is given; an
  explicit value must be a positive integer and at least 2 when pairs are
  named.
- `--pair` records one pair of planned issues the user named to run in
  parallel; repeat it for more pairs. Each side must be a planned issue, the
  pair must be two different issues, and duplicate pairs are refused. Pairing
  is recorded only at intake: `claim` and `resume` allow a second running
  issue only when it is paired with every other running issue and the child
  cap is not exceeded. The state log never invents a pair.
- `--supervisor` is the current supervisor conversation id (one word).
- `init` refuses an already initialized batch, a missing issue list, duplicate
  or non-positive issue numbers, a non-positive cap or child cap, a list
  longer than the cap, bad pairs and a bad repo/batch/session name.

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
- a claim while the child cap is reached, or while another issue is `running`
  and the new issue is not paired with every running issue. With the default
  child cap 1 the batch is serial: at most one `running` issue at a time. With
  recorded pairs and a child cap of 2 or more, paired issues run in parallel
  up to the cap;
- a bad `--task` name.

The batch cap bounds the plan; claims are bounded by the planned issues and
the child cap. Slots and build grants are separate claims below.

## Slots, build claim and validation

Besides issue claims, the batch has exactly one `build` slot and one
`validation` slot, recorded as append-only `slot-claim` and `slot-release`
events and exposed as `slots` and `slot_history` by `show`. A slot is held
for one claimed issue by the supervisor that claimed it, across worker
sessions and supervisor restarts. Slots are not reentrant and are never
released by age.

```sh
batch_state.py slot-claim --slot build|validation --issue <N> \
  [--note "<what the slot is for>"]
batch_state.py slot-release --slot build|validation --issue <N> \
  --evidence "<what confirms the release rule>" \
  (--evidence-passed | --operator-confirmed | nothing for build)
batch_state.py build-grant --issue <N> --manifest <path> \
  --command "<exact run command with allowed wrappers>"
```

- `slot-claim` refuses an issue that is not claimed, an unclaimed/queued/done/
  skipped issue, and a slot already held by any issue or supervisor.
- `build` is the one expensive-command slot across the batch; only the current
  supervisor claims and releases it. `build-grant` requires the build slot
  held for that issue by the current supervisor, reads the manifest's
  `claims.build` globs and excludes, strips allowed leading `cd <dir> &&`,
  `timeout <seconds>` and `dev_environment.command_prefix` wrappers to match
  the bare command, records a `build-grant` event with the bare `command`, exact `run`
  string, wrappers and matched pattern, and exits 2 without recording when the
  bare command is outside `claims.build` or excluded, or is covered but not in
  the one-command
  [grantable form](build-claim.md#compound-commands-and-the-grantable-form).
  `slot-release --slot build` needs non-empty `--evidence` that the command
  exited and records `mode: command-exited`; after a takeover the current
  supervisor may release it only on that evidence (for example runtime
  termination or a report), never by age.
- `validation` serializes live validation across the batch: hold it through
  the validate driver and its observation period ([validation](validation.md)).
  `slot-release --slot validation` needs exactly one of:
  `--evidence-passed`, allowed only to the same supervisor that claimed it,
  for evidence that the required checks and observation passed; or
  `--operator-confirmed`, allowed to any current supervisor, when the user or
  operator confirmed the host is safe to reuse. A supervisor that took over
  cannot use `--evidence-passed` for the previous holder's claim.
- `show` lists active slots under `slots` (`build` and `validation`, each
  `null` or `{slot, issue, claimed_by, claimed_at, note?}`) and every slot
  event in `slot_history`; `missing` reports any still-held slot as a gap.

`build-grant` is the covered-command grant: its printed JSON names the issue,
the bare matched `command`, its proposed exact `run` string with any cd,
timeout or prefix wrappers, and the matching pattern for the packet of a worker
dispatched under the claim. That exact `run` string is the only covered
command the worker may run, while the claim is held; a covered variant or
different wrapper needs its own grant, and a worker without a grant runs no
covered command ([build claim](build-claim.md#in-every-packet)). Commands
outside `claims.build` need no grant, and `build-grant` refuses them.

## Status transitions

A `running` issue occupies one of the child-cap lanes (one lane by default;
paired issues may occupy up to the child cap). Releasing a lane lets the loop
claim the next queued issue, or a paired issue within the cap.

### stop

```sh
batch_state.py stop --issue <N> \
  --status awaiting_decision|awaiting_manual|blocked \
  --resume-condition "<condition>"
```

Allowed from `queued`, `running` or `published`; refused from a stopped
status, `done` or `skipped`. `--resume-condition` must be non-empty. The
condition is stored with the stop and is required before a resume. The stop
event also records the issue's pre-stop status (`from`: `queued`, `running`
or `published`), shown as `stopped_from` while the issue is stopped. Stopping
a `queued` issue is for a dependency or overlap on an unmerged PR from the
batch ([factory step 2](../../SKILL.md#2-paired-phase-loop)): any batch issue
with a recorded PR whose latest reconciled state is not `merged`, whatever
its issue status (including `done` with a deferred or declined merge, and
`skipped` from `published`); read and record a missing `pr-state` first, as
an unrecorded state is not evidence of merge. It leaves the issue unclaimed
with no task and records a resume condition naming that PR.

### resume

```sh
batch_state.py resume --issue <N>
```

Allowed only from `awaiting_decision`, `awaiting_manual` or `blocked`. It
refuses a status that is not stopped and an issue with no recorded resume
condition. Resume restores the pre-stop status recorded on the stop and
records it on the resume event (`status`):

- An issue stopped while `queued` becomes `queued` again without taking a
  child-cap lane or needing a task, so the loop can claim it once its
  recorded condition (for example the earlier PR merged) is met.
- An issue stopped while `running` becomes `running` again. This resume is
  refused while the child cap is reached or it is not paired with every other
  running issue.
- An issue stopped while `published` becomes `published` again, with its PR
  URL and published head unchanged, so it returns to the ready-to-merge gate
  (`pr-state`, `evidence`, `ready`, `done`) without republishing. It does not
  occupy a child-cap lane, so this resume is allowed while another issue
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
`cap`, `child_cap`, `pairs`, `issue_order`, `issues` (per issue: `status`,
`claim`, `task`, `claimed_by`, `claimed_at`, `resume_condition`,
`last_resume_condition`, `stopped_from`, `pr`, `published_head`, `done_note`,
`skip_reason` and related fields), `supervisor`, `takeovers`, `pr_states`,
`evidence`, `slots` (current `build`/`validation` holders or `null`),
`slot_history`, `build_grants`, `usage` (the latest usage event with `total`,
`by_model` including `workers` and `conductor`, and `notes`) and the list of
event types seen. Exits 2 if the batch does not exist.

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
  condition; an issue stopped from `queued` needs no task name;
- a claimed issue missing its task name;
- a `published` issue as not done, and any missing/failed ready-to-merge
  evidence at its published head (the same check `ready` runs with the default
  required conditions, prefixed `ready-to-merge:`);
- a `published` or `done` issue missing its recorded PR URL or published head,
  and a `done` issue with no publication record;
- a `skipped` issue with no reason;
- any `build` or `validation` slot still held, with its issue and holder.
