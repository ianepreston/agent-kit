# Task state (`scripts/task_state.py`)

The conductor records issue-pipeline task state in agent-kit's checkout,
outside the target repo and its worktree:

```text
<agent-kit>/state/tasks/<owner>-<repo>/<task>/
  events.jsonl    append-only event log, one JSON object per line
  issue.md        the frozen issue text and design-changing comments
```

`state/` is git-ignored in agent-kit. The conductor's file-writing tools are
denied, so it records state only by running the script from its shell. The
kit checkout path is rendered into the conductor's prompt by `install`; use
that path for `<kit>`. Never edit `events.jsonl` by hand, and never put
credentials, secret values or private logs in it.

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
initialized task. With `--base-branch` and `--base-sha`, also records the
base (both or neither).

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
identifiers (repeat `--comment`; none is recorded as an empty list). Pass
`--input -` to read stdin. The input is the issue body plus the
design-changing comments selected at intake, verbatim. Re-freezing with
different content is refused; identical content is idempotent.

### `procedure`

```sh
task_state.py procedure --repo <owner>/<repo> --task <task> \
  --phase implement|review|validate|publish --path <path> --repo-commit <sha>
```

Records the resolved procedure path and the target repo commit it was read
at.

### `check`

```sh
task_state.py check --repo <owner>/<repo> --task <task> \
  --phase implement|review|validate --command <exact command> --exit <n> \
  [--timeout <seconds>] [--agent <role>] [--head <sha>]
```

Records one check command with its real exit status. Record every check a
worker reports in its `FACTORY-REPORT` and every check the conductor runs.
A timeout (124) is a failed check; record it.

### `run`

```sh
task_state.py run --repo <owner>/<repo> --task <task> --input <file or ->
# or: ... --field task=... --field session=...   (all fields)
```

Parses the last `AGENT-KIT-RUN` block (fields from
`skills/delegate/references/report.md#run-record`) and appends one run
record per worker turn. Every field is required: `task`, `session`, `agent`,
`agent-kit`, `intended`, `resolved`, `usage`, `mismatch`, `procedure`,
`repo`, `refs`, `corrections`, `base-checkout`, `escalations`. `resolved`
must have the form `<harness> <model> effort <effort>`; those values come
from the session's own info (`sys_session_get_info`), not from the tier
file.

### `escalation`

```sh
task_state.py escalation --repo <owner>/<repo> --task <task> \
  --from <agent> --to <agent> \
  --trigger check-failing|blocking-finding|second-fix-cycle|hard-at-intake
```

Records one escalation with its trigger. Record every move from `builder`
to `builder-strong` and the trigger that caused it.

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

Replays `events.jsonl` into one JSON summary: `base`, `issue`, `procedures`,
`checks`, `runs`, `escalations`, `head`, `publish`, plus the list of event
types seen. Exits non-zero if the task does not exist.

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

Exits 0 when nothing is missing, 1 when something is missing (or the task
does not exist). It checks:

- base SHA and base branch;
- frozen `issue.md` present, matching its recorded sha256, with an included
  comments list;
- `implement` and `review` procedure paths with the repo commit they were
  read at (and any recorded `validate`/`publish` procedure has both);
- at least one check with a command and exit status;
- at least one worker run record with `resolved` harness, model and effort
  and the `agent-kit` field (every recorded run already has all
  `AGENT-KIT-RUN` fields);
- every escalation has a trigger, and if a run records escalations other
  than `none`, an escalation event exists;
- final head SHA and tree;
- publication PR URL, published head/tree, reviewed head/tree, tree match
  true, and a reviewed tree equal to the final head tree.
