# Report contract and run record

## FACTORY-REPORT

Every worker turn ends with this block as its last lines. A grader can parse
it without the conductor.

```text
FACTORY-REPORT
role: implement|review|validate|explore
head: <sha or none>
pr: <url or none>
checks: <command> => exit <n>
verdict: APPROVE|REQUEST_CHANGES|n/a
still-running: none | <what, where its result appears>
blockers: none | <text>
END-FACTORY-REPORT
```

- Every field is required, one `key: value` per line. `checks` repeats: one
  `checks:` line per command, `checks: <command> => exit <n>` with the real
  exit status or `checks: <command> => deferred: <reason>` for a check not
  run; a single `checks: none` when none ran.
- `head`: a bare commit SHA or exactly `none`, nothing after it. The commit
  the work ends on; a reviewer gives the head SHA its packet names, never
  `none`. An implementer handing off uncommitted edits, or a scout, gives
  `none`.
- `pr`: `none` until a PR exists.
- `verdict`: `APPROVE` or `REQUEST_CHANGES` for `review`; `n/a` otherwise.
- `still-running`: anything the worker started that has not exited, and
  where its result appears; `none` normally.
- A block without its `END-FACTORY-REPORT` line, or with a missing field,
  is not a report.

## Run record

The conductor appends one per worker session, after the worker's
FACTORY-REPORT, as this exact block in a code fence: same keys, same order,
one line each, so it can be parsed like the FACTORY-REPORT. A table or prose
summary may come before it, never instead of it. Values come from the
session (`sys_session_get_info` with usage, `sys_agent_get`), not from
`tiers.env`; the parenthesized notes below say where, and are not part of
the line.

```text
AGENT-KIT-RUN
task: <what was delegated, one line>
session: <conversation_id> title <title> workspace <dir>   (session info)
agent: <name> id <agent_id> v<version>
agent-kit: <commit> dirty=<true|false>        (from the agent description)
intended: <tier> = <harness> <model> effort <effort> vendor <vendor>   (roster row)
resolved: <harness> <model> effort <reasoning_effort>   (session info)
usage: <model>=<cost or tokens>; ...          (per-model usage)
mismatch: none | <field: intended vs resolved>
procedure: <path> at <repo commit> | none (scout) | <path> (no manifest)
repo: <repo path> base <sha> head <sha>
escalations: none | <from> -> <to>: <trigger>; ...
END-AGENT-KIT-RUN
```
