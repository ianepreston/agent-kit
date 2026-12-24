# Publish a change

Read `AGENTS.md` **Authorization** first. Only the conductor publishes;
workers never commit, push or open a PR. Follow
`skills/issue-pipeline/references/publishing.md` for preconditions, commit
transport, push-channel checks, PR creation and tree verification; its rules
win over this procedure. Publishing merges nothing; a merge follows
`AGENTS.md` **Authorization** and that reference's Merging section. Never
push to `main`, and never amend or force-push.

## Commit

Commit from the worktree in the repo's dev environment, using the manifest's
prefix (`dev_environment.command_prefix`: `nix develop -c`) and the message on
stdin:

```sh
nix develop -c git commit -F - <<'EOF'
<area>: <imperative summary>

<body>
EOF
```

Match the existing history on `main`: a lowercase `<area>:` prefix naming the
part of the kit (`delegate:`, `issue-pipeline:`, `task_state:`, `scripts:`,
`skills:`, `conductor:` …), then a concise imperative summary, then a body
saying what changed and why. Keep the message current-state prose, reference
the issue where useful, and do not add a personal email address or other PII
to the message or trailers. Stage only reviewed paths; the committed tree
must equal the reviewed tree. Hash the shared hooks directory before and
after the commit per `publishing.md`; report any change as
`changed (<paths>)` and do not revert it.

## PR body

Use the `Closes #<N>.` line first, then include:

- **Summary** — what changed and why, with concrete behaviour.
- **Design calls and out of scope** — choices the issue left open, and what
  the change explicitly does not do.
- **Checks** — the commands and real outcomes, including failed, skipped and
  deferred checks, from the manifest check (`.agents/factory.yaml` `check`
  with its `dev_environment` prefix), `nix flake check` when relevant, and
  CI status.
- **Run evidence** — every worker session's `AGENT-KIT-RUN` block verbatim
  and each escalation with its trigger, per the publication rules, plus the
  task state path.
- **Dev-environment hooks** — `none`, or `changed (<paths>)` for the shared
  hooks changed by each dev-environment warm-up and by the commit, naming
  the step, per `publishing.md`; reported, not reverted.

Run the privacy scan over the diff, commit message, PR body, run records and
quoted logs against `AGENTS.md`'s **Public repository: no PII** section
before writing; redact at the point of writing and say which field was
neutralized, never drop resolved models, mismatches, corrections or
escalations.

## Finish

Verify the published head's tree from GitHub equals the reviewed tree, record
`task_state publish`, leave the task worktree in place, and report the PR URL,
reviewed/published head and tree, match result, checks, validation outcome and
remaining limits. Post no comments or edits beyond what `AGENTS.md`
**Authorization** grants for the task's issue.
