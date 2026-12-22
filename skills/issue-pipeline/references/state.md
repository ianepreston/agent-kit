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

Every command that takes text (`freeze-issue`, `run`) reads it from stdin
with `--input -`, because the conductor cannot write a file. Feed it with a
quoted heredoc (`<<'EOF'`, so the shell expands nothing: a `$0.12` in a
`usage:` line stays as written) whose delimiter does not occur in the text,
or with a pipe from `gh ... --jq`.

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
so the worker copy lives inside the checkout but outside every tracked tree
(`.worktrees/` is git-ignored in target repos). The task state's `issue.md`
stays the canonical copy. Running it again with the same content is a
no-op; a copy that differs is refused.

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
  [--phase implement|review|validate|publish] --command <exact command> \
  (--exit <n> | --deferred <reason>) \
  [--timeout <seconds>] [--agent <role>] [--head <sha>]
```

Records one check command with its real exit status, or with
`--deferred <reason>` for a `checks: <command> => deferred: <reason>` line
(a check not run; it is not a pass). Record every check a worker reports in
its `FACTORY-REPORT` and every check the conductor runs (for example
`git diff --check` at publish). A timeout (124) is a failed check; record
it.

### `run`

```sh
task_state.py run --repo <owner>/<repo> --task <task> \
  --phase implement|review|validate --input - <<'EOF'
AGENT-KIT-RUN
...
END-AGENT-KIT-RUN
EOF
```

(`--field KEY=VALUE`, repeated for every field, is the alternative.)
`--phase` is required: the phase the session ran (`implement` for an
implementer or fix session, `review` for a critic, `validate` for the
validate session).

Parses the last `AGENT-KIT-RUN` block (fields from
[the run record](../../delegate/references/report.md#run-record)) and
appends it. There is one run record per worker **session**, as `delegate`
defines it: record it after the session's first collected report, and
record it again when a later turn of the same session changes it (a
correction, a continuation, new usage). `show` keys runs by the session's
conversation id (the first word of `session`) and keeps the latest record
for each, with `updates` counting the replaced ones; `events.jsonl` keeps
every version. An escalation starts a new session, so it gets its own
record. Every field is required: `task`, `session`, `agent`,
`agent-kit`, `intended`, `resolved`, `usage`, `mismatch`, `procedure`,
`repo`, `refs`, `corrections`, `base-checkout`, `escalations`. `resolved`
must have the form `<harness> <model> effort <effort>`; those values come
from the session's own info (`sys_session_get_info`), not from the tier
file. `escalations` must be `none` or `<from> -> <to>: <trigger>; ...`; the
escalated-to session's record lists the escalation that started it.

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
suffix), so `missing` can match the escalation to the sessions.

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

### `show`

```sh
task_state.py show --repo <owner>/<repo> --task <task>
```

Replays `events.jsonl` into one JSON summary: `base`, `issue`, `inputs`,
`procedures`, `checks`, `runs` (one per session), `escalations`, `head`,
`publish`, plus the list of event types seen. Exits 2 if the task does not
exist.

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
  exit status or a deferral reason;
- every run record has all `AGENT-KIT-RUN` fields, `resolved` harness,
  model and effort, a phase, and a parseable `escalations` field;
- a run record for every phase the task went through: at least one
  `implement` session and one `review` (critic) session; a `validate`
  session whenever a `validate` check is recorded, and a `validate` check
  whenever a `validate` session is recorded;
- escalations agree both ways: every escalation event has a trigger, its
  `--to` agent has an `implement` run record first recorded after the
  escalation, and that agent's run record lists it in `escalations`; and
  every escalation a run record lists has a matching escalation event (same
  from, to and trigger);
- final head SHA and tree;
- publication PR URL, published head/tree, reviewed head/tree, tree match
  true, and a reviewed tree equal to the final head tree.
