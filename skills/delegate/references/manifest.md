# Repo manifest: `.agents/factory.yaml` (draft schema)

A repo that agent-kit works in describes itself in `.agents/factory.yaml`.
agent-kit's prompts and skills name a **phase**; the manifest maps it to the
repo's own procedure. An eval can then supply a different procedure layer
on top of older code without touching agent-kit.

Draft, version 1. The factory step adds the fields it needs (commands,
hosts, grants); a reader ignores fields it does not know.

```yaml
version: 1
agents_md: AGENTS.md            # the repo's rules; read before any phase
phases:                         # phase -> procedure, relative to the repo root
  implement: skills/resolve-issue/SKILL.md
  review: skills/review-change/SKILL.md
  validate: skills/validate-change/SKILL.md
```

- `phases` keys are the phases agent-kit names: `implement`, `review`,
  `validate`, `publish`. A missing phase means the repo has no procedure
  for it; the conductor asks rather than guessing.
- Paths are files (usually a `SKILL.md`), so a worker reads one file and
  follows its links.
- Authorization stays in `agents_md`. The manifest only points at it.
