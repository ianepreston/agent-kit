# Review a change

Read `AGENTS.md` first. This is the repo-specific checklist; snapshot,
review worktree, packet, delta review and fix-cycle rules are in
`skills/issue-pipeline/references/review.md`. The review is read-only.

## Snapshot

The conductor, not the critic, turns uncommitted edits into a reviewable
revision with
[Snapshot the uncommitted work](../../skills/issue-pipeline/references/review.md#snapshot-the-uncommitted-work)
(this repo has no recipe of its own) and gives the critic a detached review
worktree at that snapshot. The critic reviews the snapshot it is given and
never runs the recipe: `git commit-tree` writes objects into the shared
`.git`. Name the snapshot head SHA and tree from the packet in the report.

## Checklist

Work through each item and record findings or "clear":

1. **Acceptance and scope** — the change meets the frozen criteria without
   unrelated churn or loosened behaviour.
2. **Consistency across the kit** — changes to `delegate`, `issue-pipeline`
   or `scope` agree across their `SKILL.md`, `references/*.md`, the conductor prompt and
   the worker prompts they describe; links and anchors resolve; no rule is
   restated in a conflicting way. Skill frontmatter stays strict YAML with
   `name` matching the directory, and `agents/conductor/skills/<name>`
   symlinks still point at the shipped skills.
3. **Model independence** — no model id outside `tiers.env`; role files use
   `${AK_*}` placeholders only.
4. **Guardrails and authorization** — the conductor still writes no code and
   workers still never publish or delegate; `read_only_os`, `worktree_guard`,
   `blast_radius` and `spawn_bounds` and `AGENTS.md` Authorization are not
   loosened unless the issue asks for it.
5. **Tests** — every `scripts/` change has `unittest` coverage under
   `scripts/*_test.py`; `scripts/check` discovers and passes it. Where
   useful, run the check command the packet gives (from
   `.agents/factory.yaml` `check`) and report its exit status.
6. **Docs and prose** — `README.md` Layout lists new or moved files; prose is
   current-state with no history narration.
7. **CI and manifest** — `.github/workflows/check.yml` runs the manifest's
   `nix develop -c scripts/check` on `pull_request` and push to `main`, pins
   every third-party action to a full commit SHA with the tag in a comment,
   checks out with `persist-credentials: false`, sets
   `permissions: contents: read`, cancels superseded runs and adds no
   secrets or self-hosted runners. `.agents/factory.yaml` is valid v2 and
   names existing procedures.
8. **Privacy** — scan the diff, commit message, PR body, quoted logs and run
   records for PII or secrets against `AGENTS.md`'s **Public repository: no
   PII** section; check commit trailers too.

## Report

Give each finding `path:line` evidence at the snapshot head, what goes wrong
and for which input or state, and one label:

- `reachable-in-normal-use`: the defect occurs on a path the kit takes in
  ordinary use (a normal install, a conductor or worker following the
  shipped skills and procedures, the check or CI on a normal change).
- `theoretical`: the defect needs an unusual input, state or misuse that
  normal use does not produce.

Mark each finding **blocking** or **non-blocking**. A finding is blocking
when it:

- fails a frozen acceptance criterion;
- is a correctness, security or data-loss defect labelled
  `reachable-in-normal-use`; or
- loosens a guardrail (checklist item 4), `AGENTS.md` **Authorization**, or
  the rule that model ids appear only in `tiers.env`, without the issue
  asking for it.

Everything else is non-blocking: `theoretical` findings, nits, style and
suggestions. In a delta review, a new finding outside the lines changed
since the last reviewed head blocks only when it is one of the blocking
cases above: it fails a frozen acceptance criterion, is a
`reachable-in-normal-use` correctness, security or data-loss defect, or
loosens a guardrail, `AGENTS.md` **Authorization** or the model-id rule.
Report any other finding there as a non-blocking note, and state for each
prior finding whether it is fixed or still open.

Return `verdict: REQUEST_CHANGES` when any blocking finding is open,
otherwise `verdict: APPROVE` (non-blocking notes go in the report body).
Use `BLOCKED` only when the review did not run or finish (a packet or
access problem, or a missing procedure). Put the verdict in the
`FACTORY-REPORT` block with `head:` the snapshot head SHA.
