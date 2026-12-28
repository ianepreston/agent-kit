# Write an issue

Read `AGENTS.md` first. This is how an agent-kit issue is written; the
process around it (research, review, approval, publication) is the kit's
`scope` skill, whose publication rules win over this procedure. There is no
separate issue template: use the layout below.

## Layout

The title is `<area>: <what changes>`, with the same lowercase `<area>` names
as commit subjects (`install:`, `delegate:`, `scout:`, `scripts:` …).

- `## Problem`: what the kit does or lacks now and why it matters, citing
  files as `path` or `path:line`, with the researched SHA named once.
- `## Proposal`: what the change does, including the decisions the user
  settled. Name roles, tiers, manifest fields and scripts the way the repo
  does. Do not name a model id: tiers are named, and `tiers.env` holds the ids.
- `## Expected files`: the files or directories likely to change.
- `## Dependencies`: issues or outside work this waits on, or `None`.
- `## Out of scope`: what a reader might expect here and will not get.
- `## Acceptance`: a list of testable results. Include `unittest` coverage
  when `scripts/` or a guardrail changes, and `README.md` when files are
  added, moved or removed.
- `Validation needs: <needs>`: `none` when `scripts/check` and
  `./install --dry-run` are enough. Otherwise name what is needed, for
  example a `--suffix` candidate install, which changes the live Omnigent
  server and needs the user.
- `Suggested start: <start>`: `hard` for a change across several roles,
  skills or contracts, or to a guardrail; otherwise `default`.
- `## Related` (optional): issues for context only.

## Rules

- One issue is one PR. Split work that can be reviewed and merged separately.
- Say so when a proposal changes a guardrail or `AGENTS.md`
  **Authorization**: a reviewer blocks loosening that the issue did not ask
  for.
- The kit runs from its installed copy, so an acceptance criterion about
  worker or conductor behaviour needs a candidate install to check. Put that
  in `Validation needs`.
- The repo is public: apply `AGENTS.md`'s **Public repository: no PII**
  section to the title, body and any quoted output.
