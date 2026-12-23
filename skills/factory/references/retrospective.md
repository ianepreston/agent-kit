# Retrospective metrics

The [factory hub](../SKILL.md) points here for measuring a batch from the
append-only state logs. The recipe is read-only: it reads
`<kit>/state/batches/<owner>/<repo>/<batch>/events.jsonl` and the task logs
of the issues the batch claimed. It writes nothing into the repo or worktrees
and reports no personal data.

## Inputs and definitions

- **Batch log**: `state/batches/<owner>/<repo>/<batch>/events.jsonl`. Every
  event has an `at` timestamp in UTC (`YYYY-MM-DDTHH:MM:SSZ`), and the batch
  `init` event lists the planned issues.
- **Task logs**: for each issue's `claim` event, the recorded `task` names
  `state/tasks/<owner>/<repo>/<task>/events.jsonl`. Only claimed issues have
  task logs.
- **Dwell**: elapsed time between recorded events.
  - batch dwell: `init` to the last recorded batch event;
  - queue wait: `init` to the issue's first `claim`;
  - stopped dwell: sum of `stop` to the issue's next `resume`, `skip` or
    `done`; an unresolved stop runs to the last batch event and keeps the
    issue's stopped status;
  - wall to publish/end: first `claim` to the first `publish`, `done` or
    `skip`; active work subtracts from that wall time only the stopped dwell
    that falls inside it (a stop after publication counts in stopped dwell
    only), and is never negative.
- **Verdicts**: per task, take the **latest** `run` record per worker session
  (later `run` events replace earlier ones for the same session) and count
  `(phase, verdict)` pairs; count `escalation` triggers, validation outcomes
  (`check --phase validate` counted by its recorded `passed`, or for a record
  without one by `exit` equal to `expected` (default 0), deferrals as
  deferred; `operator-validation` by exit 0), publication tree matches and
  run-record `mismatch` entries.
- **Cost**: from the same latest run record per session, parse the `usage`
  field (`<model>=$<cost>` or
  `<model>=unpriced (<total> tokens: <in> in, <out> out, <cache> cache read)`).
  Sum priced dollar figures and unpriced token counts per model; count
  unpriced entries separately. A run reported with `unpriced` has tokens but
  no dollar cost, and a priced line carries no token breakdown; report both
  and never invent the missing side. `mismatches` counts sessions whose
  intended tier did not match what resolved.

Timestamps are whole seconds, so small durations round to seconds. State logs
are append-only; never edit them for a retrospective.

## Recipe

Run from the target checkout with `<kit>` as the agent-kit checkout path,
`<owner>/<repo>` and `<batch>` substituted:

```sh
python3 - "$kit" <owner>/<repo> <batch> <<'PY'
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

kit = Path(sys.argv[1])
owner, name = sys.argv[2].lower().split("/")
batch = sys.argv[3]
batch_log = kit / "state" / "batches" / owner / name / batch / "events.jsonl"


def read(path):
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def ts(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc
    )


events = read(batch_log)
init = next(e for e in events if e["event"] == "init")
init_at = ts(init["at"])
last_at = ts(events[-1]["at"])
claim_at = {}
stops = defaultdict(list)
open_stop = {}
end_at = {}
final_status = {n: "queued" for n in init["issues"]}
tasks = {}


def close_stop(n, when):
    if n in open_stop:
        stops[n].append((open_stop.pop(n), when))


for e in events:
    kind, n, when = e["event"], e.get("issue"), ts(e["at"])
    if kind == "claim":
        claim_at.setdefault(n, when)
        tasks[n] = e["task"]
        final_status[n] = "running"
    elif kind == "stop":
        open_stop[n] = when
        final_status[n] = e["status"]
    elif kind == "resume":
        close_stop(n, when)
        final_status[n] = e.get("status", "running")
    elif kind == "publish":
        end_at.setdefault(n, when)
        final_status[n] = "published"
    elif kind == "done":
        close_stop(n, when)
        end_at.setdefault(n, when)
        final_status[n] = "done"
    elif kind == "skip":
        close_stop(n, when)
        end_at.setdefault(n, when)
        final_status[n] = "skipped"

issues = []
for n in init["issues"]:
    close_stop(n, last_at)
    row = {"issue": n, "status": final_status[n]}
    if n in claim_at:
        row["queue_wait_s"] = round((claim_at[n] - init_at).total_seconds(), 1)
        row["stopped_s"] = round(
            sum((end - start).total_seconds() for start, end in stops[n]), 1
        )
        if n in end_at:
            start_wall, end_wall = claim_at[n], end_at[n]
            wall = (end_wall - start_wall).total_seconds()
            inside = sum(
                max(0.0, (min(end, end_wall) - max(start, start_wall)).total_seconds())
                for start, end in stops[n]
            )
            row["wall_to_publish_or_end_s"] = round(wall, 1)
            row["active_s"] = round(max(0.0, wall - inside), 1)
    issues.append(row)

verdicts = Counter()
escalations = Counter()
validation = Counter()
trees = Counter()
mismatches = 0
usage = defaultdict(
    lambda: {
        "sessions": 0,
        "priced_usd": 0.0,
        "tokens": 0,
        "in": 0,
        "out": 0,
        "cache_read": 0,
        "unpriced": 0,
    }
)

for n, task in sorted(tasks.items()):
    task_log = kit / "state" / "tasks" / owner / name / task / "events.jsonl"
    if not task_log.is_file():
        continue
    runs = {}
    for e in read(task_log):
        kind = e["event"]
        if kind == "run":
            session = (e["fields"].get("session") or "").split()[0]
            runs[session or e["at"]] = e
        elif kind == "escalation":
            escalations[e["trigger"]] += 1
        elif kind == "check" and e.get("phase") == "validate":
            if e.get("deferred"):
                validation["deferred"] += 1
            elif e.get("passed", e.get("exit") == e.get("expected", 0)):
                validation["passed"] += 1
            else:
                validation["failed"] += 1
        elif kind == "operator-validation":
            key = "operator_passed" if e.get("exit") == 0 else "operator_failed"
            validation[key] += 1
        elif kind == "publish":
            trees["tree_match" if e.get("tree_match") else "tree_mismatch"] += 1
    for e in runs.values():
        verdicts[f"{e.get('phase')}:{e.get('verdict')}"] += 1
        if e["fields"].get("mismatch") not in (None, "none"):
            mismatches += 1
        for part in (e["fields"].get("usage") or "").split(";"):
            part = part.strip()
            if "=" not in part:
                continue
            model, rest = (piece.strip() for piece in part.split("=", 1))
            row = usage[model]
            row["sessions"] += 1
            if rest.startswith("$"):
                row["priced_usd"] += float(rest[1:])
            elif rest.startswith("unpriced"):
                row["unpriced"] += 1
                nums = [
                    int(word)
                    for word in rest.replace(",", " ").split()
                    if word.isdigit()
                ]
                if len(nums) >= 4:
                    row["tokens"] += nums[0]
                    row["in"] += nums[1]
                    row["out"] += nums[2]
                    row["cache_read"] += nums[3]

print(
    json.dumps(
        {
            "batch": {
                "dwell_s": round((last_at - init_at).total_seconds(), 1),
                "events": len(events),
                "issues": issues,
            },
            "verdicts": dict(sorted(verdicts.items())),
            "escalations": dict(sorted(escalations.items())),
            "validation": dict(sorted(validation.items())),
            "publication": dict(sorted(trees.items())),
            "mismatches": mismatches,
            "usage_by_model": {
                model: usage[model] for model in sorted(usage)
            },
        },
        indent=2,
    )
)
PY
```

Report the batch dwell, per-issue dwell and statuses, verdict and escalation
counts, validation and publication outcomes, mismatches, and per-model usage
including unpriced entries. Do not include personal data from notes or logs;
model ids, counts and durations are enough.
