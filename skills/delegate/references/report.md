# Report contract and run record

## FACTORY-REPORT

Every worker turn ends with this block as its last lines. A grader can parse
it without the conductor.

```text
FACTORY-REPORT
role: implement|review|validate|explore
head: <sha or none>
pr: <url or none>
checks: <command> => exit <n> [ (expected <m>) ]
verdict: APPROVE|REQUEST_CHANGES|DONE|BLOCKED
still-running: none | <what, where its result appears>
END-FACTORY-REPORT
```

- Every field is required, one `key: value` per line. `checks` repeats: one
  `checks:` line per command, `checks: <command> => exit <n>` with the real
  exit status, `checks: <command> => exit <n> (expected <m>)` when the check
  passes at a nonzero exit status `<m>` (without the suffix the expected
  status is 0), or `checks: <command> => deferred: <reason>` for a check not
  run; a single `checks: none` when none ran.
- `head`: a bare commit SHA or exactly `none`, nothing after it. The commit
  the work ends on; a reviewer gives the head SHA its packet names, never
  `none`. An implementer handing off uncommitted edits, or a scout, gives
  `none`.
- `pr`: `none` until a PR exists.
- `verdict`: for `review`, `APPROVE`, `REQUEST_CHANGES` or `BLOCKED`; for
  `implement`, `validate` or `explore`, `DONE` or `BLOCKED`. Use `BLOCKED`
  when the task did not run or did not finish; put the reason in the report
  body above the block. A blocker is not a finding about the change.
- `still-running`: anything the worker started that has not exited, and
  where its result appears; `none` normally.
- A block without its `END-FACTORY-REPORT` line, or with a missing field,
  is not a report.

## Run record

The conductor appends one per worker session, after the worker's
FACTORY-REPORT, as this exact block in a code fence: same keys, same order,
one line each, so it can be parsed like the FACTORY-REPORT. A table or prose
summary may come before it, never instead of it. Values come from the
session (`sys_session_get_info` with usage, `sys_agent_get`), the packet,
and the conductor's base-checkout check, not from `tiers.env`; the
parenthesized notes below say where, and are not part of the line.

```text
AGENT-KIT-RUN
task: <what was delegated, one line>
session: <conversation_id> title <title> worktree <dir>   (session info and packet)
agent: <name> id <agent_id> v<version>
agent-kit: <commit> dirty=<true|false>        (from the agent description)
intended: <tier> = <harness> <model> effort <effort> vendor <vendor>   (roster row)
resolved: <harness> <model> effort <reasoning_effort>   (session info)
usage: <model>=<$cost | unpriced (tokens)>; ...   (per-model usage)
mismatch: none | <field: intended vs resolved>
procedure: <path> at <repo commit> | none (scout) | <path> (no manifest)
repo: <repo path> base <sha> head <sha>
refs: fetched | not-refreshed (<reason>) | none; head verified via <method>
corrections: none | <n>: <one-line cause>; ...
base-checkout: unchanged | changed (<paths>)   (conductor's check: HEAD, status, hooks)
escalations: none | <from> -> <to>: <trigger>; ...
END-AGENT-KIT-RUN
```

- `session`: `worktree` is the packet's worktree the worker worked in; the
  session itself runs in the conductor's workspace.
- `usage`: one entry per model, separated by `; `. Write a dollar figure
  only when the session reports a nonzero cost: `<model>=$<cost>`. If the
  cost is 0 or missing and the model has tokens above 0, write
  `<model>=unpriced (<total> tokens: <in> in, <out> out, <cache> cache read)`.
  Omit a model with no tokens and no cost.
- `refs`: `fetched` when the fetch succeeded, `not-refreshed (<reason>)`
  when it failed, or `none` when no fetch was needed. Follow it with
  `; head verified via <method>` whenever the worker ran at a resolved head
  (the local ref after fetch, `gh api`, `gh pr checkout`, and so on). When
  the base branch tip could not be refreshed, say so in the reason.
- `corrections`: `none` when no correction was sent; otherwise one
  `<n>: <one-line cause>` entry per correction, numbered from 1 and
  separated by `; `.
- `base-checkout`: `unchanged` when the base checkout's HEAD, status
  (ignoring paths under `.worktrees/`) and shared hooks hash listing matched
  the snapshot taken before the worker's first send (after any
  dev-environment warm-up) at every turn check;
  otherwise `changed (<paths>)`, listing the changed paths (for hooks, the
  changed hook paths under the shared hooks directory), or `HEAD` if HEAD
  moved, comma-separated.
