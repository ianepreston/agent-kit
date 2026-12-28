---
name: delegate
description: >-
  Hand one task to one agent-kit worker and bring back its report with a record of what it ran on: a review or second opinion of a PR, branch or diff (critic), a read-only question about a codebase (scout), or one bounded implementation (builder, escalating to builder-strong). Use when the conductor is asked for a second opinion, an independent review, an exploration, or one small change done by a worker; not for implementing a whole issue end to end (issue-pipeline), running a batch (factory) or writing up an issue (scope).
---

# Delegate one task

One task, one worker, one report. You (the conductor) choose the worker,
prepare where it runs, write its packet, dispatch it, collect its report file
and short final message, record what it actually ran on, and report back.
Workers never delegate further, and you never do a worker's job yourself.

## Where you run

Your workspace must be the checkout of the repo the task is about. If the
task is about another repo, stop and ask the user to start the conductor
in that repo's checkout.

## Turn and session hygiene

- **Act in the same turn you announce.** If a sentence describes a next
  action, make the tool calls that perform it in the same turn. End a turn
  only after dispatching, or when the only remaining thing is to wait on
  workers already running.
- **Test-count ground truth.** Reconcile a worker's reported test count only
  with the same command, the same file set and the same commit (for pytest,
  `--collect-only -q`). Never call a result fabricated without re-collecting.
- **Session hygiene.** Once a worker's report is collected, its run record
  written and no further turn is expected, close the session with
  `sys_session_close` per step 8. Never close a session a fix cycle or
  correction may continue. A failed close is noted, not a task failure.

## 1. Choose the worker

| task | role | purpose | default agent |
|---|---|---|---|
| review a change, second opinion | critic | `review` | `critic`, or `critic-alt` (below; excluded for a Kimi-built change) |
| question about a codebase | scout | `explore` | `scout`; `scout-strong` to compare designs or trace behaviour across modules |
| bounded implementation | builder | `implement` | `builder`; `builder-strong` when a second fix cycle is needed; `builder-fallback` on Claude-quota fallback |
| draft an issue spec (only from the [`scope`](../scope/SKILL.md) skill) | specifier | `spec` | `specifier` |
| review an issue spec draft (only from `scope`) | critic | `review` | the row whose vendor differs from the specifier and the scouts, normally `critic-alt` |

Use the roster's exact agent names and `agent_id`, with any suffix.

**Runtime roster check.** On the first dispatch of a task (or batch), call
`sys_session_get_info` once and read `configured_harnesses`. A roster row is
available only when its harness value is exactly `true`; `needs-auth`,
`binary-missing`, `version-too-low` and any other value mean unavailable.
Stay silent when every row is ready. When rows are unavailable, tell the
user only about those unavailable rows and why, and do not dispatch to them.

**Critic vendor.** The critic's vendor must differ from the vendor of every
model that implemented the change: every implementer session that made a
change (`builder`, `builder-strong`, `builder-fallback`). A session whose
turns all failed on the Claude usage window (cause `quota-exhausted`) made
no change and adds no vendor. Find the implementers: a
worker you dispatched (each session's model), the PR's commit trailers or body
(`Co-Authored-By`, "Generated with"), or ask the user. Choose the critic row
whose `vendor` differs from the whole implementer vendor set. A Kimi-built
change (`builder-fallback`, Moonshot) excludes `critic-alt` (also Moonshot),
and a change that both a Claude session (`builder-strong`, Anthropic) and
`builder-fallback` (Kimi) changed has no differing-vendor row. Human-written
or unknown: the default `critic`, and say the implementer was unknown. No row
differs: say so and stop; do not review same-vendor. Standalone `delegate`
uses `critic`; `issue-pipeline` routes high-risk changes to `critic-strong`
([risk routing](../issue-pipeline/references/review.md#route-risk-and-choose-the-critic)).

**Escalation** (implementation only). Start on `builder`. A first failing
check after the builder's own fix attempt or a first blocking critic finding
gets one fix cycle on the same `builder` session; escalate to
`builder-strong`, in a new session, only when a second fix cycle is needed,
with trigger `second-fix-cycle`. The user marking the task `hard` at intake
starts on `builder-strong` and records trigger `hard-at-intake`. When a turn
of a Claude-tier implementer session fails because the usage window is
exhausted, keep its dispatch and any escalation that started it, record its
run `BLOCKED` with cause `quota-exhausted` (its `escalations` field lists the
escalation that started it), then fall back to `builder-fallback` (Kimi on
OpenCode Go) in a new session, recording trigger `quota-fallback` from the
quota-failed agent (`builder-strong -> builder-fallback`, or `builder ->
builder-fallback` for a Claude-tier `builder`). Do not dispatch to the
quota-failed agent again in that task; `issue-pipeline` step 5 has the full
order. Record each escalation and its trigger in the run record.

## 2. Resolve the repo procedure

Workers follow the target repo's own procedure for their phase
(`implement`, `review`, `validate`). Resolve it in this order and give the
worker its path:

1. `phases.<phase>` in the repo's `.agents/factory.yaml`
   ([manifest](references/manifest.md)).
2. Until a repo has a manifest: the repo skill the user names, or a repo
   skill whose name is the phase's conventional one (`review-change`,
   `validate-change`) under `skills/`, `.agents/skills/` or
   `.claude/skills/`. Say in the record that no manifest was used.
3. None: ask the user. A scout needs no phase procedure; when the task may
   inspect a host, the manifest's optional `inspect` section names the repo's
   host-inspection procedure instead ([manifest](references/manifest.md)).

A specifier and the critic of its draft follow `phases.scope` instead, as the
[`scope`](../scope/SKILL.md) skill resolves it.

Record the procedure path and the repo commit it was read at. For host
inspection, read the manifest's `inspect` section at that commit and record
the `inspect.procedure` path too.

## 3. Prepare where it runs

Your workspace is the repo's base checkout. Every worktree goes under
`<conductor workspace>/.worktrees/<task>`. Workers start in your workspace,
so give them the worktree path relative to that start directory
(`.worktrees/<task>`) and absolute (`<conductor workspace>/.worktrees/<task>`).
The target repo should git-ignore `.worktrees/`; when it does not, it shows
as untracked in the base checkout, and the base-checkout check in step 5
ignores paths under `.worktrees/`.

Resolve base and head from freshly fetched refs per
[refs](references/report.md#refs): check the fetch's exit status every time
and record `refs`, including a base tip that could not be refreshed. Never
continue on local refs as if a failed fetch were fresh.

- **Review**: a throwaway detached worktree at the head under review:
  `git worktree add --detach .worktrees/<task> <head>`. For uncommitted
  edits use the repo procedure's snapshot recipe and review the snapshot
  SHA. `issue-pipeline` uses `pipeline.py review-prep`.
- **Implement**: an existing worktree the user named if it is under
  `.worktrees/`, or `git worktree add .worktrees/<task> -b <branch>
  origin/<default>` per the repo's `AGENTS.md`. Never the base checkout.
  It stays after the turn: the edits are in it.
- **Explore**: the base checkout as it is, or a detached worktree when the
  question is about a specific revision:
  `git worktree add --detach .worktrees/<task> <rev>`.

Ensure the report directory exists before dispatch: `issue-pipeline` creates
`<checkout>/.worktrees/<task>.inputs/` at intake; for a standalone task run
`mkdir -p <checkout>/.worktrees/<task>.inputs`. Workers write their report
files there and nowhere else ([report file](references/report.md#report-file)).

## 4. Write the packet

The packet is the worker's whole context: it has not seen this conversation.
Give facts, not your conclusions. Quote frozen text (issue, PR body) in the
packet; when it is long, write it to a file outside the repo and its worktree
and give the absolute path and its `sha256sum`, so the run can be replayed
from exactly what the worker saw.

- **All roles**: the worktree path, relative and absolute (step 3); the
  role; the procedure path (or "none" for a scout); what is out of scope;
  "do not delegate"; the exact report file path
  `<checkout>/.worktrees/<task>.inputs/<session>-report.md` (relative
  `.worktrees/<task>.inputs/<session>-report.md`), formed with the
  conversation id from step 5 before sending; the required report file and
  short final message ([contract](references/report.md#report-file); each
  role's prompt holds its FACTORY-REPORT block); and, in a `factory` batch
  whose manifest sets `claims.build`, the build-claim section
  ([build claim](../factory/references/build-claim.md#in-every-packet)): the
  patterns and excludes, and this turn's grants or "none".
- **Review**: base SHA, head SHA, PR URL and the PR body verbatim (the
  procedure's privacy scan covers it); the acceptance criteria as frozen
  text (the issue body and the comments that changed the design, not a link
  to re-fetch); the acceptance bar
  ([Acceptance bar](../issue-pipeline/references/review.md#acceptance-bar)).
- **Implement**: branch, base SHA, acceptance criteria as frozen text,
  permitted files or contracts, the checks to run (exact commands, each in
  `timeout <s>`), and the git policy: edits stay uncommitted unless the user
  asked for commits; no push or PR either way.
- **Explore**: the question; any files, SHAs or limits on how far to
  look; and the report sections the scout must answer under, normally
  `## Answer`, `## Inference`, `## Empty or unreadable sources`, and
  `## Limits`. Ask that `## Answer` give each factual claim with its short
  verbatim excerpt and locator (`path:line` at the stated SHA, a command and
  its output, or a URL), `## Inference` label each inference as inference
  and what it is based on, `## Empty or unreadable sources` name each source
  checked as empty, missing or unreadable and what was checked, and
  `## Limits` say where the scout stopped short
  ([explore report](references/report.md#explore-report)). When host
  inspection is granted, name each granted host and the `inspect.procedure`
  path in the packet, require the host evidence under that contract (host,
  exact command, UTC time, query window, deployed revision when available and
  whether it differs from the researched SHA), say that only the named hosts
  may be queried, that declared configuration comes from the repo or its
  evaluator while the host supplies runtime state only, and that an
  unreachable host is reported as unreadable with its query deferred. When no
  host is granted, say so; the scout dispatches no host command.
- **Host inspection grant (explore only)**: read the repo's optional
  `inspect` section at the commit the worker reads. A host is granted only
  when it is in `inspect.hosts`, the repo's authorization rules allow
  inspecting it, and the packet names it; a missing section or an unlisted
  host grants nothing, and no host command is dispatched for it. Start with
  development hosts; grant production only when the host itself enforces
  read-only access, for example a restricted account with a fixed command
  broker. Before dispatch, run `inspect.procedure`'s bounded, non-interactive
  access check for each host to be granted, with a timeout, bounded output and
  no prompt or new interactive connection. If access needs a PIN, touch or a
  new connection, ask the operator; never send the scout to start interactive
  authentication. If the operator cannot provide usable access, do not grant
  that host: dispatch the explore for repo evidence with the host query
  deferred, or return the deferred query when nothing else can run, and
  require the report to list it. The read-only rules (no `sudo`, writes,
  restarts, activation, forwarding or secret reads; a timeout and bounded
  output on every query) are enforced by the scout prompt, not by policy:
  `read_only_os` and `blast_radius` do not make remote commands read-only.
  Host output reaches the scout's model provider; require the smallest useful
  excerpts and that they be checked before a public issue.
- **Spec and spec review**: what the `scope` skill lists for
  [the specifier](../scope/SKILL.md#4-draft) and
  [the critic](../scope/SKILL.md#5-review). They replace the **Review** list
  above for that critic: there is no diff, PR or acceptance bar.

## 5. Dispatch

Launch every worker as a child session and drive it with `sys_session_send`:

1. `sys_session_create(agent_id=<roster agent_id>, placement="child",
   title=<role>-<subject>-<n>)` with no message, so the session starts
   idle. Record the returned `conversation_id`. A child runs on your
   runner, in your workspace (the repo's base checkout), and is nested
   under you in the UI; it cannot be given a directory of its own.
2. Put the exact report file path for that conversation id in the packet,
   then `sys_session_send(session_id=<conversation_id>,
   args={input: <packet>, purpose: <purpose from step 1>})`. It returns at
   once with status `launching`. This dispatch, and every continuation, is
   what the user asked you to do by asking you to delegate.

If create or send errors, times out or returns no handle, the session may
still exist: `sys_session_list(created_by_this_session=true)` and look for
the title before trying again. Found: use it. Not found: retry under a new
title. A send that was `queued` was accepted: never resend it.

**Dev-environment warm-up.** When the worker runs in a worktree you created
and its packet runs a command under the manifest's
`dev_environment.command_prefix`, enter the dev environment once there
yourself before the first send, hashing the shared hooks before and after,
per
[publishing](../issue-pipeline/references/publishing.md#warm-up-each-fresh-worktree).
`python3 "<kit>/scripts/pipeline.py" warm-up --worktree <worktree> --prefix
"<command_prefix>"` does this and prints the outcome (pass `--repo --task`
under `issue-pipeline` to record it in task state). A hooks change is the
prefix's accepted side effect: report it as `changed (<paths>)`, do not
revert it, and do not count it against the worker.

**Base-checkout check.** Before the first send to a worker, and after any
warm-up, snapshot your workspace's HEAD, status and shared hooks listing as
[the report contract](references/report.md#base-checkout-check) describes.
Compare all three after every worker turn. Any change: report it to the
user with the paths, do not revert it yourself (you write no code), treat
that worker turn as a failure, and record `changed (<paths>)` in the run
record's `base-checkout` field; otherwise record `unchanged`. In factory's
paired parallel exception, a change while several turns were in flight since
the previous check cannot be attributed to one worker: record
`changed (<paths>)` on every in-flight turn, treat all as failed, report the
paths and start no further dispatch in the batch until the user responds.
With one turn in flight, attribute the change to it as above.

### Wait for the turn

This rule covers every worker turn: the packet, a correction, a
continuation. Wait on the sub-agent completion notice and `sys_read_inbox`;
they are the primary signal. Use `sys_timer_set` only as a fallback for a
notice that does not arrive. **Do not poll:** do not call
`sys_session_get_info` or `sys_session_get_history` after a send or on a
turn unless a completion notice arrived or a timer fired, and never loop
them to check progress. A notification or timer wakes you; otherwise end
your turn and wait.

**Factory paired parallel exception.** Factory may have one active turn per
`running` issue concurrently within the child cap, never two turns on the
same session. Keep per-turn state and wait on each in-flight turn separately
with the same rules: one fallback timer per active turn (conversation id as
the note), a completion notice or timer ending one turn never marks another
turn ended, and an unfinished or error state on one does not end the others.
Any other batch or standalone task runs one worker turn at a time.

A turn has ended only on one of:

- A sub-agent completion notice followed by `sys_read_inbox` returning that
  worker's result.
- At a timer check, `idle` corroborated by `sys_session_get_history`: the
  last item is an assistant message after the most recent send. An
  assistant message followed by a tool call or result does not count.
- `failed`, or `idle` with an explicit error after the most recent send
  that the worker did not carry on past: no assistant message or tool call
  by the worker comes after it. A tool result or notification reporting
  the error is not carrying on. A denied or refused tool call is an
  explicit error; on opencode-native a policy denial ends the turn with no
  final message. An error before the most recent send belongs to an
  earlier turn.
- `idle` past the stall threshold: at two timer checks in a row the status
  is `idle`, history has no item newer than at the previous check, and
  `last_activity_at` is more than 10 minutes old. Tell the user it has gone
  quiet and what history shows, and treat the turn as ended so step 6 can
  send its one continuation.

Any other `idle` (for example the send, or a tool call or result with no
error, as the last history item) is not finished: reschedule as for
`running`. A child's status alone is not a finished signal: an
opencode-native child has reported `idle` with only its packet in history
while still mid-turn, so corroborate status with history as below.

1. After sending a turn, set one fallback timer for the first check at
   about 10 minutes: `sys_timer_set(seconds=600, note=<conversation_id>)`.
   Timers of 2 minutes or more at top level are saved on the server when
   supported; shorter timers and timers in sub-agents or side chats live
   only in runner memory. Check `durable`; when `false`, the timer is lost
   on a runner restart: rely on the completion notice and inbox, and on
   the next wake-up run step 2 before assuming it is still running. Do
   not use a repeating timer.
2. On a completion notice, call `sys_read_inbox`, `sys_timer_cancel`, run
   the base-checkout check, and go to step 6. On a timer firing, drain
   `sys_read_inbox` first, then `sys_session_get_info(session_id=…)`, and
   for `idle` also `sys_session_get_history(conversation_id=…)`:
   - Ended by the rule above: `sys_timer_cancel`, run the base-checkout
     check, and go to step 6.
   - Any other `idle`: not finished; note the last history item and
     reschedule as for `running`.
   - `running` with pending requests (`pending_elicitations` or an
     approval): tell the user what it waits for; answer only if the packet
     already covers it, otherwise ask the user.
   - `running`, no pending request, recent activity: say nothing or one
     short line, never repeat the same status; reschedule with twice the
     interval, capped at about 30 minutes (10, 20, 30, 30, …).
   - `running` but quiet past 10 minutes since last activity: tell the
     user it has gone quiet and what it was last doing.
3. Tell the user when the worker finishes, blocks, waits on an approval, or
   has gone quiet past the threshold.

## 6. Collect the report

A turn's outcome is its report file, named by the short final message in
the `sys_read_inbox` result
([contract](references/report.md#short-final-message)): the verdict, the
report path `<checkout>/.worktrees/<task>.inputs/<session>-report.md`, and a
few summary lines. The full body is in that file. Get the short message
from `sys_read_inbox`; when it is truncated or missing, read it with
`sys_session_get_history(conversation_id=…)`, raising `tail_items` and
`content_max_chars` until the last assistant message is whole.

- **Report present and complete**: that is the outcome. Read the report
  file only when its verdict is not `DONE`/`APPROVE`, or you need a
  finding's details for a fix packet. The `FACTORY-REPORT` block is
  authoritative; a final message disagreeing with it is a malformed report.
  In `issue-pipeline`, record it with `task_state.py record-turn` as step 7
  and [issue-pipeline step 3.4](../issue-pipeline/SKILL.md#3-implement).
- **Missing or incomplete report file** (absent, or incomplete/invalid
  `FACTORY-REPORT`): a missing report, handled below, except when the turn
  ended with the worker's own check still running.
- **Turn ended with the worker's own check still running.** Check the turn's
  last history items before treating it as a missing report: when the
  worker's own check is still running in the background (a moved-to-background
  tool result naming its process or task id, with no report after it), this
  early end does not spend the one report continuation. Do not run the check
  yourself. Wait for it to exit in bounded waits: find its PID from the
  background result or the process list and run `timeout 590 tail
  --pid=<pid> -f /dev/null` with the conductor's shell tool timeout above the
  wait (`timeout: 600000` ms on opencode-native `shell`; `timeout: 600`
  seconds on claude-sdk `sys_os_shell`), repeating if it returns while the
  check is still running, and read the worker's history again only after a
  wait returns, never in a polling loop. The wait is not a covered command
  and needs no `build` grant; it leaves the worker's granted `run` string
  unchanged. The check's background completion notice goes to the worker
  session, not to you, and carries its real exit status. After the check
  exits, first wait for the worker's own resumed turn under
  [Wait for the turn](#wait-for-the-turn) (its completion notice, or a
  fallback timer check showing whether it is running a resumed turn). If
  none comes (a timer check shows it idle with no new history item after
  the check exited), send one resume message to the **same** child asking it
  to take the check's exit status
  from its completion notice and write its full report and short final
  message to the packet path; this bounded resume message is explicitly not
  the one report continuation. Wait again under
  [Wait for the turn](#wait-for-the-turn). Apply the missing-report rule,
  including the one report continuation, only after that turn ends without a
  valid report.
- **`verdict: BLOCKED` from a packet mistake** (wrong path, missing input,
  wrong base or procedure): the worker did its job; fix the packet and send
  the correction to the **same** child (`sys_session_send(...,
  args={input: <correction>, purpose: <same purpose>})`) so it keeps its
  context; do not start a new session. The correction says the new report
  file replaces the earlier one, gives the same report path, and ends with
  the short final message. Wait per [Wait for the turn](#wait-for-the-turn).
  Record each correction in `corrections`
  ([run record format](references/report.md#run-record)); at most two per
  session, then stop and report to the user.
- **Missing or incomplete**: continue the **same** child once, only after a
  turn actually ended by [Wait for the turn](#wait-for-the-turn) (not on an
  unfinished `idle`), asking it to write its full report and
  `FACTORY-REPORT` to the packet path and end with the short final message;
  wait again. On opencode-native a policy denial ends the turn with no
  final message; this continuation recovers it, and you quote the denied
  call in your report.
- **Still missing**: the task failed; say so. Never treat a failed or
  silent worker as "no findings".

**Boot failure vs task failure.** A worker that booted and failed is a
**task failure**, as today. An inbox `failed` result citing a missing CLI
(`binary-missing` or a command not found), `needs-auth` or an `ImportError`
is a **boot failure**: the worker never booted. Mark that roster row
unavailable for the rest of the task or batch and never re-dispatch to it.
Record the turn with `run --verdict BLOCKED --cause boot-failure`, or
`record-turn --cause boot-failure` with the report's `BLOCKED` verdict. For
a review, offer the other critic row only if its vendor still differs from
the implementer; when no differing-vendor row remains, say so and stop.

A Claude usage-window error on an implementer turn is not a boot failure:
record it with `--cause quota-exhausted` and use the **Escalation** fallback
to `builder-fallback` with trigger `quota-fallback`. Other budget (`403 BUDGET_EXCEEDED`), auth (401/403
about auth) and gateway errors are failures of that agent, not verdicts:
report the error.

**Error lines.** Report and record an error as one line of at most 200
characters with a short error class (for example `StateError: report file
not found: ~/x`): replace home paths with `~` and temp paths with `<tmp>`,
and never include tokens, keys or account ids.

## 7. Record what it ran on

Do not trust the roster or `tiers.env` for what ran: a session can run on a
different model than its agent names. For each worker session:

- `sys_session_get_info(session_id=…, include_usage=true)`: `model`,
  `reasoning_effort`, per-model usage and cost. Write `default` as the
  resolved effort when `reasoning_effort` is absent (`opencode-native` with
  `default` effort applies no variant).
- `sys_agent_get(session_id=…)`: agent name, version, harness, and the
  description, whose `agent-kit <commit> dirty=<bool>; role …; tier …`
  record says what install put there.

Fill the run record ([format](references/report.md#run-record)) from your
session checks and the worker's report file, and compare it with the roster
row. A different model, effort or harness is a **mismatch**: put it first in
your report, because the result came from a different worker than intended.
For `opencode-native`, the roster model carries the applied `#<effort>`
variant suffix (or no suffix for `default`), while the session may report the
same base model without the suffix; a resolved model that is the intended
model's base, with a suffix matching the intended effort when a suffix is
present, is the same model and not a mismatch. An absent resolved effort and
`default` are the same. Its `closed` field records step 8's session outcome:
`no (<reason>)` while a fix cycle or correction may continue or closing is
pending, or `yes (<reason>)` once the session is closed. Write the run record
to your session journal (`sys_journal_write_note`) as well.

## 8. Report and clean up

First handle session hygiene. Once the worker's report is collected, its run
record is written and no further turn is expected, close its session with
`sys_session_close(session_id=<conversation_id>)` and record `closed: yes
(<reason>)` in the run record. Never close a session a fix cycle or
correction may continue: leave it open and record `closed: no (<reason>)`
(for example `no (fix cycle may continue)`). A failed close is noted and is
not a task failure: record `closed: no (close failed: <error line>)` with the
error as one line per [error lines](references/report.md#error-lines). Under
`issue-pipeline`, record the close outcome with `task_state.py close` per
[state](../issue-pipeline/references/state.md#close) rather than re-recording
the run record; that updates `closed` without changing turn order, verdict or
`cause`. Elsewhere update the run record's `closed` field in your session
journal note and in the `AGENT-KIT-RUN` block you give the user.

Give the user the worker's report: its short final message, the report file
path, the `FACTORY-REPORT` block verbatim from the report file, and, when the
verdict is not `DONE` or `APPROVE` (or the user asks), the report body. Then
give the `AGENT-KIT-RUN` block exactly as
[the format](references/report.md#run-record) gives it (a summary table may
come before it, never in its place). Then:

- **Review and explore**: `git -C <repo> worktree remove <dir>` after the
  report is collected and the session is no longer running, when the worker
  used a worktree (an explore on the base checkout has none). A refusal
  means something wrote to the worktree: keep it and report its
  `git status --short`. Under `scope`, one worktree serves every worker and
  is removed when that task ends.
- **Implement**: leave the worktree and say where it is. Publish (commit,
  push, PR) only when the user asks, following the repo's rules.
- Post nothing to GitHub unless the user asks.
