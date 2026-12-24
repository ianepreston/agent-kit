---
name: issue-pipeline
description: >-
  Take one GitHub issue in the target repo from intake to an open PR: freeze the issue text and design-changing comments, make a worktree off origin/<default>, dispatch builder on the repo's implement phase, record the repo's check, review cross-vendor with a critic, handle fix cycles and escalation to builder-strong, run the validate phase under the repo's grant, publish and verify the published tree. Use when asked to implement or resolve one GitHub issue end to end; not for a single review, exploration or bounded change (delegate) or a batch (factory).
---

# issue-pipeline: one issue to an open PR

One issue, one PR. You (the conductor) intake the issue, prepare its
worktree, dispatch the repo's phases to workers, record state, and publish.
You write no code; workers never commit, push or open a PR. Reuse
[`delegate`](../delegate/SKILL.md) for choosing workers, packets, dispatch,
waiting, report collection, run records and per-turn reporting; this skill
adds the issue-to-PR flow, checks, escalation, validation, publication and
task state.

## Where you run

Your workspace must be the target repo's base checkout (`<checkout>`). If
the task is about another repo, stop and ask the user to start you in that
repo's checkout.

Read the target repo's `.agents/factory.yaml` manifest
([schema](../delegate/references/manifest.md)) and `AGENTS.md`. `delegate`
reads the manifest's `version`, `agents_md` and `phases`, and
`dev_environment.command_prefix` only for its warm-up; this skill also
reads the `grants` pointer, `check`, `dev_environment`,
`validation_host` and `phases.publish`. A version 1 manifest still works
for `delegate`. Apply the schema's v2 defaults (no `dev_environment`:
plain `git commit`; no `validation_host`: no dev validation host); for a
field this skill needs that has no default, or any v2 field missing from a
v1 manifest when it is needed, ask the user instead of guessing.

Your prompt names the agent-kit checkout path (`Agent-kit checkout: ...`).
Call it `<kit>`. Record task state only by running
`python3 "<kit>/scripts/task_state.py"` from your shell: your file-writing
tools are denied, and the script writes under
`<kit>/state/tasks/<owner>/<repo>/<task>/` outside the target repo and
worktree. The CLI and layout are in [task state](references/state.md).

**You cannot write files.** Everything you hand to a command as text (the
frozen issue, a run record, a commit message, a PR body) goes in on stdin:
a pipe from `gh ... --jq`, or a quoted heredoc (`<<'EOF'`) whose delimiter
does not occur in the text. Quote the delimiter so the shell expands
nothing (`usage: <model>=$0.12` must stay as written); never use `echo`, an
unquoted heredoc or a temporary file.

## Dispatch budget

The conductor's `spawn_bounds` guardrail allows at most three
`sys_session_send` calls per turn; `sys_session_create` is not counted. Any
inbound message, the user's or a sub-agent completion notice, starts a new
turn and resets the count. A worker turn (packet, correction or
continuation) is one send. Run one worker turn at a time anyway: after a
send, wait for the turn per `delegate`'s
[Wait for the turn](../delegate/SKILL.md#wait-for-the-turn) before the next
dispatch, instead of launching another worker in the same turn. If the
bound refuses a dispatch, report the error and wait for the next completion
notice or ask the user; never work around it by launching another agent or
doing the worker's job yourself.

## 1. Intake

1. Resolve the issue's repo `<owner>/<repo>`, number and URL. Read the issue
   body and all comments:

   ```sh
   gh issue view <N> --repo <owner>/<repo> \
     --json number,title,body,comments,url,labels
   ```

   Read the comments too: the design is often renegotiated there. Note
   what the issue asks for, what it rules out (binding), open choices,
   linked issues/PRs, and whether the issue is stale or already satisfied
   (then report and stop; do not manufacture a diff). A request that is
   only to inspect ("take a look at #N") authorizes reading and reporting
   only: stop with the report; no implementation, worktree, publish or
   PR.
2. Check for earlier state for this issue (`task_state show`; see
   [Reruns](#reruns-resume-or-start-over)) before creating any.
3. Freeze the issue text. Select the comments that change the design,
   scope or acceptance criteria; exclude discussion that does not. Freeze
   the title, body and each included comment (id, author, body verbatim)
   straight from GitHub through a pipe, so nothing is retyped:

   ```sh
   python3 "<kit>/scripts/task_state.py" init --repo <owner>/<repo> --task <task>
   gh issue view <N> --repo <owner>/<repo> --json title,body,comments --jq '
     "# " + .title + "\n\n" + .body
     + ([.comments[] | select(.id == "<id1>" or .id == "<id2>")
         | "\n\n## Comment " + .id + " by " + .author.login + "\n\n" + .body]
        | join(""))' |
     python3 "<kit>/scripts/task_state.py" freeze-issue --repo <owner>/<repo> \
       --task <task> --input - --source <issue-url> --comment <id1> --comment <id2>
   ```

   With no included comments, drop the `+ ([.comments[] ...])` term and
   every `--comment`. Give `<task>` a short stable name (for example
   `issue-<N>`). The command stores the text as the task state's `issue.md`
   and records its sha256 and the included ids. Use the frozen text, not a
   fresh issue fetch, as the acceptance criteria for the rest of the task.
4. Copy it where workers can read it. Workers run in `<checkout>`, and an
   opencode-native worker's directory gate can refuse a path outside it,
   which ends its turn; the task state stays the canonical copy:

   ```sh
   python3 "<kit>/scripts/task_state.py" inputs --repo <owner>/<repo> \
     --task <task> --dir <checkout>/.worktrees/<task>.inputs
   ```

   This copy's directory `<checkout>/.worktrees/<task>.inputs/` is also where
   every worker writes its report file,
   `.worktrees/<task>.inputs/<session>-report.md`
   ([report file](../delegate/references/report.md#report-file)); the
   directory exists from this `inputs` step before any dispatch.

   Every packet gives this copy's path, relative
   (`.worktrees/<task>.inputs/issue.md`) and absolute, with its sha256, and
   quotes the text when it is short.
5. If the issue leaves a material design choice open that `AGENTS.md` and
   the repo's guides do not settle, ask the user before dispatch. If the
   user marked the task or issue `hard` at intake, start implementation on
   `builder-strong` and record that escalation (step 5).

## Reruns: resume or start over

`init` refuses a task name that already has state, and state is never
deleted. Before intake, run
`task_state show --repo <owner>/<repo> --task <task>` (exit 2 means no
state).

- **Resume** the same task name when an earlier run of this task stopped to
  ask the user and the user's answer continues it, and its worktree
  `.worktrees/<task>` still exists on the recorded base. Do not re-run
  `init`, `base` or `procedure`; continue from the step that stopped. If
  the procedure worktree `.worktrees/<task>-base` is gone, recreate it at
  the recorded base SHA (step 2.3). You
  may re-run `freeze-issue` and `inputs` only with identical content (they
  are idempotent and refuse anything else). Worker sessions from the
  earlier run are finished: dispatch new ones, each with its own run
  record.
- **Start over** under a new task name (`issue-<N>-2`, `issue-<N>-3`, …),
  with a new worktree, branch and freshly fetched base, when the user asks
  to start over, the issue's frozen text or included comments must change,
  the earlier worktree is gone, or the base must move. Say in the report
  which earlier task it replaces.
- Unsure which applies: ask the user.

## 2. Worktree and procedures

1. When `origin` is an SSH remote on `github.com`, run the
   [SSH channel check](references/publishing.md#check-the-ssh-channel)
   before the fetch, and stop as it says if no master is open. Refresh the
   base branch from the target checkout. Check the fetch's exit status every
   time; on failure stop and report it as a blocker (do not build on stale
   refs or switch transport yourself):

   ```sh
   git -C <checkout> fetch origin <default>
   git -C <checkout> rev-parse origin/<default>
   ```

   Determine `<default>` from `origin/HEAD` or `gh repo view`; do not guess.
2. Create the task worktree off `origin/<default>` under the checkout:

   ```sh
   git -C <checkout> worktree add .worktrees/<task> -b <branch> origin/<default>
   ```

   `<branch>` follows the repo's branch naming; never the default or a
   protected branch. Confirm the worktree root is the task worktree, the
   branch is checked out and HEAD is the freshly fetched base SHA. Never
   use the base checkout as the task worktree.

   Record the base:

   ```sh
   python3 "<kit>/scripts/task_state.py" base --repo <owner>/<repo> \
     --task <task> --branch <default> --sha <base-sha>
   ```
3. Create the **procedure worktree**: a detached, read-only worktree at the
   base SHA that holds the repo's rules and procedures as they were before
   the change:

   ```sh
   git -C <checkout> worktree add --detach .worktrees/<task>-base <base-sha>
   ```

   The change under review or validation may edit `AGENTS.md` or a phase
   procedure (even the review procedure that judges it), or delete one.
   Workers therefore never take their rules from the worktree they work
   in: every packet names `AGENTS.md` and the phase procedure by their
   paths in the procedure worktree, relative
   (`.worktrees/<task>-base/<path>`) and absolute, and says to follow those
   and not the copies in the worktree under work. It is inside the
   checkout, so opencode-native workers can read it. Nobody writes to it.
   It stays for the whole task, including a stop that may be resumed, and
   is removed at the end (step 8).
4. Resolve each phase's procedure from the manifest in the procedure
   worktree (`implement`, `review`, `validate`, `publish`;
   `phases.<phase>`). Record its repo-relative path and the base commit:

   ```sh
   python3 "<kit>/scripts/task_state.py" procedure --repo <owner>/<repo> \
     --task <task> --phase <phase> --path <path> --repo-commit <base-sha>
   ```

   Read the repo's `agents_md` and the `grants` pointer there too, and
   follow the base versions yourself (for example, the review procedure's
   snapshot recipe). A missing phase or missing field: ask the user, do not
   guess.
5. **Warm up the dev environment.** When the manifest has
   `dev_environment.command_prefix`, enter it once in the fresh task
   worktree before the implement packet is sent, with the shared hooks
   hashed immediately before and after, per
   [publishing](references/publishing.md#warm-up-each-fresh-worktree):
   `(cd <worktree> && <command_prefix> true)`. Record the outcome in task
   state, unchanged too:
   `task_state hooks --step warm-up --worktree <worktree> --unchanged`, or
   `--changed <path>` per changed hook
   ([state](references/state.md#hooks)). A hooks change from it is the
   accepted side effect: report it in the final report and PR body as
   `changed (<paths>)`, never revert it. Take `delegate`'s
   base-checkout snapshot only after the warm-up. Warm up each review
   (step 4.2) and validate (step 6.2) worktree the same way before its
   worker's packet. The warm-ups and the commit (step 7) are the only
   places you run the prefix yourself.

## 3. Implement

1. Choose the implementer from the roster (`delegate`
   [step 1](../delegate/SKILL.md#1-choose-the-worker)): `builder`, or
   `builder-strong` when the task was marked `hard` or after an escalation.
   Use `purpose: implement` on every dispatch.
2. Write the implement packet per
   [`delegate` step 4](../delegate/SKILL.md#4-write-the-packet): worktree
   path relative and absolute, branch, base SHA, frozen acceptance
   criteria (the worker copy's path + sha256, and text when short),
   permitted files or scope boundaries, `AGENTS.md` and the `implement`
   procedure by their procedure-worktree paths (step 2.3), and the git
   policy: edits stay uncommitted; no commit, push, PR or
   issue comment (workers never publish). Add the exact check command:
   `timeout <timeout> <command>` from the manifest's `check`, prefixed by
   `dev_environment.command_prefix` when `dev_environment.apply_to_check`
   is true. Say that the check must run in the worktree in the foreground and
   be reported in `checks:` with its real exit status. Give the exact report
   file path
   `<checkout>/.worktrees/<task>.inputs/<session>-report.md` (relative
   `.worktrees/<task>.inputs/<session>-report.md`) once the conversation id
   is returned, and require the worker to write its report body and
   `FACTORY-REPORT` block there and end with the short final message
   ([the report contract](../delegate/references/report.md#report-file)).
3. Dispatch, wait and collect per `delegate`:
   [step 5](../delegate/SKILL.md#5-dispatch),
   [Wait for the turn](../delegate/SKILL.md#wait-for-the-turn),
   [step 6](../delegate/SKILL.md#6-collect-the-report) and
   [step 7](../delegate/SKILL.md#7-record-what-it-ran-on).
   Do not restate or bypass `delegate`'s wait rule. **Record every
   session** right after `sys_session_create` returns, before the first
   `sys_session_send`, for every worker this skill dispatches (implement,
   review and validate alike):

   ```sh
   python3 "<kit>/scripts/task_state.py" dispatch --repo <owner>/<repo> \
     --task <task> --session <conversation_id> --agent <roster agent name> \
     --phase implement|review|validate --title <title>
   ```

   It is idempotent per conversation id, so after a create that errored and
   was found again with `sys_session_list`, running it again is safe.
4. Build the session's `AGENT-KIT-RUN` block per `delegate` step 7 (its
   `resolved` line comes from `sys_session_get_info`, not the tier file) and
   record it from the worker's report file. There is one run record per
   worker session, as in
   [the run record](../delegate/references/report.md#run-record): record it
   after the session's first collected report, and again after **every**
   later turn of the same session (a correction, a continuation or a fix
   turn; its usage and verdict change), before the next dispatch; the
   latest record for a session replaces the earlier one. `--from-report`
   parses and validates the report's `FACTORY-REPORT` (all fields, END line,
   a role matching the session's phase and a verdict valid for it), takes
   the verdict from it so you do not retype `--verdict` (if you pass
   `--verdict` too, it must agree), and, when the report's `head` names a
   SHA, requires it to equal the `repo:` head in your `AGENT-KIT-RUN` block.
   A report with `head: none` (an implementer handing off uncommitted edits,
   while your block's `repo:` head is the turn's snapshot) is not compared;
   a review report must name a SHA, so a review is always compared. It
   refuses a malformed or incomplete report with a non-zero exit; treat that
   as a missing report per `delegate` step 6. Add `--import-checks` to record
   the report's `checks:` lines as check records for that session without
   retyping; add `--head <snapshot>` for an implement turn so imported
   checks carry that turn's snapshot (see [Checks](#checks)). Pass
   `--import-checks` only on the first `run` for each new report: recording
   the same report again with it appends its checks a second time. A
   session that ends with no report file has no `--from-report`; record it
   from a conductor-built block with `--verdict BLOCKED`. Record each escalation
   before the dispatch it causes:

   ```sh
   python3 "<kit>/scripts/task_state.py" run --repo <owner>/<repo> \
     --task <task> --from-report <report-path> \
     --import-checks --head <snapshot> --input - <<'EOF'
   AGENT-KIT-RUN
   task: ...
   ...
   END-AGENT-KIT-RUN
   EOF
   python3 "<kit>/scripts/task_state.py" escalation --repo <owner>/<repo> \
     --task <task> --from builder --to builder-strong --trigger <trigger>
   ```

   The phase comes from the session's `dispatch` record, and the report's
   `role` and verdict must fit it (`implement`/`DONE`/`BLOCKED`,
   `review`/`APPROVE`/`REQUEST_CHANGES`/`BLOCKED`,
   `validate`/`DONE`/`BLOCKED`). Name agents in `dispatch` and `escalation`
   exactly as the run records' `agent:` field does (roster names, with any
   suffix), and list the escalation in the escalated-to session's
   `escalations` field (`builder -> builder-strong: <trigger>`). `run`
   refuses a session with no `dispatch` record, an agent that differs from
   the dispatch, a verdict that does not fit, a malformed `escalations`
   field, a missing `AGENT-KIT-RUN` field, or a report that is malformed or
   disagrees with the run block. `missing` (step 8) checks that every
   dispatched session has its run record, that the last review approved the
   final implement turn, and that each escalation's trigger is shown by the
   records before it ([state](references/state.md#missing)).
5. If the report file is missing, malformed or incomplete, follow `delegate`
   [step 6](../delegate/SKILL.md#6-collect-the-report) (one continuation on
   the same child, only after
   [Wait for the turn](../delegate/SKILL.md#wait-for-the-turn)). Read the
   full report body only when the verdict is not `DONE`/`APPROVE` or you
   need a finding's details for a fix packet. If `verdict: BLOCKED` names a
   packet mistake, fix the packet on the same child per `delegate`; if it
   names an unresolved design choice, missing access or a denied command,
   stop and ask the user with the exact command and blocker; never work
   around a denial.

### Checks

The `builder` runs the manifest's check command, not you: it has the
worktree, can fix a failure in the same turn, and reports each command's
real exit status; you are the read-only conductor and would add only a
second long run. The packet still names the exact command and timeout.
Record every check in every worker report (and any check you run, such as
`git diff --check`) as it is collected. When you record a session with
`run --from-report <path> --import-checks`, the report's `checks:` lines are
appended as check records for that session without retyping: each becomes
one check record with that dispatched session's agent, phase and
conversation id, a `(expected <m>)` suffix becomes the expected status
(default 0), and `deferred: <reason>` becomes a deferred check. Pass
`--head <snapshot>` to that `run` for an implement turn so its imported
checks carry the turn's snapshot. Record a single check by hand with
`check --session <conversation_id>` when it is not imported from a report;
without `--session`, `--agent` must be the exact name of an agent dispatched
in the task (an undispatched name is refused). Pass `--expect <m>` when a
hand-recorded check has `(expected <m>)`; without it the expected status is
0. The record stores the expected status alongside the real exit status and
derives `passed` from whether they match.

```sh
python3 "<kit>/scripts/task_state.py" check --repo <owner>/<repo> \
  --task <task> --session <conversation_id> --command '<command>' --exit <n> \
  [--expect <m>] [--timeout <s>] --head <snapshot>
```

`--session` derives `--agent` and `--phase` from the session's `dispatch`
record; a `--phase` or `--agent` you also pass must agree with it. Record a
check no worker reported (for example `git diff --check` with `--phase
publish`) without `--session` or `--agent`; it needs no dispatch record.

For an implement turn, `--head` is the snapshot of the worktree after that
turn (take it per step 4.1 as soon as the report is collected), so failed
checks from different fix turns stay distinguishable. With
`--import-checks`, give the same `--head` to `run`.

A check reported as `deferred: <reason>` is recorded with
`--deferred '<reason>'` instead of `--exit`; it is not a pass and cannot
take `--expect`. A check whose exit status differs from its expected status,
or a timeout (124), is a failed check. A passing check whose expected status
is nonzero is not a failure. A failed check blocks review: go to step 5. A
deferred manifest check also blocks review unless the user accepts the
deferral. If the manifest check is missing from the implementer's report,
ask the same child once for it per `delegate`; if still missing, stop and
ask.

## 4. Review

1. Snapshot the uncommitted edits into a reviewable commit with the repo's
   review procedure recipe or the recipe in
   [review](references/review.md#snapshot-the-uncommitted-work); note the
   snapshot head SHA and its tree. The snapshot moves no ref, so the task
   worktree's HEAD stays at the base.
2. Give the critic its own throwaway worktree at the snapshot, per
   `delegate` [step 3](../delegate/SKILL.md#3-prepare-where-it-runs)'s
   Review bullet, one per review cycle `<n>`:

   ```sh
   git -C <checkout> worktree add --detach .worktrees/<task>-review-<n> <snapshot>
   ```

   Its HEAD is the snapshot, which the critic checks against its packet's
   head; never send a critic to the task worktree, whose HEAD is the base.
   Warm it up per step 2.5 before the critic's packet.
   Remove it after the report is collected and the session is no longer
   running, per `delegate`
   [step 8](../delegate/SKILL.md#8-report-and-clean-up).
3. Choose the critic whose vendor differs from **every** vendor that has
   implemented the change so far (after an escalation to `builder-strong`,
   both implementer vendors count). Use the roster rows; if a run record
   reports a model/harness `mismatch`, its vendor is not established, so
   stop and ask instead of risking same-vendor review. No differing row:
   stop and ask. Never review same-vendor.
4. Write the review packet per
   [`delegate` step 4](../delegate/SKILL.md#4-write-the-packet) and
   [review](references/review.md#packet): the review worktree (relative and
   absolute), base SHA, snapshot head SHA and tree, `AGENTS.md` and the
   `review` procedure by their procedure-worktree paths (step 2.3; the
   change may have edited the copies in the review worktree), frozen
   acceptance criteria (worker copy path + sha256), the acceptance bar
   ([Acceptance bar](references/review.md#acceptance-bar)), the draft commit
   message and PR body for the privacy scan, and the exact report file path
   with the required `FACTORY-REPORT` block and short final message. The
   review is read-only except its report file.
5. Dispatch the critic (`purpose: review`; `dispatch --phase review` right
   after the create) with its exact report file path, wait, collect the
   short final message, and record its run from the report file
   (`run --from-report <path> --import-checks`, which takes the verdict and
   imports the report's checks) before acting on the verdict. Record any
   check not imported from a report with `check --session <critic
   conversation id>`. Check the run record against the roster; report any
   mismatch first.
6. Act on the report's verdict (read the full report file only for
   `REQUEST_CHANGES` or `BLOCKED`, or when a finding's details are needed):
   - `APPROVE`: go to step 6 (validation). Carry non-blocking notes into
     the PR body or final report. This snapshot is the **approved
     snapshot**: validation and publication use its tree.
   - `BLOCKED`: a packet mistake is fixed on the same critic per `delegate`
     step 6; missing access or an unresolved choice: ask the user.
   - `REQUEST_CHANGES`: any blocking finding starts a fix cycle (step 5).
     Read the report file for the blocking findings and their evidence. The
     next review cycle is a delta review per
     [review](references/review.md#verdict-and-fix-cycles).

## 5. Fix cycles and escalation

Start on `builder`. Escalate the implementer to `builder-strong`, in a
**new** session, and record the escalation with its trigger
(`task_state escalation --from builder --to builder-strong --trigger …`),
on the first of:

- the manifest check still failing after the builder's own fix attempt in
  its implement turn (`check-failing`);
- a blocking critic finding (`blocking-finding`);
- a second fix cycle is needed on the worker's own output
  (`second-fix-cycle`);
- the user marked the task `hard` at intake (`hard-at-intake`) — this
  starts on `builder-strong`.

If already on `builder-strong`, stay on it: there is no further escalation
target, so make no new escalation record; the earlier escalation and its
trigger stay recorded.

For each fix turn (check failure or blocking findings):

1. Write a packet with the same task worktree, base SHA, frozen criteria,
   acceptance bar and the procedure-worktree paths of `AGENTS.md` and the
   implement procedure, plus the exact failing
   check command/output or the critic's blocking findings with their
   `path:line` evidence. Do not ask the implementer to satisfy
   non-blocking notes. It leaves edits uncommitted.
2. Send it to the same implementer session when the worker is unchanged,
   or dispatch `builder-strong` in a new session on escalation; wait and
   collect per `delegate`
   ([Wait for the turn](../delegate/SKILL.md#wait-for-the-turn),
   [step 6](../delegate/SKILL.md#6-collect-the-report)). Record the
   escalation before the new session's create, `dispatch` the new session,
   and after the turn record each check and the session's run record from
   its report file (updated when the session is the same).
3. Re-snapshot, rerun the manifest check in the worker, then review again
   in a new review worktree at the new snapshot (delta review from cycle
   2). Record checks before relying on them.

At most **two** fix cycles per task. After the second fix turn and review,
if a check is still failing or a blocking finding remains, stop and ask
the user (report the findings and checks); do not propose or start a third
cycle unless the user asks. Never loop on a failing check or a blocking
finding.

## 6. Validate

There is no validator role. Dispatch the repo's `validate` phase to the
`builder` worker row in a new session (`purpose: validate`): it has a shell
and its prompt has a validate mode for this purpose, while the critic and
scout are read-only report-only. The worker follows the repo `validate`
procedure, edits nothing in the repo, activates only what the packet
grants, and reports with `role: validate` and `DONE` or `BLOCKED`.

1. Resolve `phases.validate` and `validation_host` from the manifest, and
   read the repo's `grants` pointer, in the procedure worktree. No
   `phases.validate`: ask the user. A v2 manifest without
   `validation_host` means the repo has no dev validation host (see the
   [schema](../delegate/references/manifest.md)): run only validation that
   needs no live host, and ask only if the validate procedure calls for a
   host. A v1 manifest has no `validation_host`: ask if the procedure calls
   for a host. If the change needs no live host (the validate procedure
   says so), local validation may run without host authority; if it
   activates or deploys to `validation_host`, the user's
   request must cover that deployment and non-destructive validation under
   the repo's grants (for example, an `AGENTS.md` grant that asking to
   resolve an issue authorizes deploying to the dev host with no per-switch
   confirmation). If the grant covers the request, dispatch automatically
   with no per-switch confirmation. Anything it does not cover — another
   host, a destructive step, a request only to take a look — stops and
   asks the user before dispatch. Never infer a grant; read the pointer.
2. Validate exactly the approved tree: a throwaway detached worktree at
   the approved snapshot, so the worker's HEAD check passes and what it
   deploys is what the critic approved:

   ```sh
   git -C <checkout> worktree add --detach .worktrees/<task>-validate-<n> <approved-snapshot>
   ```

   Warm it up per step 2.5 before the packet. Remove it after the report is
   collected and the session is no longer running, per `delegate`
   [step 8](../delegate/SKILL.md#8-report-and-clean-up); a refusal means
   the run left files there: keep it and report its `git status --short`.
3. Packet: a first line saying its purpose is `validate` (the builder's
   prompt switches to its validate mode on it), the validate worktree
   (relative and absolute) and its head (the approved snapshot SHA) and
   tree, base SHA, frozen criteria (worker copy path + sha256), `AGENTS.md`
   and the `validate` procedure by their procedure-worktree paths (step
   2.3; the change may have edited the copies under validation),
   `validation_host` (or "none"), the scope of the user's grant read
   through `AGENTS.md`: which host and which actions it may activate, and
   that it makes no repo edits, commits, pushes or PRs. Give the exact
   report file path and require the short final message. Dispatch
   (`dispatch --phase validate` right after the create), wait, collect,
   and record the run from the report file (`run --from-report <path>
   --import-checks`) and its checks/evidence.
4. Act on `verdict: BLOCKED` by its cause, as for any worker:
   - **A mistake in the packet** (wrong worktree, SHA or path, a missing
     input, or a grant the user's request covers that the packet left
     out): correct it on the **same** child per `delegate`
     [step 6](../delegate/SKILL.md#6-collect-the-report), at most two
     corrections, each recorded in the session's `corrections` (update
     its run record).
   - **A denied or refused action** (for example a guardrail such as
     `blast_radius` DENY refusing a deploy), **missing access**, or a step
     the grant does not cover: record the run and checks, stop, and ask
     the user with the exact command and what they need to run or grant.
     Never work around it: do not reword the command, retry with another
     worker, harness, key or transport, or run the denied action yourself.
     If the user runs it and reports the result, record it with
     `task_state.py operator-validation`
     ([state](references/state.md#operator-validation)) and continue only if
     it passed.
   - **Validation ran and failed**: step 5.
5. Any failed or degraded validation, host error and activation error stops
   the pipeline: report it and ask; do not retry, roll back or publish. A
   missing access preflight is reported with the operator action; ask.

## 7. Publish

Follow [publish](references/publishing.md). In short:

- Preconditions: critic approved the reviewed tree, checks pass at that
  tree, required validation passed, the user's request covers publication
  under the target repo's rules (its `AGENTS.md`, reached through the
  manifest's `grants` pointer, and the procedures it delegates that
  authority to), and the manifest resolves `phases.publish` (ask if it is
  missing). Publication unclear: ask.
- Commit inside the repo's dev environment using
  `dev_environment.command_prefix` from the manifest, never a hardcoded
  command; a v2 manifest without `dev_environment` means plain
  `git commit`, and a v1 manifest leaves it unknown, so ask. The message
  goes on stdin:
  `<command_prefix> git commit -F - <<'EOF'` from the worktree. Stage only
  reviewed paths; no stash, amend, rebase or force-push. The prefix can
  rewrite the shared hooks directory (an accepted side effect): hash it
  before and after the commit with the recipe in
  [publishing](references/publishing.md#dev-environment-hook-rewrites),
  record the outcome with `task_state hooks --step commit`, report any
  change as `changed (<paths>)` in the final report and PR body alongside
  the warm-ups' records (step 2.5), and never revert it. Build that hooks
  field from `task_state show`'s `hooks` list. Record
  `head --sha <sha> --tree <tree>`; the committed tree must equal the
  reviewed tree.
- Before any push, run `ssh -o BatchMode=yes -O check git@github.com`. If
  it fails (no operator-opened master), stop and ask the operator to open
  one; never fall back to another key or transport. Then push the
  non-default branch and create the PR with
  `gh pr create ... --body-file -` (body on stdin) only when the request
  covers it and the push succeeded. The body carries the run records and
  escalations.
- Verify publication by comparing the published head's commit tree from
  GitHub (`gh api --hostname github.com repos/<owner>/<repo>/commits/<sha>
  --jq .commit.tree.sha`) with the reviewed tree, not by comparing SHAs.
  Record it with `task_state publish ...`; a tree mismatch is an unverified
  publication — report it and ask, do not claim done.
- Record the conductor's own session usage at publish: call
  `sys_session_get_info(session_id=<your conversation_id>,
  include_usage=true)` and pass its JSON (or its `usage` object) on stdin to
  `task_state.py usage --input -` per [state](references/state.md#usage).
  The script stores the session snapshot and the task's own share of it (the
  snapshot minus the latest earlier snapshot of the same session, so tasks
  driven in turn by one session do not include each other) in per-model
  tokens and cost, and splits the conductor's share from the task's worker
  run records where possible, naming any field it cannot split. `missing` requires a usage
  event for a published task.
- Only the conductor publishes; workers never push or open PRs. Comment on
  the task's issue only as the repo's rules allow. Merge the PR only when
  the user asks or the factory ready-to-merge gate has passed for it, as
  [publishing](references/publishing.md#merging) describes; the
  `outward_gate` guardrail asks the user before the merge runs. Close
  nothing unasked. Leave the task worktree in place.

## 8. Report

Report each worker turn as `delegate`
[step 8](../delegate/SKILL.md#8-report-and-clean-up) requires (its short
final message and report path; the report body when the verdict is not
`DONE`/`APPROVE` or the user asks; its `FACTORY-REPORT` block verbatim; and
the session's `AGENT-KIT-RUN` block). At the
end give the user: the task and PR URL (or where it stopped), reviewed
head/tree and published head/tree with the match result, shared-hook
changes from the warm-ups and the commit (the hooks field built from task
state's `hooks` records, per
[publishing](references/publishing.md#open-the-pr)), checks with exit
statuses, review verdicts and models, validation outcome and limits, every
escalation with its trigger, remaining conditions (CI, generated files,
affected checks, deferred validation), the conductor usage recorded at publish
(from `task_state show`'s `usage`, with any notes on fields that could not be
split), the task worktree path, and the task state path. Run `task_state
missing --repo <owner>/<repo> --task <task>`
for a task that reached a PR and report any missing Evaluability fields.

When the task is finished (published, or stopped and the user does not
want it resumed), remove the procedure worktree once no worker session is
running: `git -C <checkout> worktree remove .worktrees/<task>-base`. A
refusal means something wrote to it: keep it and report its
`git status --short`. Leave the task worktree in place.

## Where this stops and asks

- The request is inspection only; or the issue is stale / already satisfied.
- Earlier task state exists and it is unclear whether to resume or start
  over.
- The manifest lacks a field this skill needs that has no v2 default (or
  is v1 and the field is needed); a phase procedure is missing; the issue
  leaves a material choice open.
- A fetch, check, report or worker fails after its allowed continuation;
  a worker reports `BLOCKED` from missing access or a denied command.
- No critic row has a vendor differing from every implementer vendor, or a
  run record's `mismatch` leaves its vendor unknown.
- A check still fails or a blocking finding remains after the fix-cycle
  limit.
- The repo's rules (its `grants` pointer and the procedures it delegates
  to) do not clearly cover the validation host/action or publication; a
  guardrail denies a deploy or publish command.
- Validation fails or is degraded; host access or operator action is
  missing.
- The SSH master check before an SSH fetch or a push fails; fetch, push or
  PR creation is refused; publication tree verification mismatches.
- Any auth/budget/gateway failure or a missing report after the one
  continuation: report the error and ask; never treat it as no findings.

Never work around a denial, missing grant, missing master or missing field
by guessing, switching keys/transports/harnesses, or widening scope.
