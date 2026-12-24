---
name: delegate
description: >-
  Hand one task to one agent-kit worker and bring back its report with a record of what it ran on: a review or second opinion of a PR, branch or diff (critic), a read-only question about a codebase (scout), or one bounded implementation (builder, escalating to builder-strong). Use when the conductor is asked for a second opinion, an independent review, an exploration, or one small change done by a worker; not for implementing a whole issue end to end or running a batch.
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

## 1. Choose the worker

| task | role | purpose | default agent |
|---|---|---|---|
| review a change, second opinion | critic | `review` | `critic`, or `critic-alt` (below) |
| question about a codebase | scout | `explore` | `scout` |
| bounded implementation | builder | `implement` | `builder`; `builder-strong` on escalation |

The agent names carry the roster's suffix, if any: use the rows of the
roster in your prompt, and their `agent_id`, not these bare names.

**Critic vendor.** The critic's vendor must differ from the vendor of the
model that implemented the change. Find the implementer: a worker you
dispatched (its session's model), the PR's commit trailers or body
(`Co-Authored-By`, "Generated with"), or ask the user. Choose the critic row
whose `vendor` differs. Human-written or unknown: the default `critic`, and
say the implementer was unknown. No row differs: say so and stop; do not
review same-vendor.

**Escalation** (implementation only). Start on `builder`. Move to
`builder-strong`, in a new session, on the first of: the packet's checks
still fail after builder's own fix attempt; the critic returns a blocking
finding; a second fix cycle on the worker's own output is needed; or the
user marked the task `hard`. Record each escalation and its trigger in the
run record.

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
3. None: ask the user. A scout needs no procedure.

Record the procedure path and the repo commit it was read at.

## 3. Prepare where it runs

Your workspace is the repo's base checkout. Every worktree goes under
`<conductor workspace>/.worktrees/<task>`. Workers start in your workspace,
so give them the worktree path relative to that start directory
(`.worktrees/<task>`) and absolute
(`<conductor workspace>/.worktrees/<task>`). The target repo should
git-ignore `.worktrees/`; when it does not, it shows as untracked in the
base checkout, and the base-checkout check in step 5 ignores paths under
`.worktrees/`.

Resolve base and head from freshly fetched refs. Check the fetch's exit
status every time: a non-zero exit is a failed refresh, not an empty
answer. Record the result in `refs`
([run record](references/report.md#run-record)), including a base branch
tip that could not be refreshed.

- **Fetch succeeded**: resolve from `origin/...`. For a PR take
  `baseRefName`, `headRefOid`, `body` and `url` from
  `gh pr view <N> --json …`; base is
  `git merge-base origin/<baseRefName> <head>`.
- **Fetch failed** (for example ssh needs a key PIN, or git config rewrites
  an https URL to ssh): do not continue on local refs as if they were
  fresh. Fall back to `gh`, which uses the gh token rather than ssh: take
  `headRefOid` and `baseRefName` from
  `gh pr view <N> --json headRefOid,baseRefName`, and confirm the head
  commit exists with `gh api repos/<o>/<r>/commits/<sha>` or
  `gh pr checkout` in the worktree. If the head SHA `gh` reports is not
  present locally, stop and report it as a blocker; do not review a
  different commit. Resolve base from the local `origin/<baseRefName>` and
  record that its tip could not be refreshed.
- **Review**: a throwaway detached worktree at the head under review:
  `git worktree add --detach .worktrees/<task> <head>`. For uncommitted
  edits use the repo procedure's snapshot recipe and review the snapshot
  SHA.
- **Implement**: an existing worktree the user named if it is under
  `.worktrees/`, or `git worktree add .worktrees/<task> -b <branch>
  origin/<default>` per the repo's `AGENTS.md`. Never the base checkout.
  It stays after the turn: the edits are in it.
- **Explore**: the base checkout as it is, or a detached worktree when the
  question is about a specific revision:
  `git worktree add --detach .worktrees/<task> <rev>`.

Ensure the report directory exists before dispatch: `issue-pipeline` creates
`<checkout>/.worktrees/<task>.inputs/` in its `inputs` step; for a standalone
task run `mkdir -p <checkout>/.worktrees/<task>.inputs`. Workers write their
report files there and nowhere else
([report file](references/report.md#report-file)).

## 4. Write the packet

The packet is the worker's whole context: it has not seen this
conversation. Give facts, not your conclusions. Quote frozen text (issue,
PR body) in the packet; when it is long, write it to a file outside the repo
and its worktree and give the absolute path and its `sha256sum`, so the run
can be replayed from exactly what the worker saw.

- **All roles**: the worktree path, relative and absolute (step 3); the
  role; the procedure path (or "none" for a scout); what is out of scope;
  "do not delegate"; the exact report file path
  `<checkout>/.worktrees/<task>.inputs/<session>-report.md` (relative
  `.worktrees/<task>.inputs/<session>-report.md`), formed with the
  conversation id from step 5 before sending; the required report file and
  short final message ([contract](references/report.md#report-file); each
  role's prompt holds its FACTORY-REPORT block).
- **Review**: base SHA, head SHA, PR URL and the PR body verbatim (the
  procedure's privacy scan covers it); the acceptance criteria as frozen
  text (the issue body and the comments that changed the design, not a link
  to re-fetch); the acceptance bar
  ([Acceptance bar](../issue-pipeline/references/review.md#acceptance-bar)).
- **Implement**: branch, base SHA, acceptance criteria as frozen text,
  permitted files or contracts, the checks to run (exact commands, each in
  `timeout <s>`), and the git policy: edits stay uncommitted unless the user
  asked for commits; no push or PR either way.
- **Explore**: the question, and any files, SHAs or limits on how far to
  look.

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

**Dev-environment warm-up.** When the worker will run in a worktree you
created and its packet runs a command under the manifest's
`dev_environment.command_prefix` (for example, the check), enter the dev
environment once there yourself before the first send, with the shared
hooks hashed immediately before and after, per
[publishing](../issue-pipeline/references/publishing.md#warm-up-each-fresh-worktree);
`issue-pipeline` does this for every worktree it creates and records each
outcome in its task state. A hooks change
from the warm-up is the prefix's accepted side effect: report it to the
user as `changed (<paths>)`, do not revert it, and do not count it against
the worker.

**Base-checkout check.** Before the first send to a worker, and after any
warm-up, record your workspace's HEAD,
`git status --porcelain=v1 --untracked-files=all` (excluding paths under
`.worktrees/`), and the shared hooks hash listing from
the read-only recipe in
[publishing](../issue-pipeline/references/publishing.md#dev-environment-hook-rewrites)
run against the base checkout. After every worker turn, compare all three.
Any change: report it to the user with the paths (for hooks, the changed
hook paths), do not revert it yourself (you write no code), treat that
worker turn as a failure, and record `changed (<paths>)` in the run record's
`base-checkout` field; otherwise record `unchanged`.

### Wait for the turn

This rule covers every worker turn: the packet, a correction, a
continuation. A worker finishes by waking you with a sub-agent completion
notice and putting its final message in the inbox: the completion notice
and `sys_read_inbox` are the primary signal. Use `sys_timer_set` only as a
fallback for a notice that does not arrive.

A turn has ended only on one of:

- A sub-agent completion notice followed by `sys_read_inbox` returning that
  worker's result.
- At a timer check, `idle` status corroborated by
  `sys_session_get_history`: the history's last item is an assistant
  message, and it follows the most recent send (packet, correction or
  continuation). An assistant message followed by a tool call or tool
  result does not count.
- `failed` status, or `idle` with an explicit error after the most recent
  send that the worker did not carry on past: no assistant message and no
  tool call by the worker comes after the error. Items that only report on
  the error, such as its tool result or a harness notification, are not the
  worker carrying on. A denied or refused tool call is an explicit error:
  on opencode-native a policy denial ends the worker's turn with no final
  message. An error before the most recent send belongs to an earlier turn
  and does not count.
- `idle` past the stall threshold: at two timer checks in a row the status
  is `idle`, the history has no item newer than at the previous check, and
  `last_activity_at` is more than 10 minutes old. Tell the user it has gone
  quiet and what its history last shows, and treat the turn as ended so
  step 6 can send its one continuation.

Any other `idle` (for example the send, or a tool call or a tool result
with no error, as the history's last item) is not finished: reschedule as
for `running`.

A child's status alone is not a finished signal. The issue that added this
rule saw an opencode-native child report `idle` with only its packet in
history while it was still mid-turn; it is not known whether `claude-sdk`
children do the same, so this rule applies to every harness.

1. After sending a turn, set one fallback timer for the first check at
   about 10 minutes: `sys_timer_set(seconds=600, note=<conversation_id>)`.
   Timers of 2 minutes or more in a top-level session are saved on the
   server when it supports that; shorter timers, and timers in sub-agents
   or side chats, live only in runner memory. Check `durable` in the
   result. When it is `false`, the timer is lost on a runner restart:
   still rely on the completion notice and `sys_read_inbox`, and on the
   user's next turn or any later wake-up, run the status-and-history check
   from step 2 before assuming it is still running. Do not use a repeating
   timer.
2. When a completion notice arrives, call `sys_read_inbox`, then
   `sys_timer_cancel`, run the base-checkout check for that turn, and go to
   step 6. When the timer fires, drain `sys_read_inbox` first, then
   `sys_session_get_info(session_id=…)`, and for `idle` also
   `sys_session_get_history(conversation_id=…)`:
   - Ended by the rule above (`idle` with an assistant message as the last
     item after the latest send, `failed`, `idle` with an explicit error
     such as a denied call after the latest send and no assistant message
     or tool call by the worker after it, or `idle` past the stall
     threshold): `sys_timer_cancel`, run the base-checkout check for that
     turn, and go to step 6.
   - Any other `idle`: not finished. Note the history's last item for the
     next check and reschedule as for `running`.
   - `running` with pending requests (`pending_elicitations` or an
     approval): tell the user what it is waiting for. Answer them only if
     the packet already covers them; otherwise ask the user.
   - `running`, no pending request, and recent last activity: say nothing
     to the user, or at most one short line, and never repeat the same
     status. Reschedule with twice the interval, capped at about 30
     minutes (10, 20, 30, 30, … minutes).
   - `running` but quiet past the stall threshold, 10 minutes since its
     last activity: tell the user it has gone quiet and what it was last
     doing.
3. Tell the user when the worker finishes, blocks, waits on an approval, or
   has gone quiet past the threshold.

## 6. Collect the report

A worker turn's outcome is its report file, named by the short final message
in the `sys_read_inbox` result
([contract](references/report.md#short-final-message)): the verdict, the
report path `<checkout>/.worktrees/<task>.inputs/<session>-report.md`, and a
few summary lines. The full report body is in that file. Collect the short
final message from `sys_read_inbox`; when the inbox text is truncated or
missing, read it with `sys_session_get_history(conversation_id=…)`, raising
`tail_items` and `content_max_chars` until the last assistant message is
whole.

- **Report file present and complete**: that is the outcome. Read the report
  file only when its verdict is not `DONE`/`APPROVE`, or when you need a
  finding's details for a fix packet. The report's `FACTORY-REPORT` block is
  authoritative; a short final message whose verdict or path disagrees with
  it is a malformed report. In `issue-pipeline`, record it with
  `task_state.py run --from-report <path>` as step 7 and
  [issue-pipeline step 3.4](../issue-pipeline/SKILL.md#3-implement) describe.
- **Missing or incomplete report file** (the file is absent, or has no
  complete `FACTORY-REPORT` block with all fields, or fails validation): a
  missing report, handled by the continuation below.
- **`verdict: BLOCKED` from a mistake in the packet** (the body's reason
  names a wrong path, missing input, wrong base or wrong procedure): the
  worker did its job. Fix the packet and send the correction to the
  **same** child (`sys_session_send(session_id=<conversation_id>,
  args={input: <correction>, purpose: <same purpose>})`) so it keeps its
  context; do not start a new session. The correction must say that the new
  report file replaces the earlier one, give the same report path, and end
  with the short final message. Wait as in
  [Wait for the turn](#wait-for-the-turn).
  Record each correction in `corrections` ([run record
  format](references/report.md#run-record)). Send at most two corrections
  per worker session; if a second correction still leaves a packet error,
  stop and report to the user.
- **Missing or incomplete**: send this continuation only after a turn has
  actually ended by [Wait for the turn](#wait-for-the-turn); any other
  `idle` is still running and is waited on, not continued. Continue the
  **same** child once (`sys_session_send(session_id=<conversation_id>,
  args={input: <continuation>, purpose: <same purpose>})`, then wait as in
  [Wait for the turn](#wait-for-the-turn)), asking it to write its full
  report and `FACTORY-REPORT` to the packet's report file path and end its
  turn with the short final message. A missing report file is handled the
  same way: one continuation. On opencode-native a policy denial ends the
  worker's turn with no final message; this continuation is what recovers
  it. Quote the denied call from the history in your report.
- **Still missing**: the task failed; say so. Never treat a failed or
  silent worker as "no findings".

Budget (`403 BUDGET_EXCEEDED`), authentication (401/403 about auth,
`needs-auth` harness) and gateway errors are failures of that agent, not
verdicts. Report the error. For a review, offer the other critic row only
if its vendor still differs from the implementer.

## 7. Record what it ran on

Do not trust the roster or `tiers.env` for what ran: a session can run on a
different model than its agent names. For each worker session:

- `sys_session_get_info(session_id=…, include_usage=true)`: `model`,
  `reasoning_effort`, per-model usage and cost.
- `sys_agent_get(session_id=…)`: agent name, version, harness, and the
  description, whose `agent-kit <commit> dirty=<bool>; role …; tier …`
  record says what install put there.

Fill the run record ([format](references/report.md#run-record)) from your
session checks and the worker's report file, and compare it with the roster
row. A different model, effort or harness is a **mismatch**: put it first in
your report, because the result came from a different worker than intended.
Write the run record to your session journal (`sys_journal_write_note`) as
well.

## 8. Report and clean up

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
  `git status --short`.
- **Implement**: leave the worktree and say where it is. Publish (commit,
  push, PR) only when the user asks, following the repo's rules.
- Post nothing to GitHub unless the user asks.
