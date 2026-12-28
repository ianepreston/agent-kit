---
name: issue-pipeline
description: >-
  Take one GitHub issue in the target repo from intake to an open PR: freeze the issue text and design-changing comments, make a worktree off origin/<default>, dispatch builder on the repo's implement phase, record the repo's check, review cross-vendor with a critic, handle fix cycles and escalation to builder-strong, run the validate phase under the repo's grant, publish and verify the published tree. Use when asked to implement or resolve one GitHub issue end to end; not for a single review, exploration or bounded change (delegate) or a batch (factory).
---

# issue-pipeline: one issue to an open PR

One issue, one PR. You (the conductor) intake the issue, prepare its
worktree, dispatch the repo's phases to workers, record state, and publish.
You write no code; workers never commit, push or open a PR. Reuse
[`delegate`](../delegate/SKILL.md) for workers, packets, dispatch, waiting,
report collection, run records and turn and session hygiene; this skill adds
the issue-to-PR flow and its checks, escalation, validation, publication and
task state.

## Where you run

Your workspace must be the target repo's base checkout (`<checkout>`). If
the task is about another repo, stop and ask the user to start you there.

Read the target repo's `.agents/factory.yaml` manifest
([schema](../delegate/references/manifest.md)) and `AGENTS.md`. `delegate`
reads `version`, `agents_md` and `phases`; this skill also reads `grants`,
`check`, `dev_environment`, `validation_host` and `phases.publish`. Apply the
v2 defaults (no `dev_environment`: plain `git commit`; no `validation_host`:
no dev validation host). Ask when a needed field has no default, or a v1
manifest lacks it; never guess.

Your prompt names the agent-kit checkout path (`Agent-kit checkout: ...`),
call it `<kit>`. Record task state only with
`python3 "<kit>/scripts/task_state.py"` and run prep helpers with
`python3 "<kit>/scripts/pipeline.py"` from your shell: your file-writing tools
are denied, and both write under `<kit>/state/tasks/` or create worktrees
without touching tracked files. The CLI and layout are in
[task state](references/state.md) and the prep helpers in
[task state](references/state.md#prep-helpers-scriptspipelinepy).

**You cannot write files.** Everything you hand to a command as text (the
frozen issue, a run record, a commit message, a PR body) goes in on stdin:
a pipe from `gh ... --jq`, or a quoted heredoc (`<<'EOF'`) whose delimiter
does not occur in the text. Quote the delimiter so the shell expands nothing
(`usage: <model>=$0.12` stays as written); never use `echo`, an unquoted
heredoc or a temporary file.

## Dispatch budget

The conductor's `spawn_bounds` guardrail allows at most three
`sys_session_send` calls per turn; `sys_session_create` is not counted. Any
inbound message, the user's or a sub-agent completion notice, starts a new
turn and resets the count. A worker turn (packet, correction or
continuation) is one send. Run one worker turn at a time by default: after a
send, wait for the turn per `delegate`'s
[Wait for the turn](../delegate/SKILL.md#wait-for-the-turn) before the next
dispatch, instead of launching another worker in the same turn. **Factory
paired parallel exception:** when `factory` has multiple user-paired issues
`running` within the child cap, the conductor may have one active worker turn
per `running` issue concurrently (never two turns sent to the same session
before its turn ends). It sends each issue's turn as its own send, still
within the three-sends-per-turn bound, waits on every in-flight turn
separately per `delegate`'s Wait for the turn (one fallback timer per active
turn, handling each completion notice or timer for its own session), and
attributes a base-checkout change as `delegate` and `factory` describe: to
the only in-flight turn when one was in flight, or to every in-flight turn
since the last check when several were in flight (treat all as failed and
stop dispatching). Standalone `issue-pipeline` keeps one turn at a time. If
the bound refuses a dispatch, report the error and wait for the next
completion notice or ask the user; never work around it by launching another
agent or doing the worker's job yourself.

## 1. Intake

1. Resolve the issue's repo `<owner>/<repo>`, number and URL. Read the issue
   body and all comments: `gh issue view <N> --repo <owner>/<repo> --json
   number,title,body,comments,url,labels`. Read the comments too: the design
   is often renegotiated there. Note what the issue asks for, what it rules
   out (binding), open choices, linked issues/PRs, and whether it is stale or
   already satisfied (then report and stop; do not manufacture a diff). A
   request only to inspect ("take a look at #N") authorizes reading and
   reporting only: stop with the report; no implementation, worktree,
   publish or PR.
2. Check earlier state for this issue (`task_state show`; see
   [Reruns](#reruns-resume-or-start-over)) before creating any.
3. Freeze the issue text. Select the comments that change the design, scope
   or acceptance criteria; exclude discussion that does not. Initialize the
   task, freeze the title, body and each included comment verbatim, and copy
   it where workers can read it, straight from GitHub with the recipe in
   [state](references/state.md#intake). Give `<task>` a short stable name (for
   example `issue-<N>`). Use the frozen text, not a fresh issue fetch, as the
   acceptance criteria for the rest of the task.
4. The worker copy is `<checkout>/.worktrees/<task>.inputs/issue.md`; that
   directory is also where every worker writes its report file,
   `.worktrees/<task>.inputs/<session>-report.md`
   ([report file](../delegate/references/report.md#report-file)). Every
   packet gives the copy's path relative and absolute with its sha256, and
   quotes the text when short.
5. If the issue leaves a material design choice open that `AGENTS.md` and
   the repo's guides do not settle, ask the user before dispatch. If the
   user marked the task or issue `hard` at intake, start implementation on
   `builder-strong` and record that escalation (step 3.3).

## Reruns: resume or start over

`init` and `intake` refuse a task name that already has state, and state is
never deleted. Before intake, run `task_state show` (exit 2 means no state).

- **Resume** the same task name when an earlier run of this task stopped to
  ask the user and the user's answer continues it, and its worktree
  `.worktrees/<task>` still exists on the recorded base. Do not re-run
  intake or `task-prep`; continue from the step that stopped. If the
  procedure worktree `.worktrees/<task>-base` is gone, recreate it detached
  at the recorded base SHA. `issue.md` and its worker copy may be re-frozen
  or re-copied only with identical content. Worker sessions from the earlier
  run are finished: dispatch new ones, each with its own run record. Before
  review, final checks and any validation, run the
  [base sync](#base-freshness) so a moved `origin/<default>` does not by
  itself force starting over.
- **Start over** under a new task name (`issue-<N>-2`, `issue-<N>-3`, …),
  with a new worktree, branch and freshly fetched base, when the user asks
  to start over, the frozen text or included comments must change, the
  earlier worktree is gone, or the base must move. Say which earlier task it
  replaces.
- Unsure which applies: ask the user.

## 2. Worktree and procedures

1. When `origin` is an SSH remote on `github.com`, run the
   [SSH channel check](references/publishing.md#check-the-ssh-channel)
   before the fetch, and stop as it says if no master is open. Refresh the
   base branch from the target checkout and check the fetch's exit status
   every time; on failure stop and report a blocker (do not build on stale
   refs or switch transport yourself):
   `git -C <checkout> fetch origin <default>`. Determine `<default>` from
   `origin/HEAD` or `gh repo view`; do not guess.
2. Create the task worktree and the read-only procedure worktree, record the
   base, and warm the task worktree in one call:

   ```sh
   python3 "<kit>/scripts/pipeline.py" task-prep --repo <owner>/<repo> \
     --task <task> --checkout <checkout> --branch <branch> \
     --base-branch <default> --base origin/<default> --base-sha <base-sha> \
     [--prefix "<command_prefix>"]
   ```

   `<branch>` follows the repo's naming; never the default or a protected
   branch. `task-prep` creates `.worktrees/<task>` on the branch and base,
   records the base (`<default>` and `<base-sha>`), creates detached
   `.worktrees/<task>-base` at the base SHA, and (when the manifest has
   `dev_environment.command_prefix`) warms the task worktree. It refuses an
   existing base or worktree path or a `<branch>` equal to `<default>`, and
   verifies both HEADs and the branch. Never use the base checkout as the
   task worktree.
3. The **procedure worktree** `.worktrees/<task>-base` holds `AGENTS.md` and
   the phase procedures as they were before the change. The change under
   review or validation may edit or delete them, so every packet names them
   by their procedure-worktree paths, relative
   (`.worktrees/<task>-base/<path>`) and absolute, and says to follow those
   and not the copies in the worktree under work. Nobody writes to it; it
   stays for the task, including a resumable stop, and is removed at the end
   (step 8).
4. Resolve each phase's procedure from the manifest in the procedure
   worktree (`implement`, `review`, `validate`, `publish`;
   `phases.<phase>`) and record all resolved phases in one call:

   ```sh
   python3 "<kit>/scripts/task_state.py" procedures --repo <owner>/<repo> \
     --task <task> --repo-commit <base-sha> \
     --procedure implement=<path> --procedure review=<path> ...
   ```

   Read the repo's `agents_md` and the `grants` pointer there too, and follow
   the base versions yourself. A missing phase or field: ask the user, do not
   guess.
5. **Warm up each fresh worktree.** When the manifest has
   `dev_environment.command_prefix`, enter it once in each worktree you
   create for a worker before that worker's packet, hashing the shared hooks
   immediately before and after per
   [publishing](references/publishing.md#dev-environment-hook-rewrites):
   `task-prep` warms the task worktree, `review-prep` each review worktree
   and `validate-prep` each validate worktree. `pipeline.py warm-up` does one
   existing worktree the same way. Each records its outcome in task state,
   unchanged too; a hooks change is the prefix's accepted side effect: report
   it as `changed (<paths>)`, never revert it. A non-zero exit is a broken
   dev environment: stop and report the exact command and output; do not
   dispatch there. Take `delegate`'s base-checkout snapshot only after the
   warm-up. The warm-ups and the commit (step 7) are the only places you run
   the prefix yourself.

### Base freshness

Before the final review, final checks and any live validation, the task
branch contains a freshly fetched `origin/<default>`. Run the base sync from
the task worktree:

```sh
python3 "<kit>/scripts/pipeline.py" base-sync --repo <owner>/<repo> \
  --task <task> --checkout <checkout> --worktree .worktrees/<task> \
  --base-branch <default>
```

When `origin` is an SSH remote on `github.com`, run the
[SSH channel check](references/publishing.md#check-the-ssh-channel) before
this fetch. `base-sync` fetches `origin/<default>` in the checkout and
records a `base-sync` event with the fetched `base`, the task branch's
`previous`/`head` commits and tree and whether it `updated` the branch. It
fails and records nothing on a failed fetch, a detached task worktree, a
task branch equal to the default branch, or a base-branch mismatch. It never
amends, rebases, resets or force-pushes a commit: when the task branch has
no commits beyond its old base it fast-forwards to the fetched base; when it
has commits the fetched base is merged into the task branch as a merge
commit. Uncommitted work is integrated by a three-way merge (`git
merge-tree`, no worktree change) so non-overlapping edits, including another
hunk of a file the fetched base also changed, are kept as uncommitted work
over the synced branch. The merged work appears unstaged/untracked relative
to the new branch head. On a true conflict, it exits non-zero with the
branch, index and worktree left as they were: stop, report the conflict and
ask rather than resolving it by rewriting commits. The previous task head
and the fetched base must both remain ancestors of the new head.

Run `base-sync` before `review-prep` (step 4.1) and again before
`validate-prep` (step 6.2); also before treating the implementer's manifest
check as the final check. It is fine to record an `updated: false` sync: a
no-op sync leaves the tree identical and does not stale evidence taken
before it. If it reports `updated: true`, evidence from before the sync is
stale for the new tree: do not reuse the earlier snapshots, checks, risk
route, review or validation. Rerun the manifest check on the synced task
worktree (a continuation or fix turn for the implementer if needed, per the
worker turn rules), take a new snapshot, route risk and review the new
snapshot, and validate only the new approved snapshot. A sync after a review
or check invalidates its evidence only when it updates the tree;
`task_state.py missing` requires a base sync before the final review, and
requires the last review, a passing check and any validation evidence to be
after the latest sync that updated the tree. After a sync, use the latest
`base_sync.base` from `task_state.py show` as the base SHA for the review
risk route and packet so the diff excludes upstream base commits; the
recorded task `base` stays the starting base.

## 3. Implement

1. Choose the implementer from the roster (`delegate`
   [step 1](../delegate/SKILL.md#1-choose-the-worker)): `builder`, or
   `builder-strong` when the task was marked `hard` at intake or after the
   `second-fix-cycle` escalation; `builder-fallback` when a Claude-tier
   implementer dispatch falls back because the usage window is exhausted
   (step 5). Use `purpose: implement` on every dispatch.
2. Write the implement packet per
   [`delegate` step 4](../delegate/SKILL.md#4-write-the-packet): worktree
   path relative and absolute, branch, base SHA, frozen acceptance criteria
   (the worker copy path + sha256, and text when short), permitted files or
   scope boundaries, `AGENTS.md` and the `implement` procedure by their
   procedure-worktree paths, and the git policy: edits stay uncommitted; no
   commit, push, PR or issue comment (workers never publish). Add the exact
   check command `timeout <timeout> <command>` from the manifest's `check`,
   prefixed by `dev_environment.command_prefix` when
   `dev_environment.apply_to_check` is true; it runs in the worktree in the
   foreground and is reported in `checks:` with its real exit status. Give
   the exact report file path
   `<checkout>/.worktrees/<task>.inputs/<session>-report.md` (relative
   `.worktrees/<task>.inputs/<session>-report.md`) once the conversation id
   is returned, and require the report body and `FACTORY-REPORT` block there
   and the short final message
   ([report contract](../delegate/references/report.md#report-file)).
3. Dispatch, wait and collect per `delegate`:
   [step 5](../delegate/SKILL.md#5-dispatch),
   [Wait for the turn](../delegate/SKILL.md#wait-for-the-turn),
   [step 6](../delegate/SKILL.md#6-collect-the-report) and
   [step 7](../delegate/SKILL.md#7-record-what-it-ran-on). Do not restate or
   bypass `delegate`'s wait rule (including its factory paired parallel
   exception). **Record every session** right after
   `sys_session_create` returns, before the first `sys_session_send`, for
   every worker this skill dispatches (implement, review and validate
   alike):

   ```sh
   python3 "<kit>/scripts/task_state.py" dispatch --repo <owner>/<repo> \
     --task <task> --session <conversation_id> --agent <roster agent name> \
     --phase implement|review|validate --title <title> \
     [--escalate-from <agent> --escalate-to <agent> --trigger <trigger>]
   ```

   It is idempotent per conversation id, so after a create that errored and
   was found again with `sys_session_list`, running it again is safe. When
   the session starts an escalation (`builder -> builder-strong`, or
   `<quota-failed agent> -> builder-fallback` per step 5), give the
   escalation flags to record it
   immediately before its dispatch in one call (repeating the same call is a
   no-op); otherwise record `task_state escalation` before the dispatch it
   causes.
4. For an implement turn, snapshot the task worktree as soon as its report
   is collected, whatever its verdict or checks:

   ```sh
   python3 "<kit>/scripts/pipeline.py" snapshot --worktree .worktrees/<task>
   ```

   It prints JSON with the `snapshot` SHA and `tree`, built like
   `review-prep`'s, and creates no worktree and runs no warm-up. That SHA is
   the turn's snapshot: the `repo:` head of its run block, `record-turn
   --head`, and the `--snapshot` step 4.1 reviews. Build the session's
   `AGENT-KIT-RUN` block per `delegate` step 7 (its `resolved` line comes
   from `sys_session_get_info`, not the tier file) and record it with the
   report's checks in one call:

   ```sh
   python3 "<kit>/scripts/task_state.py" record-turn --repo <owner>/<repo> \
     --task <task> --report <report-path> [--head <snapshot>] --input - <<'EOF'
   AGENT-KIT-RUN
   ...
   END-AGENT-KIT-RUN
   EOF
   ```

   `record-turn` validates the report's `FACTORY-REPORT` (all fields, END
   line, role matching the session's phase, valid verdict), takes its verdict
   without retyping, cross-checks a named `head` against the run block's
   `repo:` head (`head: none` is not compared), records any missing dispatch
   when given `--session --agent --phase --title`, appends the session's run
   record and imports the report's `checks:` lines as check records for that
   session. An implement turn's imported checks take `--head <snapshot>`.
   Pass `--session`, `--agent`, `--phase` and `--title` when the dispatch is
   not yet recorded; otherwise the run block's session finds it. A malformed
   or inconsistent report is refused with exit 2 and appends nothing. The
   latest run record for a session replaces the earlier one. The block's
   `closed` field notes the session's cleanup per `delegate`
   [step 8](../delegate/SKILL.md#8-report-and-clean-up): `no (<reason>)`
   while a fix cycle, correction or continuation may still go to that
   session or closing is pending, or `yes (<reason>)` after
   `sys_session_close` closes it when no further turn is expected. Record
   that outcome with `task_state.py close --session <conversation_id>
   --closed "yes (<reason>)"` (or `no (<reason>)`) per
   [state](references/state.md#close); it updates the latest run record's
   `closed` field without re-recording the run, preserving its turn order,
   verdict and `cause`. For a session that ends with no report file, record
   the conductor-built block with `run --verdict BLOCKED` per
   [state](references/state.md#run). Rules the scripts enforce and their
   flags are in [state](references/state.md#record-turn).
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
`git diff --check`) as it is collected: `record-turn` imports the report's
`checks:` lines with their exit status, `(expected <m>)` suffix and
`deferred: <reason>` lines; record a check not in a report with
`check --session <conversation_id>` (or `check --phase publish` for a
conductor-run check) per [state](references/state.md#check). A check whose
exit status differs from its expected status, or a timeout (124), is a
failed check; a deferred check is not a pass. Give each implement turn's
checks that turn's snapshot (`--head <snapshot>`, from step 3.4); without `--head` old
checks count as one turn for the second-fix-cycle evidence. A failed check
blocks review: go to step 5. A deferred manifest check also blocks review
unless the user accepts the deferral. If the manifest check is missing from
the implementer's report, ask the same child once for it per `delegate`; if
still missing, stop and ask.

## 4. Review

1. Run the [base sync](#base-freshness) first and discard evidence from
   before any sync that updated the tree (step 2). Then prepare the review
   worktree at the latest implement turn's snapshot (step 3.4) in one call:

   ```sh
   python3 "<kit>/scripts/pipeline.py" review-prep --repo <owner>/<repo> \
     --task <task> --checkout <checkout> --worktree .worktrees/<task> \
     --snapshot <snapshot> --cycle <n> [--prefix "<command_prefix>"]
   ```

   `review-prep` creates detached `.worktrees/<task>-review-<n>` at the
   snapshot, warms it and records the hooks outcome, and prints JSON with
   the snapshot SHA and tree; without `--snapshot` it takes a new snapshot
   the same way `snapshot` does. When the repo review procedure has its own
   snapshot recipe, use that recipe's SHA as the turn's snapshot in step 3.4
   and here. A later edit is a new snapshot and a new review. The review
   worktree's HEAD is the snapshot; never send a critic to the task
   worktree, whose HEAD is the base. Remove the review worktree after the
   report is collected and the session is no longer running, per `delegate`
   [step 8](../delegate/SKILL.md#8-report-and-clean-up). Keep snapshot SHAs
   in task state and the report: a later delta review diffs them.
2. Route the review risk deterministically from the base and snapshot
   before choosing the critic. `risk_route.py` reads the optional `risk:`
   section from the manifest at the base commit, compares it with the diff
   and prints JSON (`level`, `backup`, `rules`, `matched`); with no `risk`
   section every change is `standard`. Pipe its JSON into `task_state.py
   risk`, which records it and prints the recorded result:

   ```sh
   python3 "<kit>/scripts/risk_route.py" --checkout <checkout> \
     --base <base-sha> --snapshot <snapshot> |
     python3 "<kit>/scripts/task_state.py" risk --repo <owner>/<repo> \
       --task <task> --base <base-sha> --snapshot <snapshot> --input -
   ```

   Run this for every review cycle's snapshot; `task_state show` exposes the
   latest result as `risk`. `high` requests the review on `critic-strong`
   (Opus); `standard` uses `critic` (Sonnet). When `backup` is true,
   publication adds the `backup-verification` label and verification note,
   and the factory ready-to-merge gate surfaces it
   ([publishing](references/publishing.md#open-the-pr),
   [ready-to-merge](../factory/references/ready-to-merge.md)).
3. Choose the critic whose vendor differs from **every** vendor that has
   implemented the change so far. Track the vendor set from the roster row
   of every implementer session that made a change (`builder`,
   `builder-strong`, and `builder-fallback` when the Claude-quota fallback
   ran). A session whose only turns are recorded `BLOCKED` with cause
   `quota-exhausted` made no change, so its vendor does not join the set
   (step 5). A Kimi-built change (`builder-fallback`, Moonshot) excludes
   `critic-alt` (also Moonshot); a change that both a Claude session
   (`builder-strong`, Anthropic) and `builder-fallback` (Kimi) changed has no
   differing-vendor critic row, so stop and ask. Start from the
   roster rows preferred by the route: `critic-strong` for `high`, `critic`
   for `standard`. If the preferred row's vendor is in the implementer vendor
   set, choose another row whose vendor differs (for example `critic-alt` for
   a Claude-implemented change) and report that the preferred tier could not
   be used. If a run record reports a model/harness `mismatch`, its vendor is
   not established, so stop and ask instead of risking same-vendor review. No
   differing row: stop and ask. Never review same-vendor, and risk routing
   never overrides the cross-vendor rule.
4. Write the review packet per
   [`delegate` step 4](../delegate/SKILL.md#4-write-the-packet) and
   [review](references/review.md#packet): the review worktree (relative and
   absolute), base SHA, snapshot head SHA and tree, `AGENTS.md` and the
   `review` procedure by their procedure-worktree paths (step 2.3), frozen
   acceptance criteria (worker copy path + sha256), the acceptance bar
   ([Acceptance bar](references/review.md#acceptance-bar)), the draft commit
   message and PR body for the privacy scan, and the exact report file path
   with the required `FACTORY-REPORT` block and short final message. The
   review is read-only except its report file.
5. Dispatch the critic (`purpose: review`; `dispatch --phase review` right
   after the create) with its exact report file path, wait, collect the
   short final message, and record its run and imported checks with
   `record-turn` before acting on the verdict. Record any check not imported
   from the report with `check --session <critic conversation id>`. Check the
   run record against the roster; report any mismatch first.
6. Act on the report's verdict (read the full report file only for
   `REQUEST_CHANGES` or `BLOCKED`, or when a finding's details are needed):
   - `APPROVE`: go to step 6 (validation). Carry non-blocking notes into the
     PR body or final report. This snapshot is the **approved snapshot**:
     validation and publication use its tree.
   - `BLOCKED`: a packet mistake is fixed on the same critic per `delegate`
     step 6; missing access or an unresolved choice: ask the user.
   - `REQUEST_CHANGES`: any blocking finding starts a fix cycle (step 5).
     Read the report file for the blocking findings and their evidence. The
     next review cycle is a delta review per
     [review](references/review.md#verdict-and-fix-cycles).

## 5. Fix cycles and escalation

Start on `builder`. A first manifest check still failing after the builder's
own fix attempt in its implement turn, or a first blocking critic finding,
gets one fix cycle on the **same** `builder` session; record no escalation
for it. Escalate the implementer to `builder-strong`, in a **new** session,
and record the escalation with trigger `second-fix-cycle`, only when a
**second** fix cycle is needed on the worker's own output. The total cap
stays at **two** fix cycles, so a task that escalates uses its last cycle on
`builder-strong`. `hard-at-intake` is unchanged: a task the user marked
`hard` at intake starts on `builder-strong` and records that escalation
(step 3.3).

If already on `builder-strong`, stay on it: there is no further escalation
target, so make no new escalation record; the earlier escalation and its
trigger stay recorded.

**Claude-quota fallback.** When a turn of a Claude-tier implementer session
(`builder-strong`, or `builder` installed on a Claude tier) fails because the
Claude usage window is exhausted, fall back to `builder-fallback` (Kimi on
OpenCode Go) instead of retrying or waiting. The failed session was already
dispatched, and an escalation that started it (`second-fix-cycle` or
`hard-at-intake`) is already recorded; both stay. Record, in order:

1. The failed session's run: `run --verdict BLOCKED --cause quota-exhausted`
   with its run block, whose `escalations` lists the escalation that started
   it (`none` for a `builder` session that started the task). The failed
   turn made no change.
2. The fallback: `dispatch --escalate-from <failed agent> --escalate-to
   builder-fallback --trigger quota-fallback` for a new `builder-fallback`
   session before its first send, where `<failed agent>` is the roster agent
   of the quota-failed session (`builder-strong`, or `builder`). The
   fallback's run block lists `<failed agent> -> builder-fallback:
   quota-fallback`.

`missing` requires that failed run record and its `escalations` entry, and a
`quota-fallback` escalation needs an implement session of its `--from` agent
dispatched before it with a `BLOCKED` run of cause `quota-exhausted`. Send
`builder-fallback` the packet the failed turn was given; its turn takes the
failed turn's place, so it does not add a fix cycle. Do not dispatch to the
quota-failed Claude-tier implementer again in this task. For the critic
choice (step 4.3), a session that failed on quota before making any change
adds no vendor to the implementer vendor set; a `builder-strong` session
that made a change and later failed on quota still counts. Report the quota
error and the fallback with the escalation in the final report and PR body.
Other budget, auth and gateway errors are failures of that agent, not this
fallback: report them per `delegate` step 6.

For each fix turn (check failure or blocking findings):

1. Write a packet with the same task worktree, base SHA, frozen criteria,
   acceptance bar and the procedure-worktree paths of `AGENTS.md` and the
   implement procedure, plus the exact failing check command/output or the
   critic's blocking findings with their `path:line` evidence. Do not ask
   the implementer to satisfy non-blocking notes. It leaves edits
   uncommitted.
2. Send it to the same implementer session when the worker is unchanged
   (the first fix cycle stays on `builder`), or dispatch the escalated
   implementer (`builder-strong`, or `builder-fallback` after `quota-fallback`)
   in a new session; wait and collect per `delegate`. Record the escalation
   and dispatch together in one `dispatch --escalate-from builder
   --escalate-to builder-strong --trigger second-fix-cycle` call before the
   new session's first send (for `quota-fallback`, follow the Claude-quota
   fallback order above), and record each turn's run and checks with
   `record-turn`.
3. The worker reruns the manifest check; snapshot and record the fix turn
   per step 3.4, then review again in a new review worktree at that
   snapshot with `review-prep --snapshot <snapshot> --cycle <n>` (delta
   review from cycle 2). Record checks before relying on them.

At most **two** fix cycles per task. A task that escalates has its second and
last cycle on `builder-strong` (or `builder-fallback` after `quota-fallback`).
After the second fix turn and review, if a check is still failing or a
blocking finding remains, stop and ask the user (report the findings and
checks); do not propose or start a third cycle unless the user asks. Never
loop on a failing check or a blocking finding.

## 6. Validate

There is no validator role. Dispatch the repo's `validate` phase to the
`builder` worker row in a new session (`purpose: validate`): it has a shell
and a validate mode, while the critic and scout are read-only report-only.
The worker follows the repo `validate` procedure, edits nothing in the repo,
activates only what the packet grants, and reports with `role: validate` and
`DONE` or `BLOCKED`.

1. Resolve `phases.validate` and `validation_host` from the manifest, and
   read the repo's `grants` pointer, in the procedure worktree. No
   `phases.validate`: ask the user. A v2 manifest without
   `validation_host` means no dev validation host
   ([schema](../delegate/references/manifest.md)): run only validation that
   needs no live host, and ask only if the validate procedure calls for one.
   A v1 manifest has no `validation_host`: ask if the procedure calls for a
   host. Local validation that needs no live host may run without host
   authority; if it activates or deploys to `validation_host`, the user's
   request must cover that deployment and non-destructive validation under
   the repo's grants (for example, an `AGENTS.md` grant that asking to
   resolve an issue authorizes deploying to the dev host with no per-switch
   confirmation). If the grant covers the request, dispatch automatically;
   anything it does not cover — another host, a destructive step, a request
   only to take a look — stops and asks the user before dispatch. Never
   infer a grant; read the pointer.
2. Run the [base sync](#base-freshness) again before validation; if it
   updates the tree, the approved snapshot is stale, so return to step 4 and
   review the synced tree before validating. Validate exactly the approved
   tree in a detached worktree at the approved snapshot, created and warmed
   in one call:

   ```sh
   python3 "<kit>/scripts/pipeline.py" validate-prep --repo <owner>/<repo> \
     --task <task> --checkout <checkout> --snapshot <approved-snapshot> \
     --cycle <n> [--prefix "<command_prefix>"]
   ```

   `validate-prep` creates `.worktrees/<task>-validate-<n>`, warms it,
   records hooks and prints its head/tree. Remove it after the report is
   collected and the session is no longer running, per `delegate`
   [step 8](../delegate/SKILL.md#8-report-and-clean-up); a refusal means the
   run left files there: keep it and report its `git status --short`.
3. Packet: a first line saying its purpose is `validate` (the builder's
   prompt switches to validate mode on it), the validate worktree (relative
   and absolute), head (the approved snapshot SHA) and tree, base SHA, frozen
   criteria (worker copy path + sha256), `AGENTS.md` and the `validate`
   procedure by their procedure-worktree paths (step 2.3), `validation_host`
   (or "none"), the scope of the user's grant read through `AGENTS.md`:
   which host and which actions it may activate, and that it makes no repo
   edits, commits, pushes or PRs. Give the exact report file path and require
   the short final message. Dispatch (`dispatch --phase validate` right
   after the create), wait, collect, and record the run and checks with
   `record-turn` (its evidence comes from the report and checks).
4. Act on `verdict: BLOCKED` by its cause, as for any worker:
   - **A mistake in the packet** (wrong worktree, SHA or path, a missing
     input, or a grant the user's request covers that the packet left
     out): correct it on the **same** child per `delegate`
     [step 6](../delegate/SKILL.md#6-collect-the-report), at most two
     corrections, each recorded in the session's `corrections` (update its
     run record).
   - **A denied or refused action** (for example a guardrail such as
     `blast_radius` DENY refusing a deploy), **missing access**, or a step
     the grant does not cover: record the run and checks, stop, and ask the
     user with the exact command and what they need to run or grant. Never
     work around it: do not reword the command, retry with another worker,
     harness, key or transport, or run the denied action yourself. If the
     user runs it and reports the result, record it with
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
  `git commit`, and a v1 manifest leaves it unknown, so ask. Stage only
  reviewed paths; no stash, amend, rebase or force-push; the message goes on
  stdin: `<command_prefix> git commit -F - <<'EOF'` from the worktree. Hash
  the shared hooks before and after the commit with the recipe in
  [publishing](references/publishing.md#around-the-commit), record the
  outcome with `task_state hooks --step commit`, report any change as
  `changed (<paths>)` in the final report and PR body alongside the
  warm-ups' records, and never revert it. Build that hooks field from
  `task_state show`'s `hooks` list. Record `head --sha <sha> --tree <tree>`;
  the committed tree must equal the reviewed tree.
- Before any push, run `ssh -o BatchMode=yes -O check git@github.com`. If it
  fails (no operator-opened master), stop and ask the operator to open one;
  never fall back to another key or transport. Then push the non-default
  branch and create the PR with `gh pr create ... --body-file -` (body on
  stdin) only when the request covers it and the push succeeded. The body
  carries the run records and escalations.
- Verify publication by comparing the published head's commit tree from
  GitHub (`gh api --hostname github.com repos/<owner>/<repo>/commits/<sha>
  --jq .commit.tree.sha`) with the reviewed tree, not by comparing SHAs.
  Record it with `task_state publish ...`; a tree mismatch is an unverified
  publication — report it and ask, do not claim done.
- Record the conductor's own session usage at publish: call
  `sys_session_get_info(session_id=<your conversation_id>,
  include_usage=true)` and pass its JSON (or its `usage` object) on stdin to
  `task_state.py usage --input -` per [state](references/state.md#usage).
  `missing` requires a usage event for a published task.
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
the session's `AGENT-KIT-RUN` block). At the end give the user: the task and
PR URL (or where it stopped), reviewed head/tree and published head/tree
with the match result, shared-hook changes from the warm-ups and the commit
(the hooks field built from task state's `hooks` records, per
[publishing](references/publishing.md#open-the-pr)), checks with exit
statuses, review verdicts and models, validation outcome and limits, every
escalation with its trigger, remaining conditions (CI, generated files,
affected checks, deferred validation), the conductor usage recorded at
publish (from `task_state show`'s `usage`, with any notes on fields that
could not be split), the task worktree path, and the task state path. Run
`task_state missing --repo <owner>/<repo> --task <task>` for a task that
reached a PR and report any missing Evaluability fields.

When the task is finished (published, or stopped and the user does not want
it resumed), close each finished worker session per `delegate`
[step 8](../delegate/SKILL.md#8-report-and-clean-up) when no further turn is
expected, and remove the procedure worktree once no worker session is
running or may continue: `git -C <checkout> worktree remove
.worktrees/<task>-base`. A refusal means something wrote to it: keep it and
report its `git status --short`. Leave the task worktree in place.

## Where this stops and asks

- The request is inspection only; or the issue is stale / already satisfied.
- A base sync fails or conflicts and cannot integrate the fetched base or
  uncommitted work without rewriting commits.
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
