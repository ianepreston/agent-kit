---
name: delegate
description: Hand one task to one agent-kit worker and bring back its report with a record of what it ran on: a review or second opinion of a PR, branch or diff (critic), a read-only question about a codebase (scout), or one bounded implementation (builder, escalating to builder-strong). Use when the conductor is asked for a second opinion, an independent review, an exploration, or one small change done by a worker; not for implementing a whole issue end to end or running a batch.
---

# Delegate one task

One task, one worker, one report. You (the conductor) choose the worker,
prepare where it runs, write its packet, dispatch it, collect its
FACTORY-REPORT, record what it actually ran on, and report back. Workers
never delegate further, and you never do a worker's job yourself.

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
finding; a second correction cycle is needed; or the user marked the task
`hard`. Record each escalation and its trigger in the run record.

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

Always give the worker an absolute directory; it confirms it before working.

- **Review**: a throwaway detached worktree at the head under review, from
  freshly fetched refs:
  `git -C <repo> fetch origin` then
  `git -C <repo> worktree add --detach <dir> <head>`. For a PR take
  `baseRefName`, `headRefOid`, `body` and `url` from
  `gh pr view <N> --json …`; base is
  `git merge-base origin/<baseRefName> <head>`. For uncommitted edits use
  the repo procedure's snapshot recipe and review the snapshot SHA.
- **Implement**: an existing worktree and branch the user named, or a new
  one from freshly fetched `origin/<default>` per the repo's `AGENTS.md`.
  Never the user's own checkout. It stays after the turn: the edits are in
  it.
- **Explore**: the repo checkout as it is, or a detached worktree when the
  question is about a specific revision.

## 4. Write the packet

The packet is the worker's whole context: it has not seen this
conversation. Give facts, not your conclusions. Quote frozen text (issue,
PR body) in the packet; when it is long, write it to a file outside the repo
and its worktree and give the absolute path and its `sha256sum`, so the run
can be replayed from exactly what the worker saw.

- **All roles**: the absolute directory; the role; the procedure path (or
  "none" for a scout); what is out of scope; "do not delegate"; the
  required report (each role's prompt holds its FACTORY-REPORT block).
- **Review**: base SHA, head SHA, PR URL and the PR body verbatim (the
  procedure's privacy scan covers it); the acceptance criteria as frozen
  text (the issue body and the comments that changed the design, not a link
  to re-fetch); the acceptance bar: the criteria plus
  correctness, security or data-loss defects reachable in normal use.
- **Implement**: branch, base SHA, acceptance criteria as frozen text,
  permitted files or contracts, the checks to run (exact commands, each in
  `timeout <s>`), and the git policy: edits stay uncommitted unless the user
  asked for commits; no push or PR either way.
- **Explore**: the question, and any files, SHAs or limits on how far to
  look.

## 5. Dispatch

A worker must run **in** its directory. A child session
(`sys_session_create` with the default placement) inherits your workspace,
not the packet's directory, so an opencode-native builder's edits to the
worktree are refused as outside its directory and its turn ends with no
report. Launch every worker as a host session on its directory instead:

1. Your `host_id`: `sys_session_get_info()` with no session_id. A
   sub-session's is null: use the first non-null `host_id` up its
   `parent_session_id` chain.
2. `sys_session_create(agent_id=<roster agent_id>, placement="host",
   host_id=<host_id>, workspace=<absolute dir from step 3>,
   title=<role>-<subject>-<n>)` with no message, so the session starts
   idle. Record the returned `conversation_id`.
3. `sys_session_get_info(session_id=<conversation_id>)`: `workspace` must be
   the packet's directory. Anything else: do not send; report it.
4. `sys_session_message(session_id=<conversation_id>, message=<packet>)`.
   The packet's first line is `purpose: <purpose from step 1>`. This
   message, and every continuation, is what the user asked you to do by
   asking you to delegate.

If create or message errors, times out or returns no handle, the session
may still exist: `sys_session_list(created_by_this_session=true)` and look
for the title before trying again. Found: use it. Not found: retry under a
new title. A message that was `queued` was accepted: never resend it.

**Wait for the turn.** A host session's replies are not forwarded to you
and there is no wake notice. `sys_timer_set(seconds=60, repeat=true,
note=<conversation_id>)`, and end your own turn saying what is running. On
each firing, `sys_session_get_info(session_id=…)`: still `running`, keep
waiting; `idle` (or failed), `sys_timer_cancel` and go to step 6. Answer
any `pending_elicitations` only if the packet already covers them;
otherwise ask the user.

## 6. Collect the report

A worker turn's outcome is its final message's FACTORY-REPORT block
([contract](references/report.md)), not its status or a summary. Read it
with `sys_session_get_history(conversation_id=…)`, raising `tail_items` and
`content_max_chars` until the last assistant message is whole.

- **Block present and complete**: that is the outcome.
- **Missing or incomplete**: continue the **same** session once
  (`sys_session_message`, then wait as in step 5), asking it to end its
  turn with its FACTORY-REPORT. On opencode-native a policy denial ends the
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

Fill the run record ([format](references/report.md#run-record)) and
compare it with the roster row. A different model, effort or harness is a
**mismatch**: put it first in your report, because the result came from a
different worker than intended. Write the run record to your session
journal (`sys_journal_write_note`) as well.

## 8. Report and clean up

Give the user the worker's report (its findings in full for a review, its
answer for an exploration, its diff summary and checks for an
implementation), then the worker's FACTORY-REPORT block verbatim, then the
`AGENT-KIT-RUN` block exactly as [the format](references/report.md#run-record)
gives it (a summary table may come before it, never in its place). Then:

- **Review**: `git -C <repo> worktree remove <dir>` once the session is no
  longer running. A refusal means something wrote to the worktree: keep it
  and report its `git status --short`.
- **Implement**: leave the worktree and say where it is. Publish (commit,
  push, PR) only when the user asks, following the repo's rules.
- Post nothing to GitHub unless the user asks.
