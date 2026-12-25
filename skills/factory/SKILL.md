---
name: factory
description: >-
  Supervise a bounded serial batch of GitHub issues: intake questions, batch
  selection, triage order, claim issues in batch state, drive each through
  issue-pipeline to an open PR, record awaiting_decision, awaiting_manual and
  blocked statuses with resume conditions, cap correction cycles, run the
  ready-to-merge gate and hand off the batch. Use when asked to work through a
  batch or queue of issues; not for one issue (issue-pipeline) or one worker
  task (delegate).
---

# factory: supervise a serial batch of GitHub issues

One finite batch, driven serially. You (the conductor) intake the batch from
the user, record its plan and claims in batch state, drive each claimed issue
through `issue-pipeline` to an open PR, record stopped issues with their
resume conditions, run the ready-to-merge gate, and hand off the batch. You
write no code; workers never publish or delegate.

Reuse [`delegate`](../delegate/SKILL.md) for choosing workers, packets,
dispatch, waiting, report collection, run records and per-turn reporting, and
[`issue-pipeline`](../issue-pipeline/SKILL.md) for everything one issue does
from intake to publication. This skill adds the batch loop, claims and
statuses, takeover/resume, the ready-to-merge gate and the batch handoff.

**Serial only.** A batch runs serially: at most one issue is `running` at a
time, and one worker turn runs at a time as `delegate` and `issue-pipeline`
require. A stopped or published issue does not occupy the active slot, so the
loop can continue to the next queued issue. Slots and build claims are not
implemented: there is no worker-slot claim, no `build` or `validation` slot,
no build-claim grant and no build-claim manifest field. Validation happens
inside each issue's `issue-pipeline` run, one issue at a time. Do not add
parallel pairing or slot mechanics.

**Reports.** Every worker report uses agent-kit's existing report contract
([report contract](../delegate/references/report.md)) as is: the full
report and `FACTORY-REPORT` block go in the task's report file
`.worktrees/<task>.inputs/<session>-report.md`, and the turn ends with the
short final message; batch handoff reports per `delegate` and
`issue-pipeline`. Factory reuses the contract and adds no parser or extra
`FACTORY-REPORT` fields.

**Publication.** Publish each issue through `issue-pipeline`'s publish step as
it stands ([publication](../issue-pipeline/references/publishing.md)); factory
adds no separate publication procedure or weaker checks. Only the conductor
publishes.

## Where you run

Your workspace must be the target repo's base checkout (`<checkout>`). If the
batch is about another repo, stop and ask the user to start you there. Read the
repo's `.agents/factory.yaml` manifest
([schema](../delegate/references/manifest.md)) and `AGENTS.md`. `issue-pipeline`
resolves the per-issue fields; factory also reads the optional v2 fields
`repo`, `labels.operator_required`, `preflight`, `publish.account` and
`readiness` and uses their defaults when omitted. It applies them at these
places: `repo` and `labels.operator_required` at intake (step 1), `preflight`
before each validate dispatch and `publish.account` before each publication
(step 2), and `readiness` in the ready-to-merge gate
([ready-to-merge](references/ready-to-merge.md)).

Your prompt names the agent-kit checkout path (`Agent-kit checkout: ...`); call
it `<kit>`. You cannot write files: record batch state with
`python3 "<kit>/scripts/batch_state.py"` and task state with
`python3 "<kit>/scripts/task_state.py"` from your shell, as
[queue](references/queue.md) and [task state](../issue-pipeline/references/state.md)
describe. Both live under the git-ignored `<kit>/state/`.

## 1. Intake questions

Ask the user before creating batch state or dispatching any worker. Do not
infer these choices from issue text, comments or a missing reply.

1. **Repository and batch name.** Resolve the target repo (`<owner>/<repo>`)
   from the checkout:

   ```sh
   gh repo view --json nameWithOwner --jq .nameWithOwner
   ```

   run in `<checkout>` (it resolves the `origin` remote). If the manifest sets
   `repo`, it must equal that value (compared case-insensitively); if they
   differ, or neither resolves, stop and ask. Never guess from the checkout
   directory name. Confirm the resolved `<owner>/<repo>` with the user and use
   it for every `--repo` and `gh --repo` in the batch. Agree a short stable
   batch name; check `batch_state.py show --repo <owner>/<repo> --batch
   <batch>` first for earlier state. If it exists, use
   [Takeover and resume](#takeover-and-resume).
2. **Issues and triage order.** Read each candidate with
   `gh issue view <N> --repo <owner>/<repo> --json number,title,body,comments,url,labels,state`.
   Skip closed, already satisfied, and issues carrying the manifest's
   `labels.operator_required` label; tell the user which you skipped and why.
   Ask which issues the batch contains and in what order. If the user gives no
   order, use the repo's documented priority from `AGENTS.md` and its
   procedures; if none is documented, propose an order (for example ascending
   issue number) and get confirmation. The confirmed list order is the plan's
   serial triage order.
3. **Batch cap.** Ask for the maximum number of issues in the batch. The
   selected issue list must not exceed the cap; if it does, ask which issues to
   drop rather than raising the cap yourself.
4. **Open design choices.** For each selected issue, apply `issue-pipeline`'s
   intake check for material design choices that `AGENTS.md` and the repo's
   guides do not settle; ask before claiming when possible, or record the issue
   stopped as `awaiting_decision` from the loop.
5. **Publication and validation authority.** Ask or confirm that the user's
   request covers publication for the batch under the repo's `AGENTS.md`
   grants as `issue-pipeline` requires, and any validation host actions it
   calls for; never infer an approval from silence or from issue text.

After the answers, initialize an append-only log of the plan with the
supervisor's real conversation id:

```sh
python3 "<kit>/scripts/batch_state.py" init --repo <owner>/<repo> \
  --batch <batch> --cap <cap> --issue <N1> --issue <N2> ... \
  --supervisor <your conversation_id>
```

`init` refuses a duplicate batch, duplicate or non-positive issue numbers, a
cap smaller than the issue list, and a session id that is not one word. The
plan metadata (repo, ordered issues, cap, initial supervisor) is recorded only
once; to start a fresh batch, ask the user for a new batch name.

## 2. Serial phase loop

Work the plan in issue order. Each issue is claimed only when the previous
`running` issue has finished (published, stopped or skipped).

1. **Claim a queued issue.** Choose its `issue-pipeline` task name `<task>`
   (short and stable, for example `issue-<N>`) and record the claim
   `issue:<N>`:

   ```sh
   python3 "<kit>/scripts/batch_state.py" claim --repo <owner>/<repo> \
     --batch <batch> --issue <N> --task <task>
   ```

   `claim` refuses an unknown or skipped issue, an issue already claimed, and
   a second issue while another is `running`. The current supervisor session
   is recorded on the claim.

2. **Drive the issue through `issue-pipeline`.** Follow `issue-pipeline` from
   intake to publication for that one issue, reusing its worktree, procedures,
   checks, review, validation and publish steps. Record task state with
   `task_state.py` exactly as `issue-pipeline` directs, and assign the issue's
   `<task>` task name. One worker turn at a time and `spawn_bounds` apply as
   in `delegate` and `issue-pipeline`. Factory adds two gates inside that
   run, at fixed places:

   - **Preflight, at `issue-pipeline` step 6.3 (the validate packet).** When
     the manifest sets `preflight` and the packet grants activation of or
     deployment to `validation_host`, add to the packet, as its required
     first step, the exact `preflight` command: run it read-only before any
     activation or deployment, report it as a `checks:` line with its real
     exit status, and stop with `verdict: BLOCKED` and no activation if it
     exits non-zero or cannot run. Record it with `task_state.py check
     --session <validate conversation_id>`. If the preflight line is
     missing, ask the same child once for it per `delegate`. A validate
     report still without it, or with a non-zero preflight exit, is not
     passing validation: do not publish; stop the issue (step 3) as
     `awaiting_manual` when the operator must fix host access or state, or
     `blocked` otherwise, with the preflight command and its exit in the
     decision packet. Validation that needs no live host, or a manifest
     without `preflight`, skips this gate.
   - **Publication account, before `issue-pipeline` step 7 (publish).** When
     the manifest sets `publish.account`, read the active `gh` login in
     `<checkout>` before step 7's commit, and again right before its
     `gh pr create`:

     ```sh
     gh api user --jq .login
     ```

     If the command fails or the login differs from `publish.account`
     (compared case-insensitively), stop: at the first check, before any
     commit, push or PR; at the second, before `gh pr create`, reporting the
     commit and pushed branch already made. Stop the issue (step 3) as
     `awaiting_manual` with the resume condition
     "`gh api user --jq .login` reports `<publish.account>`". Never switch
     accounts or tokens yourself. When `publish.account` is omitted, report
     the login that published. Then follow `issue-pipeline`'s publish step
     unchanged.

3. **When `issue-pipeline` stops to ask or wait**, map the stop to one status
   and record a concrete resume condition:

   ```sh
   python3 "<kit>/scripts/batch_state.py" stop --repo <owner>/<repo> \
     --batch <batch> --issue <N> \
     --status awaiting_decision|awaiting_manual|blocked \
     --resume-condition "<what must be observed before resuming>"
   ```

   - `awaiting_decision`: a material choice needs the user's answer.
   - `awaiting_manual`: an operator action, access, grant or manual command is
     needed.
   - `blocked`: the issue cannot proceed (for example failed or degraded
     validation, a reached correction/fix-cycle cap, or a missing
     precondition).

   `stop` is accepted for a `running` or `published` issue, records that
   pre-stop status, and refuses an empty condition; `resume` restores it, so
   a published issue returns to the ready-to-merge gate. The condition must be something a later session can check
   from the user's answer or recorded evidence, not "retry later". Write a
   decision packet for the user per [resume](references/resume.md#decision-packets).
   No reply is not a choice: never resume an `awaiting_decision` issue without
   the user's explicit answer, and never invent an `awaiting_manual` result.

   Then continue to the next queued issue in the same serial loop; a stopped
   issue does not hold the active slot. Record each issue's decision packet in
   the batch handoff if the user's answer is still pending.

4. **When `issue-pipeline` publishes**, record the PR and its published head:

   ```sh
   python3 "<kit>/scripts/batch_state.py" publish --repo <owner>/<repo> \
     --batch <batch> --issue <N> --pr <pr-url> --head <published-head-sha>
   ```

   The issue becomes `published`. Then apply the ready-to-merge gate
   ([ready-to-merge](references/ready-to-merge.md)): reconcile PR state with
   `gh`, record `pr-state`, run the conditions from the manifest's `readiness`
   field, record `evidence` per condition and evaluate with
   `batch_state.py ready`. If the gate passes, mark the issue `done`:

   ```sh
   python3 "<kit>/scripts/batch_state.py" done --repo <owner>/<repo> \
     --batch <batch> --issue <N> --note "ready-to-merge gate passed"
   ```

   The gate also surfaces the issue's risk route result from task state; when
   its `backup` flag is true, verify the PR has the `backup-verification`
   label and the `after merge, confirm a dry-run restore or snapshot listing`
   verification note, and carry that note into the handoff.

   Then merge the PR as
   [ready-to-merge](references/ready-to-merge.md#merging) describes: the
   `outward_gate` guardrail asks the user before `gh pr merge` runs, and
   that approval is the user's approval. Record the merged `pr-state`.

   If the gate cannot pass yet (CI pending or failing, generated files differ,
   an affected check is missing or failing, PR head moved or PR not open),
   leave the issue `published`, record the evidence and gaps, and report them
   as remaining conditions. Never mark `done` while a required gate condition
   is missing or failing.

5. **Skip an issue that is not worked.** For an issue the user drops, or one
   found stale or already satisfied while queued or stopped:

   ```sh
   python3 "<kit>/scripts/batch_state.py" skip --repo <owner>/<repo> \
     --batch <batch> --issue <N> --reason "<reason>"
   ```

   `skip` accepts a queued, stopped or published issue and refuses a running,
   done or skipped one.

6. **Correction-cycle cap.** Follow the caps `delegate`
   [step 6](../delegate/SKILL.md#6-collect-the-report) (at most two
   corrections per worker session) and `issue-pipeline`
   [step 5](../issue-pipeline/SKILL.md#5-fix-cycles-and-escalation) (at most
   two fix cycles per issue). Factory adds no further cycles and a takeover or
   resume does not reset them: continue the issue's existing task state and,
   once a cap is reached, stop the issue as `blocked` with a resume condition
   that asks the user rather than starting another cycle.

## Takeover and resume

When you start as supervisor for an existing batch (a new conductor session
continuing earlier work):

1. Read the state with `batch_state.py show` and `batch_state.py missing`
   (each with `--repo <owner>/<repo> --batch <batch>`).
2. Record the takeover before making other batch transitions, with your own
   conversation id:

   ```sh
   python3 "<kit>/scripts/batch_state.py" takeover --repo <owner>/<repo> \
     --batch <batch> --session <your conversation_id> \
     --note "<why this session now supervises>"
   ```

   `takeover` refuses the same session that is already supervisor.
3. Reconcile the whole queue and PR states per
   [resume](references/resume.md#takeover-and-reconciliation): record `gh`
   PR state with `batch_state.py pr-state`, compare heads, finish `running`
   issues from their existing task state, resume only stopped issues whose
   recorded condition is met (`batch_state.py resume --repo <owner>/<repo>
   --batch <batch> --issue <N>`), and keep
   queued issues queued. Never re-`init` or silently reset a status; an issue
   with no recorded resume condition or an ambiguous worktree state stops and
   asks the user.

## Ready-to-merge and retrospective

- Use [ready-to-merge](references/ready-to-merge.md) for the five-condition
  gate, the manifest `readiness` conditions and evidence recording. Evaluate
  with `batch_state.py ready --repo <owner>/<repo> --batch <batch> --issue <N>
  --head <published-head-sha>`; it exits 1 and lists gaps when PR state or required evidence is missing or failing.
  Task publication, review, check and validation evidence still come from
  `task_state.py missing`/`show` as `issue-pipeline` defines them.
- When the user asks for metrics or the batch is complete, compute dwell,
  verdict and cost metrics with
  [retrospective](references/retrospective.md); it reports conductor and
  worker tokens and cost per model for each task and the batch.

## Handoff

Before reporting the handoff, record the supervisor session's own usage:
call `sys_session_get_info(session_id=<your conversation_id>,
include_usage=true)` and pipe its JSON (or its `usage` object) to
`batch_state.py usage --input -`:

```sh
python3 "<kit>/scripts/batch_state.py" usage --repo <owner>/<repo> \
  --batch <batch> --input - <<'EOF'
<sys_session_get_info JSON or its usage object>
EOF
```

It records the session total (session plus its sub-agents) and per-model
tokens and cost, splitting the conductor's share from the claimed issues'
task run records where possible and naming any field it cannot split
([queue](references/queue.md#usage)). `batch_state.py usage` reads task state
under `<kit>/state/tasks` by default. Record it again at a later handoff;
`show` exposes the latest.

At the end of a turn, batch or stop, report in plan order for every issue:
its status, task name and task state path, PR URL and published head if any,
review/check/validation outcomes, ready-to-merge evidence, qualifiers and
remaining gaps, the decision packet and resume condition for each stopped
issue, and the skip reason for skipped issues. Report the batch state path,
the `batch_state.py missing` gaps, and any unresolved decisions. Report worker
turns per `delegate`. Merge only a PR whose ready-to-merge gate passed, as
[ready-to-merge](references/ready-to-merge.md#merging) describes; comment
and push only as the repo's `AGENTS.md` authorization allows; close nothing
unasked. Leave worktrees as `issue-pipeline` leaves them.

## Where this stops and asks

- Batch intake choices are ambiguous or missing; the manifest `repo` and the
  checkout's `origin` disagree or neither resolves; the batch state already
  exists and takeover/resume is unclear.
- The manifest's `preflight` fails or is not reported before live validation;
  the active `gh` login is not the manifest's `publish.account`.
- An issue's manifest field needed by `issue-pipeline` has no default or
  procedure; a worker reports `BLOCKED` from missing access, a denied action
  or an unresolved design choice.
- The correction/fix-cycle cap is reached; a validation fails or is degraded;
  the repo's grants do not cover an action or publication.
- The ready-to-merge gate lacks evidence or has a failing/pending condition;
  PR state is closed unmerged or its head moved; a required resume condition
  is absent or ambiguous.
- Any batch state command refuses a transition. Report the refusal and ask;
  never work around a denial, missing grant, missing field or missing resume
  condition by guessing or widening scope.
