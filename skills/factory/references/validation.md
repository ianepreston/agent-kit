# Serialized validation

The [factory hub](../SKILL.md#serialized-validation) points here for the
`validation` slot, the current preflight report before every live run, and
the validation release rule under parallel issue pairing.

## One validation slot

Live validation is serialized across the whole batch through one `validation`
slot, regardless of target host. Before dispatching a validate worker that
may activate or deploy to a host, the supervisor claims the slot for that
issue:

```sh
python3 "<kit>/scripts/batch_state.py" slot-claim --repo <owner>/<repo> \
  --batch <batch> --slot validation --issue <N> \
  --note "<approved snapshot, host and observation period>"
```

`slot-claim` refuses a second holder (even the same issue) and an issue that
was not claimed. A slot claim in the batch log is held across sessions and
supervisor restarts; it is never reentrant. Hold the `validation` slot through
the validate driver, its observation period and evidence capture. If the
validation command is also covered by `claims.build` (for example a driver
that builds a closure), hold `build` as well under
[build claim](build-claim.md#who-holds-build), and grant its exact run
command with `build-grant` before the worker runs it.

The slot does not replace the repo's own checks or grants: read the repo's
`AGENTS.md` through the manifest's `grants` pointer and dispatch only what
the user's request covers.

Before any live validation, the task branch contains a freshly fetched
`origin/<default>` per
[issue-pipeline base freshness](../../issue-pipeline/SKILL.md#base-freshness):
run `pipeline.py base-sync` before `validate-prep` and before claiming the
slot. If the sync updates the tree, the approved snapshot, its preflight and
all earlier evidence are stale; return to review on the new tree first. A
no-op sync (`updated: false`) leaves the approved tree unchanged. Never
amend, rebase or force-push a published commit during the sync.

## Current preflight report before each live run

Before each live validation run, not once per batch, the validate worker must
run the manifest's `preflight` command read-only and report it as its
required first step. Put the exact command in the validate packet as its
required first step, with the rule to record it as a `checks:` line with its
real exit status and stop with `verdict: BLOCKED` and no activation if it
exits non-zero or cannot run. Record the report in task state for that
validate session with its real exit status and the approved snapshot head:

```sh
python3 "<kit>/scripts/task_state.py" check --repo <owner>/<repo> \
  --task <task> --session <validate conversation_id> \
  --head <approved snapshot> --command "<exact preflight command>" \
  --exit <n>
```

An earlier preflight from another snapshot or live run is stale. If the
preflight line is missing from the validate report, ask the same child once
for it per `delegate`; a report still missing it, or with a non-zero or
timeout preflight exit, is not passing validation. Do not publish; stop the
issue as `awaiting_manual` when the operator must fix host access or state,
or `blocked` otherwise, naming the preflight command and its exit in the
decision packet. Validation that needs no live host, or a manifest without
`preflight`, skips this gate.

## Release rule

`validation` is released in one of two ways, and never by age:

1. **Same supervisor ran it and evidence passed.**
   ```sh
   python3 "<kit>/scripts/batch_state.py" slot-release --repo <owner>/<repo> \
     --batch <batch> --slot validation --issue <N> --evidence-passed \
     --evidence "<evidence record showing required checks and observation passed>"
   ```
   The current supervisor must be the one that claimed the slot. Its
   evidence record must show the required checks and observation completed and
   passed. Continuing the same supervisor's run after a user answer counts;
   a supervisor that took over does not inherit that evidence.
2. **User or operator confirms the host is safe to reuse.**
   ```sh
   python3 "<kit>/scripts/batch_state.py" slot-release --repo <owner>/<repo> \
     --batch <batch> --slot validation --issue <N> --operator-confirmed \
     --evidence "<what the user or operator confirmed>"
   ```
   This is required for a leftover claim found at intake or after a takeover,
   one from a vanished session, one whose checks are unknown or failed, and an
   interrupted or failed activation, even when the issue's PR has merged.
   Keep the claim and ask when that confirmation is absent.

A failed or degraded live validation, host error or activation error keeps
the claim: stop the issue with its status and resume condition, report the
error, and do not retry, roll back or publish. If the runner denies the
activation command, keep the claim, stop as `awaiting_manual` with the exact
command and operator action, and record the operator's result when it
arrives; release only under this rule. On takeover, inspect the old session
and recorded evidence before releasing anything; never clear a claim because
time passed.
