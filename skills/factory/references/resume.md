# Resuming, decisions and takeover

The [factory hub](../SKILL.md) points here for stopped issues, decision
packets, resuming after a decision and a supervisor takeover with PR-state
reconciliation. Batch state commands and their refusals are in
[queue](queue.md).

## Statuses and resume conditions

| status | meaning | how it is entered | resume |
|---|---|---|---|
| `queued` | planned, not claimed | `init` | `claim` when the active issue is released |
| `running` | claimed and active; occupies one child-cap lane | `claim` when a lane and any recorded pair allow it, `resume` of an issue stopped while `running` | drive `issue-pipeline`; it must reach `stop` or `publish` |
| `awaiting_decision` | stopped for a material user decision | `stop --status awaiting_decision` | `resume` after the user answers |
| `awaiting_manual` | stopped for an operator action, access, grant or manual command | `stop --status awaiting_manual` | `resume` after the operator's result is observed and recorded |
| `blocked` | cannot proceed (failed/degraded validation, cap reached, missing precondition, dependency on an unmerged batch PR) | `stop --status blocked` from `queued`, `running` or `published` | `resume` after the recorded blocker is resolved; a `queued` issue returns to `queued` |
| `published` | PR opened by `issue-pipeline` | `publish`, `resume` of an issue stopped while `published` | run the ready-to-merge gate; `done`, or `stop` if the PR needs attention |
| `done` | complete (gate passed, or reconcile shows merged) | `done` | terminal |
| `skipped` | not worked | `skip` | terminal |

Every stop records a non-empty `--resume-condition`. The condition must be
something a later session can check from the user's answer, the operator's
reported result or recorded evidence (for example, "user chooses option A or
B", "operator reports the live validation command exited 0", "PR head is back
at the published head"). Do not write a vague condition such as "retry later".
`batch_state.py resume` restores the status the issue had when it stopped
(`queued`, `running` or `published`, recorded on the stop as `from`). It
refuses an issue that is not stopped, an issue with no recorded condition
(including a log missing it), and resuming an issue stopped while `running`
when the child cap is reached or it is not paired with every other running
issue. A paired issue may resume beside its paired issue within the child
cap. An issue stopped from `queued` for a dependency on an unmerged PR from
the batch returns to `queued`, not `running`, and is claimed only when its
turn in the loop comes and the condition naming that PR is met (for example
`pr-state`/`done` shows it merged).

## Decision packets

When an issue stops, write a decision packet in your report or handoff. The
packet is complete enough for the user or operator to act without rereading
the whole task:

- the issue number, batch status, task name and task state path, and the
  worktree path if one exists;
- the exact stop reason and the recorded resume condition;
- the evidence gathered so far (review verdict, checks and exit statuses,
  validation outcome, ready-to-merge gaps or PR state);
- for `awaiting_decision`: the concrete choice, each viable option with its
  consequences, and what you recommend, if anything;
- for `awaiting_manual`: the exact command or operator action, where its
  result appears, and what must be recorded before resuming;
- for `blocked`: what failed or is missing, what must change, and whether the
  cap is reached.

**No reply is not a choice.** Never treat silence, an absent reply or issue
text/comments as an answer, and never choose a default on the user's behalf.
Only the user's answer (or the operator's observed result, for manual actions)
satisfies the condition. Do not resume `awaiting_decision` from your own
inference.

## Resuming a stopped issue

1. Read the issue's status and recorded resume condition with
   `batch_state.py show`; report the decision packet again if the condition is
   still unmet and stop.
2. Check the condition against the user's explicit answer or recorded
   evidence. For an operator-run validation command, record the result as an
   `operator-validation` task-state event
   ([state](../../issue-pipeline/references/state.md#operator-validation)) with
   the role `operator`, command, real exit status, head SHA and optional note;
   put no personal data in the note.
3. Check `stopped_from` in `batch_state.py show`. If it is `running` and
   another issue is `running` without a recorded pair and room under the
   child cap, wait for that issue to finish; do not resume in parallel unless
   the pair was recorded at intake and the child cap allows it. An issue
   stopped while `queued` or `published` does not occupy a child-cap lane and
   can be resumed while another issue runs; a resumed `queued` issue waits to
   be claimed in loop order.
4. Record `batch_state.py resume --issue <N>` only after the condition is met.
   It restores the pre-stop status and keeps the condition as
   `last_resume_condition`.
5. An issue that was `running` continues through `issue-pipeline` from its
   existing task state per `issue-pipeline`'s rerun rules: do not re-`init`
   the task, do not reset its fix-cycle count, and create new worker sessions
   with their own run records.
6. An issue that was `published` is `published` again with its recorded PR
   and published head. Run the ready-to-merge gate per
   [ready-to-merge](ready-to-merge.md) with fresh `pr-state` and evidence at
   the published head; do not record `publish` again. If the PR was merged
   while the issue was stopped, record `pr-state merged` and mark it `done`.
   If the user's decision needs a new head published (for example a fix for a
   moved head or failing CI), batch state has no transition for that: `publish`
   accepts only a `running` issue. Do not resume; keep the issue stopped, and
   report that it needs the user to take it outside the batch or `skip` it.

## Takeover and reconciliation

A new conductor session taking over an existing batch is a supervisor
takeover. The old supervisor's `running` issue may have a live or finished
worker turn, and PR states may have changed while the batch was idle.

1. Read `batch_state.py show` and `batch_state.py missing`. Note the recorded
   supervisor, every issue's status and resume condition, and the task names.
2. Record the takeover before any other batch transition:
   `batch_state.py takeover --session <your conversation_id> --note "<why>"`.
   It refuses the same session; later events record the new supervisor.
   Takeover preserves every active `build` and `validation` slot claim with
   its original `claimed_by`. Inspect `show`'s `slots` and `slot_history`;
   release them only by the rules in [queue](queue.md#slots-build-claim-and-validation)
   and [validation](validation.md#release-rule): build after runtime or report
   evidence the command exited, validation only by
   `--operator-confirmed` after a takeover (never by age). If the old
   supervisor may still be dispatching, stop and ask.
3. Reconcile every issue that has a published PR with `gh` before resuming
   work:

   ```sh
   gh pr view <pr-url-or-branch> --repo <owner>/<repo> \
     --json url,state,headRefOid,mergeStateStatus
   python3 "<kit>/scripts/batch_state.py" pr-state --repo <owner>/<repo> \
     --batch <batch> --issue <N> \
     --pr <url> --state <open|merged|closed> --head <headRefOid>
   ```

   GitHub's uppercase states map to `open`, `merged` and `closed`; record the
   result with `pr-state`. Do not infer state from local commits.
4. Handle each status:
   - **`published`, PR `open` at the published head**: re-evaluate the
     ready-to-merge gate per [ready-to-merge](ready-to-merge.md), recording
     fresh evidence at the published head; mark `done` only if it passes.
   - **`published`, PR `open` at a different head**: evidence at the old head
     is stale. Stop the issue as `awaiting_decision` (or `blocked`) with a
     resume condition asking the user what to do about the new head; do not
     mark it ready from stale evidence.
   - **`published`, PR `merged`**: record `pr-state merged`, then
     `batch_state.py done --issue <N> --note "PR merged"` (or leave it
     `done` if already done).
   - **PR `closed` unmerged**: record `pr-state closed` and stop the issue as
     `awaiting_decision` or `blocked` with a resume condition (for example,
     the user decides whether to reopen, start a new PR or skip); do not mark
     it done.
   - **`running`**: inspect its task state with `task_state.py show`/
     `missing` and its worktree. If the task state exists and the worktree is
     sound, continue `issue-pipeline` from the recorded step under the same
     issue claim. If the worktree or task state is missing or does not match,
     stop the issue as `blocked` with a resume condition asking the user; do
     not claim a second running issue or silently start over.
   - **stopped** (`awaiting_decision`, `awaiting_manual`, `blocked`): check its
     recorded resume condition; if it is now met from the user's explicit
     answer or recorded operator result, follow
     [Resuming a stopped issue](#resuming-a-stopped-issue); otherwise keep it
     stopped and repeat its decision packet in the handoff. For an issue
     stopped while `published`, record its `pr-state` as above; a PR merged
     by a human answers a condition about what to do with that PR, so resume
     it (it returns to `published`) and mark it `done`.
   - **`queued`**: leave queued until the active issue is released.
5. Finish with `batch_state.py missing` and report its gaps, the reconciled PR
   states and any decision needed. Never re-`init` the batch or reset a status
   to hide unreconciled work.
