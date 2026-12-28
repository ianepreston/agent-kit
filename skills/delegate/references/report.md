# Report contract and run record

## Report file

Each worker writes its full report to a file in the task's inputs directory
under the base checkout: `.worktrees/<task>.inputs/<session>-report.md`
(relative to the base checkout, or
`<checkout>/.worktrees/<task>.inputs/<session>-report.md` absolute). The
packet gives the exact path, with `<session>` the worker's conversation id.
The directory exists before the worker starts: `issue-pipeline`'s `inputs`
step creates it, and for a standalone delegate task the conductor runs
`mkdir -p <checkout>/.worktrees/<task>.inputs` before dispatch.

The report file holds the report body followed by the `FACTORY-REPORT` block
as its last lines. Write that one file with a shell quoted heredoc
(`cat > <path> <<'EOF'`) and make no other write beyond what the role's rules
allow: it is the only write a critic, scout or specifier makes, and the only
write a builder or validator makes outside its worktree. On critic, scout and
specifier the `read_only_os` guardrail denies file-writing tools but does not cover shell
redirection, so the one-path write limit is enforced by the worker's prompt,
not by the policy.

A worker turn's final message is the short form below, not the report body.
A missing report file, or one without a complete `FACTORY-REPORT` block, is a
missing report: the conductor sends one continuation per
[delegate step 6](../SKILL.md#6-collect-the-report). A turn that ended with
the worker's own check still running is not treated as a missing report: the
conductor waits for that check per that step, then waits for the worker's
resumed turn and, if none comes, sends one bounded resume message to the same
child that is not the one report continuation. The missing-report
continuation applies only after that turn ends without a valid report, so the
early end does not spend it.

## Explore report

An explore report answers the packet's question under the headings the packet
asks for, normally `## Answer`, `## Inference`,
`## Empty or unreadable sources`, and `## Limits`.

- `## Answer`: each factual claim with a short verbatim excerpt and a
  locator: `path:line` at the commit SHA read, a command and its output, or
  a URL. Quote rather than paraphrase where accuracy matters. Keep excerpts
  short so the conductor's context does not grow. For a host runtime claim,
  record the host, the exact command, the UTC time it ran, the query window
  and the deployed revision when available, and say when that revision
  differs from the researched SHA (or the commit SHA the packet names). Read
  declared configuration from the repo or its evaluator, not from the host.
  Keep the excerpt to the smallest useful lines: host output reaches the
  scout's model provider and must be checked before it enters a public issue.
- `## Inference`: each inference labelled as inference, with what it is
  inferred from; never present as a quoted fact.
- `## Empty or unreadable sources`: each source checked as empty, missing or
  unreadable, naming the path, command, host or URL and what it returned.
  Include each unreachable or unreadable host and the deferred query (what
  was asked, or which command could not run and why), continuing with repo
  evidence. Never fill a gap.
- `## Limits`: where the scout stopped short. The scout does exactly the
  question in the packet and stops; it does not widen it.

Host evidence appears only for a host the packet grants under the repo
manifest's optional `inspect` section: the host is listed in `inspect.hosts`,
allowed by the repo's authorization rules, named in the packet, and the
conductor's bounded non-interactive access check passed. Without that grant,
including a missing `inspect` section or an unlisted host, no host command is
dispatched and the report has no host evidence. The read-only host boundary
(no `sudo`, writes, restarts, activation, forwarding or secret reads; a
timeout and bounded output on every query) and the privacy rule are enforced
by the scout prompt, not by policy.

The FACTORY-REPORT block below still ends the file.

## Spec report

A specifier's report has `## Evidence` (each factual claim in the spec with
its locator), `## Notes` (assumptions, and the open questions or proposed
split when `BLOCKED`) and, for `DONE`, the issue between one `BEGIN-SPEC` line
and one `END-SPEC` line: `# <title>`, a blank line and the body.
`scripts/spec_draft.py extract` copies exactly that text to
`draft-<sha256 prefix>.md` beside the report and prints its sha256, which
identifies the text for review, approval and publication
([scope](../../scope/SKILL.md#4-draft)). It refuses a report whose role is not
`spec`, whose verdict is not `DONE` or that lacks the markers.

A critic's report on a draft is a `review` report whose body starts with
`draft: <path> sha256 <sha256>`.

## Short final message

End the turn with this shape: the verdict, the report path, and a few
one-line summary lines.

```text
verdict: <APPROVE|REQUEST_CHANGES|DONE|BLOCKED>
report: <report path>
summary:
- <one line>
- <one line>
```

`report` is the exact path the packet gave. `summary` has one to three
one-line bullets: what changed or was found, the checks' outcome, and any
blocker. The conductor reads the full report file only when the verdict is
not `DONE` or `APPROVE`, or when it needs a finding's details for a fix
packet.

## Error lines

Error text in a report, final message, run record or task state is one line
of at most 200 characters with a short error class (for example
`StateError: report file not found: ~/x`). Replace home paths with `~` and
temp paths with `<tmp>`, and never include tokens, keys or account ids. The
scripts' `error_text.py` helper does this for errors they report or record.

## Boot failures

An inbox `failed` result citing a missing CLI, `needs-auth` or an
`ImportError` is a boot failure, not a worker verdict
([delegate step 6](../SKILL.md#6-collect-the-report)). Record it in task
state with `task_state.py run --verdict BLOCKED --cause boot-failure` or
`record-turn --cause boot-failure`; `cause` is not part of the
`AGENT-KIT-RUN` block. An implementer turn that failed on the exhausted
Claude usage window is not a boot failure: record it with `--cause
quota-exhausted` before the `quota-fallback` escalation
([issue-pipeline step 5](../../issue-pipeline/SKILL.md#5-fix-cycles-and-escalation)).

## FACTORY-REPORT

Every worker's report file ends with this block as its last lines. A grader
can parse it without the conductor.

```text
FACTORY-REPORT
role: implement|review|validate|explore|spec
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
  `none`. For a spec and its review that is the researched SHA. An implementer
  handing off uncommitted edits, or a scout, gives `none`. `task_state.py run
  --from-report` compares a named `head` with the run record's `repo:` head
  and does not compare `none`.
- `pr`: `none` until a PR exists.
- `verdict`: for `review`, `APPROVE`, `REQUEST_CHANGES` or `BLOCKED`; for
  `implement`, `validate`, `explore` or `spec`, `DONE` or `BLOCKED`. Use `BLOCKED`
  when the task did not run or did not finish; put the reason in the report
  body above the block. A blocker is not a finding about the change.
- `still-running`: anything the worker started that has not exited, and
  where its result appears; `none` normally.
- A block without its `END-FACTORY-REPORT` line, or with a missing field,
  is not a report.

## Run record

The conductor appends one per worker session, after collecting the worker's
report file, as this exact block in a code fence: same keys, same order, one
line each, so it can be parsed like the FACTORY-REPORT. A table or prose
summary may come before it, never instead of it. The worker writes only its
report body and FACTORY-REPORT; the conductor builds this record from the
worker's FACTORY-REPORT, the session (`sys_session_get_info` with usage,
`sys_agent_get`), the packet, the conductor's base-checkout check and the
session's close outcome, not from `tiers.env`; the parenthesized notes below
say where, and are not part of the line. In `issue-pipeline`, `task_state.py
run --from-report <path>` takes the verdict from the report file and, when
the report's `head` names a SHA, requires it to equal this record's `repo:`
head. A report `head: none` is not compared: for an implementer with
uncommitted edits the record's `repo:` head is the conductor's snapshot SHA
(`pipeline.py snapshot`). A review report always names its SHA, so it is
always compared.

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
closed: yes (<reason>) | no (<reason>)   (step 8 session close outcome)
END-AGENT-KIT-RUN
```

- `session`: `worktree` is the packet's worktree the worker worked in; the
  session itself runs in the conductor's workspace.
- `intended`: the roster row. For `opencode-native`, its model carries the
  applied `#<effort>` variant suffix (or no suffix for `default`).
  `resolved` comes from the session info, with `default` written when
  `reasoning_effort` is absent. A resolved model that equals the intended
  model's base (with no suffix, or a suffix matching the intended effort) is
  the same model, not a mismatch; an absent resolved effort and `default`
  are the same.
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
- `closed`: `yes (<reason>)` when the conductor closed the finished worker
  session with `sys_session_close` after its report was collected and its
  run record written; `no (<reason>)` when it left the session open (a fix
  cycle or correction may continue or closing is pending) or the close failed
  (`no (close failed: <error line>)`, noted, not a task failure). The reason
  is non-empty; `task_state.py` refuses any other value. In `issue-pipeline`,
  `task_state.py close` updates this field on the session's latest run record
  without replacing the run record, so turn order, verdict and `cause` are
  preserved.

## Base-checkout check

Before the first send to a worker, and after any warm-up, snapshot the
conductor's workspace (the base checkout):

- HEAD: `git -C <checkout> rev-parse HEAD`;
- status: `git -C <checkout> status --porcelain=v1 --untracked-files=all`,
  ignoring paths under `.worktrees/`;
- shared hooks hash listing: the read-only recipe in
  [publishing](../issue-pipeline/references/publishing.md#dev-environment-hook-rewrites)
  run against the base checkout (stdout only).

Compare all three after every worker turn. Any change: report it to the
user with the paths (for hooks, the changed hook paths), do not revert it
yourself (the conductor writes no code), treat that worker turn as a
failure, and record `changed (<paths>)` in the run record's `base-checkout`
field; otherwise record `unchanged`. A HEAD move is recorded as `HEAD`; a
warm-up taken before the snapshot belongs in the snapshot. When factory's
paired parallel exception has several turns in flight since the last check, a
change cannot be attributed to one worker: record `changed (<paths>)` for
every in-flight turn and treat all as failed.

## Refs

Resolve base and head from freshly fetched refs. Check the fetch's exit
status every time: a non-zero exit is a failed refresh, not an empty answer.
Record the result in `refs` above, including a base branch tip that could
not be refreshed.

- **Fetch succeeded**: resolve from `origin/...`. For a PR take
  `baseRefName`, `headRefOid`, `body` and `url` from
  `gh pr view <N> --json …`; base is
  `git merge-base origin/<baseRefName> <head>`.
- **Fetch failed** (for example ssh needs a key PIN, or git config rewrites
  an https URL to ssh): do not continue on local refs as if they were fresh.
  Fall back to `gh`, which uses the gh token rather than ssh: take
  `headRefOid` and `baseRefName` from
  `gh pr view <N> --json headRefOid,baseRefName`, and confirm the head
  commit exists with `gh api repos/<o>/<r>/commits/<sha>` or
  `gh pr checkout` in the worktree. If the head SHA `gh` reports is not
  present locally, stop and report it as a blocker; do not review a
  different commit. Resolve base from the local `origin/<baseRefName>` and
  record that its tip could not be refreshed.
