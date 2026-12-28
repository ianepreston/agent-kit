#!/usr/bin/env python3
"""Record and inspect issue-pipeline task state in an append-only log.

State lives outside the target repo and its worktree, under
<agent-kit>/state/tasks/<owner>/<repo>/<task>/ (owner and repo lowercased):

  events.jsonl   append-only events, one JSON object per line
  issue.md       frozen issue text and design-changing comments

Commands: intake, init, base, freeze-issue, inputs, procedure, procedures,
risk, check, operator-validation, dispatch, record-turn, run, close,
escalation, hooks, usage, head, publish, show, missing. See
skills/issue-pipeline/references/state.md.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

import error_text

KIT = Path(__file__).resolve().parent.parent
DEFAULT_ROOT = KIT / "state" / "tasks"

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TASK_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
FULL_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
RESOLVED_RE = re.compile(r"^\S+ \S+ effort \S+$")
CLOSED_RE = re.compile(r"^(yes|no) \((.+)\)$")
FENCE_RE = re.compile(r"`{3,}|~{3,}")

RUN_KEYS = (
    "task",
    "session",
    "agent",
    "agent-kit",
    "intended",
    "resolved",
    "usage",
    "mismatch",
    "procedure",
    "repo",
    "refs",
    "corrections",
    "base-checkout",
    "escalations",
    "closed",
)
PHASES = ("implement", "review", "validate", "publish")
RUN_PHASES = ("implement", "review", "validate")
# Causes of a BLOCKED run: boot-failure (the worker never booted) and
# quota-exhausted (a Claude-tier turn failed on the exhausted usage window and
# made no change; the quota-fallback escalation needs one from its --from).
RUN_CAUSES = ("boot-failure", "quota-exhausted")
# FACTORY-REPORT verdicts per role (skills/delegate/references/report.md).
VERDICTS = {
    "implement": ("DONE", "BLOCKED"),
    "review": ("APPROVE", "REQUEST_CHANGES", "BLOCKED"),
    "validate": ("DONE", "BLOCKED"),
}
REPORT_VERDICTS = {
    **VERDICTS,
    "explore": ("DONE", "BLOCKED"),
    "spec": ("DONE", "BLOCKED"),
}
REPORT_PHASE_ROLES = {
    "implement": "implement",
    "review": "review",
    "validate": "validate",
}
REPORT_FIELDS = ("role", "head", "pr", "verdict", "still-running")
CHECK_RESULT_RE = re.compile(
    r"^exit\s+(\d+)(?:\s+\(expected\s+(\d+)\))?$"
)
SESSION_RE = re.compile(r"^\S+$")
REPO_HEAD_RE = re.compile(r"\bhead (\S+)\s*$")
ESCALATION_ENTRY_RE = re.compile(r"^(\S+)\s*->\s*(\S+)\s*:\s*(\S+)$")
ESCALATION_TRIGGERS = (
    "second-fix-cycle",
    "hard-at-intake",
    "quota-fallback",
)
# Conductor steps that run the dev-environment prefix and hash the shared git
# hooks before and after (skills/issue-pipeline/references/publishing.md).
HOOK_STEPS = ("warm-up", "commit")
USAGE_TOKEN_RE = re.compile(
    r"(\d[\d,]*)\s+tokens:\s*(\d[\d,]*)\s+in,\s*(\d[\d,]*)\s+out,"
    r"\s*(\d[\d,]*)\s+cache read"
)


class StateError(Exception):
    pass


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def task_dir(root, repo, task):
    if not REPO_RE.fullmatch(repo):
        raise StateError(f"--repo must be <owner>/<name>, got {repo!r}")
    if any(part in (".", "..") for part in repo.split("/")):
        raise StateError(f"bad --repo {repo!r}")
    if not TASK_RE.fullmatch(task):
        raise StateError(f"bad --task {task!r}")
    # GitHub owner and repo names are case-insensitive and contain no `/`,
    # so <owner>/<repo>/<task> nesting cannot collide (a-b/c vs a/b-c).
    owner, name = repo.lower().split("/")
    return Path(root) / owner / name / task


def check_sha(value, label, full=True):
    pattern = FULL_SHA_RE if full else SHA_RE
    if not pattern.fullmatch(value):
        raise StateError(f"{label} is not a valid commit tree/SHA: {value!r}")
    return value.lower()


def append_event(directory, event):
    record = {"at": now()}
    record.update(event)
    with open(directory / "events.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return record


def read_events(directory):
    path = directory / "events.jsonl"
    if not path.is_file():
        raise StateError(f"task not initialized: {directory}")
    events = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as error:
            raise StateError(f"corrupt events.jsonl line {number}: {error}")
        if not isinstance(event, dict) or not isinstance(event.get("event"), str):
            raise StateError(f"events.jsonl line {number} has no event name")
        events.append(event)
    return events


def require_init(directory):
    if not (directory / "events.jsonl").is_file():
        raise StateError(f"task not initialized: {directory}")


def replay(events, repo, task):
    summary = {
        "repo": repo,
        "task": task,
        "base": None,
        "issue": None,
        "inputs": None,
        "procedures": {},
        "checks": [],
        "operator_validations": [],
        "dispatches": [],
        "runs": [],
        "escalations": [],
        "hooks": [],
        "base_syncs": [],
        "base_sync": None,
        "risk": None,
        "usage": None,
        "head": None,
        "publish": None,
        "events": [],
    }
    for seq, event in enumerate(events):
        kind = event["event"]
        summary["events"].append(kind)
        if kind == "init":
            continue
        if kind == "base":
            summary["base"] = {"branch": event["branch"], "sha": event["sha"]}
        elif kind == "issue":
            summary["issue"] = {
                "file": event.get("file", "issue.md"),
                "sha256": event.get("sha256"),
                "source": event.get("source"),
                "comments": event.get("comments", []),
            }
        elif kind == "procedure":
            summary["procedures"][event["phase"]] = {
                "path": event["path"],
                "repo_commit": event["repo_commit"],
            }
        elif kind == "check":
            item = {"seq": seq, "at": event["at"]}
            for key in (
                "command",
                "exit",
                "expected",
                "deferred",
                "phase",
                "timeout",
                "agent",
                "session",
                "head",
            ):
                if key in event:
                    item[key] = event[key]
            if event.get("exit") is None or "deferred" in event:
                item["passed"] = False
            else:
                expected = event.get("expected", 0)
                item["expected"] = expected
                item["passed"] = event["exit"] == expected
            summary["checks"].append(item)
        elif kind == "operator-validation":
            item = {
                "seq": seq,
                "at": event["at"],
                "role": event.get("role"),
                "command": event.get("command"),
                "exit": event.get("exit"),
                "head": event.get("head"),
            }
            if "note" in event:
                item["note"] = event["note"]
            summary["operator_validations"].append(item)
        elif kind == "dispatch":
            if not any(
                item["session"] == event["session"] for item in summary["dispatches"]
            ):
                summary["dispatches"].append(
                    {
                        "seq": seq,
                        "at": event["at"],
                        "session": event["session"],
                        "agent": event["agent"],
                        "phase": event["phase"],
                        "title": event["title"],
                    }
                )
        elif kind == "run":
            fields = {key: event["fields"].get(key) for key in RUN_KEYS}
            session = session_id(fields.get("session"))
            dispatch = next(
                (d for d in summary["dispatches"] if d["session"] == session), None
            )
            fields["phase"] = dispatch["phase"] if dispatch else event.get("phase")
            fields["verdict"] = event.get("verdict")
            fields["cause"] = event.get("cause")
            fields["recorded_at"] = event["at"]
            fields["first_seq"] = seq
            fields["last_seq"] = seq
            for index, earlier in enumerate(summary["runs"]):
                if session and session_id(earlier.get("session")) == session:
                    fields["updates"] = earlier.get("updates", 0) + 1
                    fields["first_seq"] = earlier["first_seq"]
                    summary["runs"][index] = fields
                    break
            else:
                summary["runs"].append(fields)
        elif kind == "close":
            session = event.get("session")
            for run in summary["runs"]:
                if session and session_id(run.get("session")) == session:
                    run["closed"] = event.get("closed")
                    break
        elif kind == "inputs":
            summary["inputs"] = {"file": event["file"], "sha256": event["sha256"]}
        elif kind == "escalation":
            summary["escalations"].append(
                {
                    "seq": seq,
                    "at": event["at"],
                    "from": event["from"],
                    "to": event["to"],
                    "trigger": event.get("trigger"),
                }
            )
        elif kind == "hooks":
            summary["hooks"].append(
                {
                    "seq": seq,
                    "at": event["at"],
                    "step": event["step"],
                    "worktree": event["worktree"],
                    "outcome": event["outcome"],
                    "changed": event.get("changed", []),
                }
            )
        elif kind == "base-sync":
            item = {
                "seq": seq,
                "at": event["at"],
                "branch": event.get("branch"),
                "task_branch": event.get("task_branch"),
                "base": event.get("base"),
                "previous": event.get("previous"),
                "head": event.get("head"),
                "tree": event.get("tree"),
                "updated": bool(event.get("updated")),
            }
            summary["base_syncs"].append(item)
            summary["base_sync"] = item
        elif kind == "risk":
            summary["risk"] = {
                "base": event["base"],
                "snapshot": event["snapshot"],
                "level": event["level"],
                "backup": event["backup"],
                "rules": event.get("rules", []),
                "matched": event.get("matched", []),
            }
        elif kind == "usage":
            summary["usage"] = {
                "session": event.get("session"),
                "baseline": event.get("baseline"),
                "cumulative": event.get("cumulative"),
                "total": event.get("total"),
                "by_model": event.get("by_model"),
                "notes": event.get("notes", []),
            }
        elif kind == "head":
            summary["head"] = {"sha": event["sha"], "tree": event["tree"]}
        elif kind == "publish":
            summary["publish"] = {
                "pr": event["pr"],
                "published_head": event["published_head"],
                "published_tree": event["published_tree"],
                "reviewed_head": event["reviewed_head"],
                "reviewed_tree": event["reviewed_tree"],
                "tree_match": event["tree_match"],
            }
        else:
            continue
    return summary


def session_id(value):
    """The conversation id: the first word of a run record's `session` field."""
    if not isinstance(value, str) or not value.split():
        return None
    return value.split()[0]


def agent_name(value):
    """The agent name: the first word of a run record's `agent` field."""
    if not isinstance(value, str) or not value.split():
        return None
    return value.split()[0]


def dispatch_for_session(events, session):
    """The dispatch record for a conversation id, or None."""
    return next(
        (
            event
            for event in events
            if event["event"] == "dispatch" and event["session"] == session
        ),
        None,
    )


def has_dispatched_agent(events, agent):
    """Whether any dispatch record names exactly this agent."""
    return any(
        event["event"] == "dispatch" and event["agent"] == agent for event in events
    )


def parse_escalations(value):
    """Parse a run record's `escalations` field into (from, to, trigger) tuples.

    Returns None when the field is not `none` and does not parse.
    """
    value = (value or "").strip()
    if value == "none":
        return []
    entries = []
    for part in value.split(";"):
        match = ESCALATION_ENTRY_RE.fullmatch(part.strip())
        if not match:
            return None
        entries.append(match.groups())
    return entries


def summarize(args):
    directory = task_dir(args.root, args.repo, args.task)
    summary = replay(read_events(directory), args.repo, args.task)
    return directory, summary


def valid_closed(value):
    """Whether a run record's `closed` value is `yes|no (<reason>)`."""
    if not isinstance(value, str):
        return False
    match = CLOSED_RE.fullmatch(value)
    return bool(match and match.group(2).strip())


def validate_closed(value, label="run record `closed`"):
    if not valid_closed(value):
        raise StateError(f"{label} must be `yes (<reason>)` or `no (<reason>)`")
    return value


def validate_run_fields(fields):
    missing = [key for key in RUN_KEYS if not fields.get(key)]
    if missing:
        raise StateError("missing run record field(s): " + ", ".join(missing))
    if not RESOLVED_RE.fullmatch(fields["resolved"]):
        raise StateError(
            "run record `resolved` must be `<harness> <model> effort <effort>`"
        )
    validate_closed(fields["closed"])
    for key, value in fields.items():
        if key not in RUN_KEYS:
            raise StateError(f"unknown run record field {key!r}")
        if not isinstance(value, str) or not value.strip():
            raise StateError(f"empty run record field {key!r}")


def parse_run_text(text):
    lines = [line.strip() for line in text.splitlines()]
    starts = [index for index, line in enumerate(lines) if line == "AGENT-KIT-RUN"]
    if not starts:
        raise StateError("no AGENT-KIT-RUN block in input")
    start = starts[-1]
    try:
        end = lines.index("END-AGENT-KIT-RUN", start + 1)
    except ValueError:
        raise StateError("AGENT-KIT-RUN block has no END-AGENT-KIT-RUN line")
    fields = {}
    for line in lines[start + 1 : end]:
        if not line or FENCE_RE.fullmatch(line):
            continue
        if ":" not in line:
            raise StateError(f"not a `key: value` run record line: {line!r}")
        key, value = line.split(":", 1)
        key, value = key.strip(), value.strip()
        if key not in RUN_KEYS:
            raise StateError(f"unknown run record field {key!r}")
        if key in fields:
            raise StateError(f"duplicate run record field {key!r}")
        if not value:
            raise StateError(f"empty run record field {key!r}")
        fields[key] = value
    validate_run_fields(fields)
    return fields


def parse_run_fields(items):
    fields = {}
    for item in items:
        if "=" not in item:
            raise StateError(f"--field needs KEY=VALUE, got {item!r}")
        key, value = item.split("=", 1)
        key, value = key.strip(), value.strip()
        if key not in RUN_KEYS:
            raise StateError(f"unknown run record field {key!r}")
        if key in fields:
            raise StateError(f"duplicate run record field {key!r}")
        fields[key] = value
    validate_run_fields(fields)
    return fields


def parse_report_check(value):
    """Parse one FACTORY-REPORT `checks:` value into a check record.

    Returns None for `none`.
    """
    value = value.strip()
    if value == "none":
        return None
    match = re.fullmatch(r"(.+)\s+=>\s+(.+)", value)
    if not match:
        raise StateError(
            "malformed report `checks:` line: expected `<command> => exit <n> "
            "[ (expected <m>) ]`, `<command> => deferred: <reason>` or `none`, "
            f"got {value!r}"
        )
    command, result = match.group(1).strip(), match.group(2).strip()
    if not command:
        raise StateError("report `checks:` line has an empty command")
    if result.startswith("deferred:"):
        reason = result[len("deferred:") :].strip()
        if not reason:
            raise StateError(
                f"report `checks:` line for {command!r} has an empty deferral reason"
            )
        return {"command": command, "deferred": reason}
    result_match = CHECK_RESULT_RE.fullmatch(result)
    if not result_match:
        raise StateError(
            f"malformed report `checks:` result for {command!r}: {result!r}"
        )
    check = {
        "command": command,
        "exit": int(result_match.group(1)),
        "expected": int(result_match.group(2)) if result_match.group(2) else 0,
    }
    return check


def validate_report(report):
    role = report["role"]
    if role not in REPORT_VERDICTS:
        raise StateError(f"unknown report role {role!r}")
    head = report["head"]
    if head != "none" and not SHA_RE.fullmatch(head):
        raise StateError(f"report `head` must be a commit SHA or none, got {head!r}")
    if role == "review" and head == "none":
        raise StateError("a review report's `head` must be the reviewed commit SHA")
    if role == "spec" and head == "none":
        raise StateError("a spec report's `head` must be the researched commit SHA")
    if report["pr"] != "none" and any(ch.isspace() for ch in report["pr"]):
        raise StateError(f"report `pr` must be one URL or none, got {report['pr']!r}")
    if report["verdict"] not in REPORT_VERDICTS[role]:
        raise StateError(
            f"report verdict {report['verdict']!r} is not valid for a {role} "
            "report (expected " + ", ".join(REPORT_VERDICTS[role]) + ")"
        )


def parse_report_text(text):
    """Parse the last FACTORY-REPORT block in a worker's report file."""
    lines = [line.strip() for line in text.splitlines()]
    starts = [index for index, line in enumerate(lines) if line == "FACTORY-REPORT"]
    if not starts:
        raise StateError("no FACTORY-REPORT block in report")
    start = starts[-1]
    try:
        end = lines.index("END-FACTORY-REPORT", start + 1)
    except ValueError:
        raise StateError("FACTORY-REPORT block has no END-FACTORY-REPORT line")
    trailing = [
        line
        for line in lines[end + 1 :]
        if line and not FENCE_RE.fullmatch(line)
    ]
    if trailing:
        raise StateError(
            "FACTORY-REPORT block must be the last lines of the report; found "
            f"content after END-FACTORY-REPORT: {trailing[0]!r}"
        )
    fields = {}
    raw_checks = []
    saw_checks = False
    for line in lines[start + 1 : end]:
        if not line or FENCE_RE.fullmatch(line):
            continue
        if ":" not in line:
            raise StateError(f"not a `key: value` report line: {line!r}")
        key, value = line.split(":", 1)
        key, value = key.strip(), value.strip()
        if key == "checks":
            saw_checks = True
            raw_checks.append(value)
            continue
        if key not in REPORT_FIELDS:
            raise StateError(f"unknown report field {key!r}")
        if key in fields:
            raise StateError(f"duplicate report field {key!r}")
        if not value:
            raise StateError(f"empty report field {key!r}")
        fields[key] = value
    missing = [key for key in REPORT_FIELDS if key not in fields]
    if not saw_checks:
        missing.append("checks")
    if missing:
        raise StateError("missing report field(s): " + ", ".join(missing))
    parsed_checks = []
    for value in raw_checks:
        check = parse_report_check(value)
        if check is None:
            if len(raw_checks) > 1:
                raise StateError(
                    "`checks: none` must be the only checks line in a report"
                )
            continue
        parsed_checks.append(check)
    report = dict(fields)
    report["checks"] = parsed_checks
    validate_report(report)
    return report


def check_report_matches_run(report, fields, phase):
    expected_role = REPORT_PHASE_ROLES[phase]
    if report["role"] != expected_role:
        raise StateError(
            f"report role {report['role']!r} does not match the dispatched "
            f"{phase} session (expected {expected_role!r})"
        )
    match = REPO_HEAD_RE.search(fields.get("repo") or "")
    if not match:
        raise StateError(
            "run record `repo` has no `head <sha|none>` to cross-check "
            "the report"
        )
    run_head = match.group(1)
    # An implement report with uncommitted edits says `head: none` while the
    # run record names the conductor's snapshot SHA, so only a named report
    # head is compared. validate_report already requires a review report to
    # name its SHA.
    if report["head"] != "none" and run_head.lower() != report["head"].lower():
        raise StateError(
            f"report head {report['head']!r} does not match the run record's "
            f"`repo:` head {run_head!r}"
        )


def usage_tokens(obj, label):
    """Extract normalized token counts from a usage mapping, or None."""
    fields = {}
    found = False
    for key, out_key in (
        ("input_tokens", "in"),
        ("output_tokens", "out"),
        ("cache_read_input_tokens", "cache_read"),
        ("total_tokens", "tokens"),
    ):
        if key not in obj or obj.get(key) is None:
            fields[out_key] = None
            continue
        value = obj[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise StateError(
                f"usage {label} {key} must be a non-negative integer, got {value!r}"
            )
        fields[out_key] = value
        found = True
    if not found:
        return None
    for key in ("in", "out", "cache_read"):
        if fields[key] is None:
            fields[key] = 0
    if fields["tokens"] is None:
        fields["tokens"] = fields["in"] + fields["out"] + fields["cache_read"]
    return fields


def usage_cost(obj, hidden, label):
    """Return (cost_usd or None, unpriced) for one usage mapping."""
    value = obj.get("total_cost_usd")
    if value is None:
        return None, True
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise StateError(
            f"usage {label} total_cost_usd must be a non-negative number, "
            f"got {value!r}"
        )
    if hidden or value == 0:
        return None, True
    return round(float(value), 6), False


def parse_usage_input(text):
    """Parse sys_session_get_info JSON or a usage object.

    Returns (session_id or None, total, by_model), where total and each
    by_model entry hold `tokens`, `in`, `out`, `cache_read`, `cost_usd` and
    `unpriced`.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise StateError(f"usage input is not valid JSON: {error}")
    if not isinstance(data, dict):
        raise StateError("usage input must be a JSON object")
    session = None
    if isinstance(data.get("session_id"), str) and data["session_id"].strip():
        session = data["session_id"].strip()
    if "usage" in data:
        usage = data["usage"]
        if not isinstance(usage, dict):
            raise StateError("usage input has no usage object")
    else:
        usage = data
    hidden = usage.get("cost_hidden", False)
    if not isinstance(hidden, bool):
        raise StateError("usage cost_hidden must be true or false")
    raw_models = usage.get("by_model")
    if not isinstance(raw_models, dict) or not raw_models:
        raise StateError("usage input needs a non-empty by_model object")
    by_model = {}
    for model, obj in raw_models.items():
        if not isinstance(model, str) or not model.strip():
            raise StateError(f"usage model name must be non-empty, got {model!r}")
        if not isinstance(obj, dict):
            raise StateError(f"usage model {model!r} must be an object")
        tokens = usage_tokens(obj, f"model {model!r}")
        if tokens is None:
            raise StateError(f"usage model {model!r} has no token counts")
        cost, unpriced = usage_cost(obj, hidden, f"model {model!r}")
        if tokens["tokens"] <= 0 and cost is None:
            continue
        by_model[model] = {
            **tokens,
            "cost_usd": cost,
            "unpriced": unpriced,
        }
    if not by_model:
        raise StateError("usage input has no model tokens or cost")
    total_tokens = usage_tokens(usage, "total")
    if total_tokens is None:
        total_tokens = {
            key: sum(entry[key] for entry in by_model.values())
            for key in ("tokens", "in", "out", "cache_read")
        }
    if "total_cost_usd" in usage:
        total_cost, total_unpriced = usage_cost(usage, hidden, "total")
    else:
        priced = [
            entry["cost_usd"]
            for entry in by_model.values()
            if entry["cost_usd"] is not None
        ]
        any_unpriced = any(entry["unpriced"] for entry in by_model.values())
        if priced and not any_unpriced:
            total_cost, total_unpriced = round(sum(priced), 6), False
        else:
            total_cost, total_unpriced = None, True
    total = {
        **total_tokens,
        "cost_usd": total_cost,
        "unpriced": total_unpriced,
    }
    return session, total, by_model


def parse_run_usage(value):
    """Parse a run record's `usage` field into per-model entries."""
    entries = []
    for part in (value or "").split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        model, rest = (piece.strip() for piece in part.split("=", 1))
        if not model or not rest:
            continue
        if rest.startswith("$"):
            try:
                cost = float(rest[1:].strip())
            except ValueError:
                continue
            if cost < 0:
                continue
            entries.append(
                {
                    "model": model,
                    "cost_usd": round(cost, 6),
                    "tokens": None,
                    "in": None,
                    "out": None,
                    "cache_read": None,
                }
            )
        elif rest.startswith("unpriced"):
            match = USAGE_TOKEN_RE.search(rest)
            if match:
                numbers = [
                    int(match.group(index).replace(",", ""))
                    for index in range(1, 5)
                ]
            else:
                numbers = [
                    int(word)
                    for word in rest.replace(":", " ").replace(",", " ").split()
                    if word.isdigit()
                ]
            if len(numbers) < 4:
                continue
            entries.append(
                {
                    "model": model,
                    "cost_usd": None,
                    "tokens": numbers[0],
                    "in": numbers[1],
                    "out": numbers[2],
                    "cache_read": numbers[3],
                }
            )
    return entries


def split_worker_usage(by_model, run_usage_values, notes=None):
    """Split worker run-record usage out of a session's per-model total.

    Returns (by_model with workers and conductor entries, notes). Fields that
    cannot be split are None and explained in notes.
    """
    grouped = {}
    for value in run_usage_values:
        for entry in parse_run_usage(value):
            grouped.setdefault(entry["model"], []).append(entry)
    notes = list(notes or [])
    result = {}
    for model in sorted(by_model):
        total = by_model[model]
        entries = grouped.pop(model, [])
        count = len(entries)
        priced = [entry for entry in entries if entry["cost_usd"] is not None]
        unpriced = [entry for entry in entries if entry["cost_usd"] is None]
        all_priced = count > 0 and len(priced) == count
        all_unpriced = count > 0 and len(unpriced) == count
        if count == 0 or all_unpriced:
            worker_tokens = sum(entry["tokens"] for entry in entries)
            worker_in = sum(entry["in"] for entry in entries)
            worker_out = sum(entry["out"] for entry in entries)
            worker_cache = sum(entry["cache_read"] for entry in entries)
        else:
            worker_tokens = worker_in = worker_out = worker_cache = None
        if count == 0:
            worker_cost = 0.0
        elif all_priced:
            worker_cost = round(sum(entry["cost_usd"] for entry in priced), 6)
        else:
            worker_cost = None
        workers = {
            "sessions": count,
            "tokens": worker_tokens,
            "in": worker_in,
            "out": worker_out,
            "cache_read": worker_cache,
            "cost_usd": worker_cost,
        }

        if total["cost_usd"] is None:
            notes.append(
                f"model {model} is unpriced: conductor cost share cannot be split"
            )
            conductor_cost = None
        elif count == 0:
            conductor_cost = total["cost_usd"]
        elif all_priced:
            difference = round(total["cost_usd"] - worker_cost, 6)
            if difference < 0:
                notes.append(
                    f"worker cost for model {model} exceeds the session total: "
                    "conductor cost share cannot be split"
                )
                conductor_cost = None
            else:
                conductor_cost = difference
        else:
            notes.append(
                f"model {model} has unpriced worker usage: "
                "conductor cost share cannot be split"
            )
            conductor_cost = None

        if count == 0 or all_unpriced:
            differences = {
                "tokens": total["tokens"] - worker_tokens,
                "in": total["in"] - worker_in,
                "out": total["out"] - worker_out,
                "cache_read": total["cache_read"] - worker_cache,
            }
            if any(value < 0 for value in differences.values()):
                notes.append(
                    f"worker tokens for model {model} exceed the session total: "
                    "conductor token share cannot be split"
                )
                conductor_tokens = {
                    "tokens": None,
                    "in": None,
                    "out": None,
                    "cache_read": None,
                }
            else:
                conductor_tokens = differences
        else:
            notes.append(
                f"model {model} has priced worker usage without a token breakdown: "
                "conductor token share cannot be split"
            )
            conductor_tokens = {
                "tokens": None,
                "in": None,
                "out": None,
                "cache_read": None,
            }
        conductor = {
            **conductor_tokens,
            "cost_usd": conductor_cost,
        }
        result[model] = {**total, "workers": workers, "conductor": conductor}
    for model in sorted(grouped):
        notes.append(
            f"worker usage for model {model} is not in the session total"
        )
    return result, notes


USAGE_TOKEN_KEYS = ("tokens", "in", "out", "cache_read")


def usage_entry_ok(entry):
    """True when a stored usage entry has integer tokens and a usable cost."""
    if not isinstance(entry, dict):
        return False
    for key in USAGE_TOKEN_KEYS:
        value = entry.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return False
    cost = entry.get("cost_usd")
    if cost is not None and (
        isinstance(cost, bool) or not isinstance(cost, (int, float)) or cost < 0
    ):
        return False
    return True


def usage_snapshot_ok(snapshot):
    """True when a stored cumulative snapshot can serve as a baseline."""
    if not isinstance(snapshot, dict) or not usage_entry_ok(snapshot.get("total")):
        return False
    by_model = snapshot.get("by_model")
    if not isinstance(by_model, dict):
        return False
    return all(usage_entry_ok(entry) for entry in by_model.values())


def usage_within(earlier, current):
    """True when every count and priced cost of `earlier` is <= `current`.

    A conductor session's usage only grows, so an earlier snapshot of the
    same session is contained in every later one.
    """

    def entry_within(old, new):
        if any(old[key] > new[key] for key in USAGE_TOKEN_KEYS):
            return False
        if old["cost_usd"] is not None and new["cost_usd"] is not None:
            return old["cost_usd"] <= new["cost_usd"] + 1e-9
        return True

    if not entry_within(earlier["total"], current["total"]):
        return False
    for model, entry in earlier["by_model"].items():
        if model not in current["by_model"]:
            if entry["tokens"] > 0 or (entry["cost_usd"] or 0) > 0:
                return False
            continue
        if not entry_within(entry, current["by_model"][model]):
            return False
    return True


def usage_difference(current, earlier, notes):
    """Return `current - earlier` per model and in total.

    Costs subtract only when both sides are priced; otherwise the difference
    is unpriced (cost None).
    """

    def entry_difference(new, old, label):
        diff = {key: new[key] - (old[key] if old else 0) for key in USAGE_TOKEN_KEYS}
        if new["cost_usd"] is None:
            diff["cost_usd"], diff["unpriced"] = None, True
        elif old is None:
            diff["cost_usd"], diff["unpriced"] = new["cost_usd"], False
        elif old["cost_usd"] is None:
            notes.append(
                f"{label} is unpriced in the baseline snapshot: "
                "its cost for this segment cannot be computed"
            )
            diff["cost_usd"], diff["unpriced"] = None, True
        else:
            diff["cost_usd"] = round(max(new["cost_usd"] - old["cost_usd"], 0), 6)
            diff["unpriced"] = False
        return diff

    old_models = earlier["by_model"] if earlier else {}
    by_model = {}
    for model in sorted(current["by_model"]):
        diff = entry_difference(
            current["by_model"][model], old_models.get(model), f"model {model}"
        )
        if diff["tokens"] <= 0 and not diff["cost_usd"]:
            continue
        by_model[model] = diff
    total = entry_difference(
        current["total"], earlier["total"] if earlier else None, "the total"
    )
    return {"total": total, "by_model": by_model}


def usage_sum(parts):
    """Sum usage segments ({"total", "by_model"}) into one usage."""

    def add(entries):
        summed = {key: sum(entry[key] for entry in entries) for key in USAGE_TOKEN_KEYS}
        if entries and all(entry["cost_usd"] is not None for entry in entries):
            summed["cost_usd"] = round(sum(entry["cost_usd"] for entry in entries), 6)
            summed["unpriced"] = False
        else:
            summed["cost_usd"], summed["unpriced"] = None, True
        return summed

    models = {}
    for part in parts:
        for model, entry in part["by_model"].items():
            models.setdefault(model, []).append(entry)
    return {
        "total": add([part["total"] for part in parts]),
        "by_model": {model: add(models[model]) for model in sorted(models)},
    }


def session_baseline(repo_directory, session, current, notes):
    """Find the latest earlier usage snapshot of `session` in any task.

    Scans every task log under the repo's state directory (the current task
    included) and returns (task, event) for the snapshot with the most tokens
    that `current` still contains, or None.
    """
    best = None
    if not repo_directory.is_dir():
        return None
    for path in sorted(repo_directory.iterdir()):
        if not (path / "events.jsonl").is_file():
            continue
        try:
            events = read_events(path)
        except StateError as error:
            notes.append(
                f"task log {path.name} is unreadable and was not searched for "
                f"an earlier snapshot of session {session}: "
                + error_text.error_line(error)
            )
            continue
        for event in events:
            if event.get("event") != "usage" or event.get("session") != session:
                continue
            snapshot = event.get("cumulative")
            if not usage_snapshot_ok(snapshot):
                continue
            if not usage_within(snapshot, current):
                notes.append(
                    f"a snapshot of session {session} in task {path.name} "
                    f"(at {event.get('at')}) is not contained in this one and "
                    "is not used as the baseline"
                )
                continue
            key = (snapshot["total"]["tokens"], str(event.get("at", "")))
            if best is None or key > best[0]:
                best = (key, path.name, event)
    if best is None:
        return None
    return best[1], best[2]


def missing_fields(directory, summary):
    missing = []
    base = summary["base"]
    if not base or not base.get("sha") or not base.get("branch"):
        missing.append("base SHA and base branch")

    issue = summary["issue"]
    if not issue:
        missing.append("frozen issue text with sha256 and included comments")
    else:
        if not issue.get("sha256"):
            missing.append("frozen issue sha256")
        if issue.get("comments") is None:
            missing.append("included comments list")
        frozen = directory / issue.get("file", "issue.md")
        if not frozen.is_file():
            missing.append("frozen issue file issue.md")
        else:
            actual = hashlib.sha256(frozen.read_bytes()).hexdigest()
            if actual != issue.get("sha256"):
                missing.append("frozen issue file sha256 does not match recorded sha256")

    procedures = summary["procedures"]
    for phase in PHASES:
        if phase in ("implement", "review"):
            needed = True
        else:
            needed = phase in procedures
        if not needed:
            continue
        procedure = procedures.get(phase)
        if not procedure or not procedure.get("path") or not procedure.get("repo_commit"):
            missing.append(f"{phase} procedure path and repo commit")

    if not any(check.get("exit") is not None for check in summary["checks"]):
        missing.append("check command and exit status")
    for index, check in enumerate(summary["checks"], 1):
        if not check.get("command") or (
            check.get("exit") is None and not check.get("deferred")
        ):
            missing.append(f"check {index} command and exit status")

    runs = summary["runs"]
    dispatches = summary["dispatches"]
    if not runs:
        missing.append("worker run record with resolved harness, model and effort")
    run_escalations = []
    for index, run in enumerate(runs, 1):
        for key in RUN_KEYS:
            if not run.get(key):
                missing.append(f"run {index} field {key}")
        if not run.get("resolved") or not RESOLVED_RE.fullmatch(run["resolved"]):
            missing.append(f"run {index} resolved harness, model and effort")
        if not valid_closed(run.get("closed")):
            missing.append(
                f"run {index} closed must be `yes (<reason>)` or `no (<reason>)`"
            )
        if run.get("phase") not in RUN_PHASES:
            missing.append(f"run {index} phase (implement, review or validate)")
        elif run.get("verdict") not in VERDICTS[run["phase"]]:
            missing.append(f"run {index} verdict from the worker's FACTORY-REPORT")
        cause = run.get("cause")
        if cause is not None:
            if cause not in RUN_CAUSES:
                missing.append(
                    f"run {index} cause must be one of {', '.join(RUN_CAUSES)}"
                )
            elif run.get("verdict") != "BLOCKED":
                missing.append(
                    f"run {index} cause {cause} needs verdict BLOCKED"
                )
        entries = parse_escalations(run.get("escalations"))
        if entries is None:
            missing.append(
                f"run {index} escalations field is not `none` or "
                "`<from> -> <to>: <trigger>; ...`"
            )
            entries = []
        run_escalations.append(entries)

    # Every dispatched session has a run record, and every run record belongs
    # to a dispatched session (matched by conversation id).
    run_by_session = {session_id(run.get("session")): run for run in runs}
    dispatched = {item["session"]: item for item in dispatches}
    for item in dispatches:
        if item["session"] not in run_by_session:
            missing.append(
                f"run record for dispatched {item['phase']} session "
                f"{item['session']} ({item['agent']})"
            )
    for index, run in enumerate(runs, 1):
        if session_id(run.get("session")) not in dispatched:
            missing.append(f"run {index} has no dispatch record for its session")

    def verdict_of(item):
        run = run_by_session.get(item["session"])
        return run.get("verdict") if run else None

    reviews = [item for item in dispatches if item["phase"] == "review"]

    # Base freshness: a fresh origin/<default> sync is recorded before the
    # final review, and evidence from before a sync that updated the tree is
    # not reused for the synced tree. A no-op sync (updated: false) leaves the
    # tree identical, so it does not stale evidence taken before it.
    base_syncs = summary.get("base_syncs", [])
    if not base_syncs:
        missing.append("base sync before final review, checks and validation")
    else:
        if reviews and not any(
            sync["seq"] < reviews[-1]["seq"] for sync in base_syncs
        ):
            missing.append("base sync before the final review")
        updated_syncs = [sync["seq"] for sync in base_syncs if sync.get("updated")]
        if updated_syncs:
            stale_seq = max(updated_syncs)
            if reviews and reviews[-1]["seq"] < stale_seq:
                missing.append("review session after the base sync")
            final_checks = [
                check
                for check in summary["checks"]
                if check.get("seq", -1) > stale_seq
                and check.get("phase") in (None, "implement")
                and check.get("passed") is True
            ]
            if not final_checks:
                missing.append("passing check after the base sync")
            validation_seqs = [
                check["seq"]
                for check in summary["checks"]
                if check.get("phase") == "validate" and "seq" in check
            ]
            validation_seqs += [
                item["seq"]
                for item in summary["operator_validations"]
                if "seq" in item
            ]
            validation_seqs += [
                run["first_seq"]
                for run in runs
                if run.get("phase") == "validate" and "first_seq" in run
            ]
            if validation_seqs and max(validation_seqs) < stale_seq:
                missing.append("validation evidence after the base sync")

    # Every phase the task went through has its sessions.
    phases_dispatched = {item["phase"] for item in dispatches}
    for phase, label in (("implement", "implementer"), ("review", "critic")):
        if phase not in phases_dispatched:
            missing.append(f"{label} ({phase}) session with a run record")
    validate_checks = any(
        check.get("phase") == "validate" for check in summary["checks"]
    )
    operator_validations = summary["operator_validations"]
    for index, validation in enumerate(operator_validations, 1):
        if validation.get("role") != "operator":
            missing.append(f"operator validation {index} role `operator`")
        if not validation.get("command"):
            missing.append(f"operator validation {index} command")
        if not isinstance(validation.get("exit"), int) or isinstance(
            validation.get("exit"), bool
        ):
            missing.append(f"operator validation {index} exit status")
        head = validation.get("head")
        if not isinstance(head, str) or not SHA_RE.fullmatch(head):
            missing.append(f"operator validation {index} head SHA")
    validated = validate_checks
    if validated and "validate" not in phases_dispatched:
        missing.append("validate session (validate checks are recorded)")
    if "validate" in phases_dispatched and not (
        validated or operator_validations
    ):
        missing.append(
            "validate check or operator-validation record "
            "(a validate session is recorded)"
        )

    # The final implement turn is followed by an approving review: the last
    # review session is dispatched after the last implement run record and its
    # verdict is APPROVE; at publication it reviewed the reviewed head.
    implement_records = [
        run["last_seq"] for run in runs if run.get("phase") == "implement"
    ]
    if implement_records and reviews:
        last_review = reviews[-1]
        if last_review["seq"] < max(implement_records):
            missing.append(
                "review session after the final implement run record"
            )
        elif verdict_of(last_review) != "APPROVE":
            missing.append(
                f"APPROVE verdict from the last review session "
                f"{last_review['session']} (got {verdict_of(last_review)})"
            )
        publication = summary["publish"]
        run = run_by_session.get(last_review["session"])
        if publication and run and verdict_of(last_review) == "APPROVE":
            match = REPO_HEAD_RE.search(run.get("repo") or "")
            if not match or match.group(1).lower() != publication.get("reviewed_head"):
                missing.append(
                    "approving review run record's `repo:` head equals the "
                    "publication's reviewed head"
                )

    # Escalation events and the run records' `escalations` fields agree both
    # ways; each escalation has a known trigger, its target has an implement
    # session dispatched after it, second-fix-cycle has evidence of two
    # earlier fix-cycle triggers, and quota-fallback has an implement session
    # of its --from agent dispatched before it whose run record is BLOCKED
    # with cause quota-exhausted. hard-at-intake needs no earlier evidence.
    events_set = set()
    for index, escalation in enumerate(summary["escalations"], 1):
        label = f"escalation {index} ({escalation['from']} -> {escalation['to']})"
        trigger = escalation.get("trigger")
        if not trigger:
            missing.append(f"escalation {index} trigger")
        elif trigger not in ESCALATION_TRIGGERS:
            missing.append(
                f"{label}: trigger {trigger!r} is not one of "
                + ", ".join(ESCALATION_TRIGGERS)
            )
        key = (escalation["from"], escalation["to"], trigger)
        events_set.add(key)
        target = [
            item
            for item in dispatches
            if item["agent"] == escalation["to"] and item["phase"] == "implement"
        ]
        if not any(item["seq"] > escalation["seq"] for item in target):
            missing.append(
                f"{label}: no implement session for {escalation['to']} "
                "dispatched after it"
            )
        if not any(
            key in entries
            for run, entries in zip(runs, run_escalations)
            if agent_name(run.get("agent")) == escalation["to"]
        ):
            missing.append(
                f"escalation {index} ({escalation['from']} -> {escalation['to']}: "
                f"{trigger}) is not in a {escalation['to']} "
                "run record's escalations field"
            )
        if trigger == "second-fix-cycle":
            before = escalation["seq"]
            blocking_reviews = [
                item
                for item in reviews
                if item["seq"] < before and verdict_of(item) == "REQUEST_CHANGES"
            ]
            failed_heads = {
                check.get("head")
                for check in summary["checks"]
                if check["seq"] < before
                and check.get("phase") in (None, "implement")
                and check.get("exit") is not None
                and check.get("passed") is False
            }
            if len(blocking_reviews) + len(failed_heads) < 2:
                missing.append(
                    f"{label}: second-fix-cycle needs two fix-cycle triggers "
                    "before it (REQUEST_CHANGES review sessions, or failed "
                    "implement checks at distinct --head values)"
                )
        elif trigger == "quota-fallback":
            failed = [
                item
                for item in dispatches
                if item["agent"] == escalation["from"]
                and item["phase"] == "implement"
                and item["seq"] < escalation["seq"]
                and (run_by_session.get(item["session"]) or {}).get("cause")
                == "quota-exhausted"
            ]
            if not failed:
                missing.append(
                    f"{label}: quota-fallback needs an implement session of "
                    f"{escalation['from']} dispatched before it with a BLOCKED "
                    "run record of cause quota-exhausted"
                )
    for index, entries in enumerate(run_escalations, 1):
        for entry in entries:
            if entry not in events_set:
                missing.append(
                    f"run {index} lists escalation {entry[0]} -> {entry[1]}: "
                    f"{entry[2]} with no escalation record"
                )

    head = summary["head"]
    if not head or not head.get("sha") or not head.get("tree"):
        missing.append("final head SHA and tree")

    publication = summary["publish"]
    if not publication:
        missing.append("publication (PR URL, published head, tree match)")
    else:
        for key in (
            "pr",
            "published_head",
            "published_tree",
            "reviewed_head",
            "reviewed_tree",
        ):
            if not publication.get(key):
                missing.append(f"publication {key}")
        if publication.get("tree_match") is not True:
            missing.append("publication tree match (published tree equals reviewed tree)")
        if (
            head
            and publication.get("reviewed_tree")
            and publication["reviewed_tree"] != head.get("tree")
        ):
            missing.append("reviewed tree does not match recorded final head tree")
        if not summary["usage"]:
            missing.append("conductor usage event (task_state.py usage at publish)")

    seen = set()
    unique = []
    for item in missing:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def cmd_init(args):
    directory = task_dir(args.root, args.repo, args.task)
    if (directory / "events.jsonl").exists():
        raise StateError(f"task already initialized: {directory}")
    if bool(args.base_branch) != bool(args.base_sha):
        raise StateError("--base-branch and --base-sha go together")
    base_sha = None
    if args.base_sha:
        base_sha = check_sha(args.base_sha, "--base-sha", full=False)
    directory.mkdir(parents=True, exist_ok=True)
    append_event(directory, {"event": "init", "repo": args.repo, "task": args.task})
    if base_sha:
        append_event(
            directory,
            {"event": "base", "branch": args.base_branch, "sha": base_sha},
        )
    return 0


def cmd_base(args):
    directory = task_dir(args.root, args.repo, args.task)
    events = read_events(directory)
    if any(event["event"] == "base" for event in events):
        raise StateError("base is already recorded for this task")
    sha = check_sha(args.sha, "--sha", full=False)
    if not args.branch.strip():
        raise StateError("--branch must not be empty")
    append_event(directory, {"event": "base", "branch": args.branch, "sha": sha})
    return 0


def cmd_freeze_issue(args):
    directory = task_dir(args.root, args.repo, args.task)
    events = read_events(directory)
    if args.input == "-":
        content = sys.stdin.buffer.read()
    else:
        content = Path(args.input).read_bytes()
    if not content:
        raise StateError("frozen issue input is empty")
    digest = hashlib.sha256(content).hexdigest()
    comments = list(dict.fromkeys(args.comment or []))
    previous = [event for event in events if event["event"] == "issue"]
    if previous:
        last = previous[-1]
        if (
            last.get("sha256") == digest
            and last.get("comments") == comments
            and last.get("source") == args.source
        ):
            print(
                json.dumps(
                    {
                        "file": str(directory / "issue.md"),
                        "sha256": digest,
                        "source": args.source,
                        "comments": comments,
                    }
                )
            )
            return 0
        raise StateError(
            f"issue is already frozen (sha256 {last.get('sha256')}); "
            "refusing to change frozen text"
        )
    (directory / "issue.md").write_bytes(content)
    append_event(
        directory,
        {
            "event": "issue",
            "file": "issue.md",
            "sha256": digest,
            "source": args.source,
            "comments": comments,
        },
    )
    print(
        json.dumps(
            {
                "file": str(directory / "issue.md"),
                "sha256": digest,
                "source": args.source,
                "comments": comments,
            }
        )
    )
    return 0


def cmd_inputs(args):
    directory = task_dir(args.root, args.repo, args.task)
    events = read_events(directory)
    issues = [event for event in events if event["event"] == "issue"]
    if not issues:
        raise StateError("freeze the issue before copying it for workers")
    content = (directory / issues[-1].get("file", "issue.md")).read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if digest != issues[-1].get("sha256"):
        raise StateError("frozen issue.md no longer matches its recorded sha256")
    destination = Path(args.dir).resolve() / "issue.md"
    if destination.exists():
        if destination.read_bytes() != content:
            raise StateError(f"{destination} exists with different content")
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
    if not any(
        event["event"] == "inputs" and event.get("file") == str(destination)
        for event in events
    ):
        append_event(
            directory,
            {"event": "inputs", "file": str(destination), "sha256": digest},
        )
    print(json.dumps({"file": str(destination), "sha256": digest}))
    return 0


def cmd_intake(args):
    """Initialize a task, freeze its issue text and copy it for workers."""
    directory = task_dir(args.root, args.repo, args.task)
    if (directory / "events.jsonl").exists():
        raise StateError(f"task already initialized: {directory}")
    if args.input == "-":
        content = sys.stdin.buffer.read()
    else:
        content = Path(args.input).read_bytes()
    if not content:
        raise StateError("frozen issue input is empty")
    if not args.dir.strip():
        raise StateError("--dir must not be empty")
    digest = hashlib.sha256(content).hexdigest()
    comments = list(dict.fromkeys(args.comment or []))
    destination = Path(args.dir).resolve() / "issue.md"
    if destination.exists() and destination.read_bytes() != content:
        raise StateError(f"{destination} exists with different content")
    directory.mkdir(parents=True, exist_ok=True)
    append_event(directory, {"event": "init", "repo": args.repo, "task": args.task})
    (directory / "issue.md").write_bytes(content)
    append_event(
        directory,
        {
            "event": "issue",
            "file": "issue.md",
            "sha256": digest,
            "source": args.source,
            "comments": comments,
        },
    )
    if not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
    append_event(
        directory,
        {"event": "inputs", "file": str(destination), "sha256": digest},
    )
    print(
        json.dumps(
            {
                "task_dir": str(directory),
                "file": str(directory / "issue.md"),
                "sha256": digest,
                "source": args.source,
                "comments": comments,
                "inputs": {"file": str(destination), "sha256": digest},
            }
        )
    )
    return 0


def cmd_procedures(args):
    directory = task_dir(args.root, args.repo, args.task)
    read_events(directory)
    if not args.procedure:
        raise StateError("give at least one --procedure <phase>=<path>")
    entries = []
    seen = set()
    for item in args.procedure:
        if "=" not in item:
            raise StateError(f"--procedure needs <phase>=<path>, got {item!r}")
        phase, path = (part.strip() for part in item.split("=", 1))
        if phase not in PHASES:
            raise StateError(f"--procedure phase must be one of {', '.join(PHASES)}")
        if not path:
            raise StateError("--procedure path must not be empty")
        if phase in seen:
            raise StateError(f"duplicate --procedure for phase {phase!r}")
        seen.add(phase)
        entries.append((phase, path))
    repo_commit = check_sha(args.repo_commit, "--repo-commit", full=False)
    for phase, path in entries:
        append_event(
            directory,
            {
                "event": "procedure",
                "phase": phase,
                "path": path,
                "repo_commit": repo_commit,
            },
        )
    print(
        json.dumps(
            {
                phase: {"path": path, "repo_commit": repo_commit}
                for phase, path in entries
            }
        )
    )
    return 0


def cmd_procedure(args):
    directory = task_dir(args.root, args.repo, args.task)
    read_events(directory)
    if args.phase not in PHASES:
        raise StateError(f"--phase must be one of {', '.join(PHASES)}")
    if not args.path.strip():
        raise StateError("--path must not be empty")
    repo_commit = check_sha(args.repo_commit, "--repo-commit", full=False)
    append_event(
        directory,
        {
            "event": "procedure",
            "phase": args.phase,
            "path": args.path,
            "repo_commit": repo_commit,
        },
    )
    return 0


def cmd_risk(args):
    directory = task_dir(args.root, args.repo, args.task)
    read_events(directory)
    base = check_sha(args.base, "--base", full=False)
    snapshot = check_sha(args.snapshot, "--snapshot", full=False)
    if args.input == "-":
        text = sys.stdin.read()
    else:
        text = Path(args.input).read_text(encoding="utf-8")
    if not text.strip():
        raise StateError("risk input is empty")
    try:
        result = json.loads(text)
    except json.JSONDecodeError as error:
        raise StateError(f"risk input is not valid JSON: {error}")
    if not isinstance(result, dict):
        raise StateError("risk input must be a JSON object")
    level = result.get("level")
    if level not in ("standard", "high"):
        raise StateError("risk level must be `standard` or `high`")
    backup = result.get("backup")
    if not isinstance(backup, bool):
        raise StateError("risk backup must be true or false")
    rules = result.get("rules", [])
    if not isinstance(rules, list) or not all(
        isinstance(rule, str) for rule in rules
    ):
        raise StateError("risk rules must be a list of strings")
    matched = result.get("matched", [])
    if not isinstance(matched, list) or not all(
        isinstance(item, dict) for item in matched
    ):
        raise StateError("risk matched must be a list of objects")
    stored = {
        "base": base,
        "snapshot": snapshot,
        "level": level,
        "backup": backup,
        "rules": rules,
        "matched": matched,
    }
    append_event(directory, {"event": "risk", **stored})
    print(json.dumps(stored, indent=2))
    return 0


def cmd_check(args):
    directory = task_dir(args.root, args.repo, args.task)
    events = read_events(directory)
    if not args.command.strip():
        raise StateError("--command must not be empty")
    event = {"event": "check", "command": args.command}
    if args.deferred is not None:
        if args.expect is not None:
            raise StateError("--expect cannot be used with --deferred")
        if not args.deferred.strip():
            raise StateError("--deferred needs a reason")
        event["deferred"] = args.deferred.strip()
        event["passed"] = False
    else:
        expected = 0 if args.expect is None else args.expect
        event["exit"] = args.exit
        event["expected"] = expected
        event["passed"] = args.exit == expected
    if args.timeout is not None:
        if args.timeout < 0:
            raise StateError("--timeout must be non-negative")
        event["timeout"] = args.timeout
    if args.head:
        event["head"] = check_sha(args.head, "--head", full=False)
    if args.session is not None:
        if not SESSION_RE.fullmatch(args.session):
            raise StateError(f"--session must be one word, got {args.session!r}")
        dispatch = dispatch_for_session(events, args.session)
        if dispatch is None:
            raise StateError(
                f"session {args.session} has no dispatch record; "
                "--session must name a dispatched session"
            )
        if args.agent is not None and args.agent != dispatch["agent"]:
            raise StateError(
                f"--agent {args.agent!r} does not match the dispatched agent "
                f"{dispatch['agent']!r} for session {args.session}"
            )
        if args.phase is not None and args.phase != dispatch["phase"]:
            raise StateError(
                f"--phase {args.phase!r} does not match the dispatched phase "
                f"{dispatch['phase']!r} for session {args.session}"
            )
        event["session"] = dispatch["session"]
        event["agent"] = dispatch["agent"]
        event["phase"] = dispatch["phase"]
    else:
        if args.phase is not None:
            if args.phase not in PHASES:
                raise StateError(f"--phase must be one of {', '.join(PHASES)}")
            event["phase"] = args.phase
        if args.agent is not None:
            if not has_dispatched_agent(events, args.agent):
                raise StateError(
                    f"--agent {args.agent!r} is not the agent of a dispatched session"
                )
            event["agent"] = args.agent
    append_event(directory, event)
    return 0


def cmd_operator_validation(args):
    directory = task_dir(args.root, args.repo, args.task)
    read_events(directory)
    if not args.command.strip():
        raise StateError("--command must not be empty")
    head = check_sha(args.head, "--head", full=False)
    event = {
        "event": "operator-validation",
        "role": "operator",
        "command": args.command,
        "exit": args.exit,
        "head": head,
    }
    if args.note is not None:
        note = args.note.strip()
        if not note:
            raise StateError("--note must not be empty")
        event["note"] = note
    append_event(directory, event)
    return 0


def make_dispatch(session, agent, phase, title):
    for value, label in ((session, "--session"), (agent, "--agent")):
        if not SESSION_RE.fullmatch(value or ""):
            raise StateError(f"{label} must be one word, got {value!r}")
    if phase not in RUN_PHASES:
        raise StateError(f"--phase must be one of {', '.join(RUN_PHASES)}")
    if not (title or "").strip():
        raise StateError("--title must not be empty")
    return {
        "event": "dispatch",
        "session": session,
        "agent": agent,
        "phase": phase,
        "title": title,
    }


def existing_dispatch(events, record):
    """Return the matching dispatch event, or None; refuse a conflicting one."""
    for event in events:
        if event["event"] == "dispatch" and event["session"] == record["session"]:
            if all(event.get(key) == record[key] for key in record):
                return event
            raise StateError(
                f"session {record['session']} is already dispatched as "
                f"{event['agent']} {event['phase']} {event['title']!r}"
            )
    return None


def cmd_dispatch(args):
    directory = task_dir(args.root, args.repo, args.task)
    events = read_events(directory)
    record = make_dispatch(args.session, args.agent, args.phase, args.title)
    escalation = None
    values = (args.escalate_from, args.escalate_to, args.trigger)
    if any(value is not None for value in values):
        if not all(value is not None for value in values):
            raise StateError(
                "--escalate-from, --escalate-to and --trigger go together"
            )
        if not args.escalate_from.strip() or not args.escalate_to.strip():
            raise StateError("--escalate-from and --escalate-to must not be empty")
        if args.trigger not in ESCALATION_TRIGGERS:
            raise StateError(
                "--trigger must be one of " + ", ".join(ESCALATION_TRIGGERS)
            )
        escalation = (args.escalate_from, args.escalate_to, args.trigger)
    existing = existing_dispatch(events, record)
    if existing is not None:
        if escalation is not None and not any(
            event["event"] == "escalation"
            and (
                event["from"],
                event["to"],
                event["trigger"],
            )
            == escalation
            for event in events
        ):
            raise StateError(
                f"session {record['session']} is already dispatched; "
                "cannot record an escalation after it"
            )
        return 0
    if escalation is not None:
        append_event(
            directory,
            {
                "event": "escalation",
                "from": escalation[0],
                "to": escalation[1],
                "trigger": escalation[2],
            },
        )
    append_event(directory, record)
    return 0


def parse_run_request(args):
    if bool(args.input) == bool(args.field):
        raise StateError("give exactly one of --input or --field")
    if args.input:
        if args.input == "-":
            text = sys.stdin.read()
        else:
            text = Path(args.input).read_text(encoding="utf-8")
        fields = parse_run_text(text)
    else:
        fields = parse_run_fields(args.field)
    if parse_escalations(fields["escalations"]) is None:
        raise StateError(
            "run record `escalations` must be `none` or "
            "`<from> -> <to>: <trigger>; ...`"
        )
    return fields


def resolve_run(args, events, fields, dispatch=None):
    if args.import_checks and not args.from_report:
        raise StateError("--import-checks requires --from-report")
    if args.head is not None and not args.import_checks:
        raise StateError("--head goes with --import-checks and --from-report")
    report = None
    if args.from_report:
        report_path = Path(args.from_report)
        if not report_path.is_file():
            raise StateError(f"report file not found: {args.from_report}")
        try:
            report_text = report_path.read_text(encoding="utf-8")
        except UnicodeDecodeError as error:
            raise StateError(f"report file is not valid UTF-8: {error}")
        report = parse_report_text(report_text)
        if args.verdict is not None and args.verdict != report["verdict"]:
            raise StateError(
                f"--verdict {args.verdict!r} does not match the report's "
                f"verdict {report['verdict']!r}"
            )
        verdict = report["verdict"]
    else:
        if args.verdict is None:
            raise StateError("--verdict is required unless --from-report is given")
        verdict = args.verdict
    session = session_id(fields["session"])
    if dispatch is None:
        dispatch = dispatch_for_session(events, session)
    if dispatch is None:
        raise StateError(
            f"session {session} has no dispatch record; run `dispatch` right "
            "after sys_session_create"
        )
    if dispatch["session"] != session:
        raise StateError(
            f"run record session {session} does not match its dispatch record"
        )
    if agent_name(fields["agent"]) != dispatch["agent"]:
        raise StateError(
            f"run record agent {agent_name(fields['agent'])!r} does not match "
            f"the dispatched agent {dispatch['agent']!r}"
        )
    allowed = VERDICTS[dispatch["phase"]]
    if report is not None:
        check_report_matches_run(report, fields, dispatch["phase"])
    if verdict not in allowed:
        raise StateError(
            f"--verdict for a {dispatch['phase']} session must be one of "
            + ", ".join(allowed)
        )
    cause = getattr(args, "cause", None)
    if cause is not None:
        if cause not in RUN_CAUSES:
            raise StateError(
                "--cause must be one of " + ", ".join(RUN_CAUSES)
            )
        if verdict != "BLOCKED":
            raise StateError("--cause requires a BLOCKED verdict")
    head = check_sha(args.head, "--head", full=False) if args.head is not None else None
    check_events = []
    if args.import_checks:
        for check in report["checks"]:
            event = {
                "event": "check",
                "command": check["command"],
                "session": dispatch["session"],
                "agent": dispatch["agent"],
                "phase": dispatch["phase"],
            }
            if "deferred" in check:
                event["deferred"] = check["deferred"]
                event["passed"] = False
            else:
                event["exit"] = check["exit"]
                event["expected"] = check["expected"]
                event["passed"] = check["exit"] == check["expected"]
            if head:
                event["head"] = head
            check_events.append(event)
    return dispatch, report, verdict, cause, head, check_events


def append_run(directory, fields, dispatch, verdict, check_events, cause=None):
    append_event(
        directory,
        {
            "event": "run",
            "phase": dispatch["phase"],
            "verdict": verdict,
            "cause": cause,
            "fields": fields,
        },
    )
    for event in check_events:
        append_event(directory, event)


def cmd_record_turn(args):
    """Record a reported turn's dispatch, run and imported checks in one call."""
    directory = task_dir(args.root, args.repo, args.task)
    events = read_events(directory)
    args.import_checks = True
    fields = parse_run_request(args)
    run_session = session_id(fields["session"])
    if not run_session:
        raise StateError("run record session is empty")
    if args.session is not None and args.session != run_session:
        raise StateError(
            f"run record session {run_session} does not match --session "
            f"{args.session}"
        )
    session = run_session
    dispatch = dispatch_for_session(events, session)
    if dispatch is not None:
        if args.agent is not None and args.agent != dispatch["agent"]:
            raise StateError(
                f"--agent {args.agent!r} does not match the dispatched agent "
                f"{dispatch['agent']!r} for session {session}"
            )
        if args.phase is not None and args.phase != dispatch["phase"]:
            raise StateError(
                f"--phase {args.phase!r} does not match the dispatched phase "
                f"{dispatch['phase']!r} for session {session}"
            )
        if args.title is not None and args.title != dispatch["title"]:
            raise StateError(
                f"--title {args.title!r} does not match the dispatched title "
                f"{dispatch['title']!r} for session {session}"
            )
    else:
        missing = [
            label
            for value, label in (
                (args.agent, "--agent"),
                (args.phase, "--phase"),
                (args.title, "--title"),
            )
            if value is None
        ]
        if missing:
            raise StateError(
                f"session {session} has no dispatch record; pass "
                + ", ".join(missing)
            )
        dispatch = make_dispatch(session, args.agent, args.phase, args.title)
    dispatch, report, verdict, cause, head, check_events = resolve_run(
        args, events, fields, dispatch
    )
    if existing_dispatch(events, dispatch) is None:
        append_event(directory, dispatch)
    append_run(directory, fields, dispatch, verdict, check_events, cause)
    return 0


def cmd_run(args):
    directory = task_dir(args.root, args.repo, args.task)
    events = read_events(directory)
    fields = parse_run_request(args)
    dispatch, report, verdict, cause, head, check_events = resolve_run(
        args, events, fields
    )
    append_run(directory, fields, dispatch, verdict, check_events, cause)
    return 0


def cmd_close(args):
    directory = task_dir(args.root, args.repo, args.task)
    events = read_events(directory)
    session = args.session
    if not SESSION_RE.fullmatch(session or ""):
        raise StateError(f"--session must be one word, got {session!r}")
    if dispatch_for_session(events, session) is None:
        raise StateError(
            f"session {session} has no dispatch record; "
            "--session must name a dispatched session"
        )
    summary = replay(events, args.repo, args.task)
    if not any(
        session_id(run.get("session")) == session for run in summary["runs"]
    ):
        raise StateError(f"session {session} has no run record to close")
    closed = validate_closed(args.closed.strip(), "--closed")
    append_event(
        directory,
        {"event": "close", "session": session, "closed": closed},
    )
    return 0


def cmd_escalation(args):
    directory = task_dir(args.root, args.repo, args.task)
    read_events(directory)
    if not args.from_ or not args.to:
        raise StateError("--from and --to must not be empty")
    append_event(
        directory,
        {
            "event": "escalation",
            "from": args.from_,
            "to": args.to,
            "trigger": args.trigger,
        },
    )
    return 0


def cmd_hooks(args):
    directory = task_dir(args.root, args.repo, args.task)
    read_events(directory)
    if args.step not in HOOK_STEPS:
        raise StateError(f"--step must be one of {', '.join(HOOK_STEPS)}")
    worktree = args.worktree.strip()
    if not worktree:
        raise StateError("--worktree must not be empty")
    if args.unchanged == bool(args.changed):
        raise StateError("give exactly one of --unchanged or --changed <path>")
    changed = []
    for path in args.changed:
        path = path.strip()
        if not path:
            raise StateError("--changed needs a non-empty hook path")
        if path not in changed:
            changed.append(path)
    append_event(
        directory,
        {
            "event": "hooks",
            "step": args.step,
            "worktree": worktree,
            "outcome": "changed" if changed else "unchanged",
            "changed": changed,
        },
    )
    return 0


def cmd_head(args):
    directory = task_dir(args.root, args.repo, args.task)
    read_events(directory)
    sha = check_sha(args.sha, "--sha")
    tree = check_sha(args.tree, "--tree")
    append_event(directory, {"event": "head", "sha": sha, "tree": tree})
    return 0


def cmd_publish(args):
    directory = task_dir(args.root, args.repo, args.task)
    read_events(directory)
    if not args.pr.strip():
        raise StateError("--pr must not be empty")
    published_head = check_sha(args.published_head, "--published-head")
    published_tree = check_sha(args.published_tree, "--published-tree")
    reviewed_head = check_sha(args.reviewed_head, "--reviewed-head")
    reviewed_tree = check_sha(args.reviewed_tree, "--reviewed-tree")
    tree_match = published_tree == reviewed_tree
    append_event(
        directory,
        {
            "event": "publish",
            "pr": args.pr,
            "published_head": published_head,
            "published_tree": published_tree,
            "reviewed_head": reviewed_head,
            "reviewed_tree": reviewed_tree,
            "tree_match": tree_match,
        },
    )
    print(
        json.dumps(
            {
                "pr": args.pr,
                "published_head": published_head,
                "published_tree": published_tree,
                "reviewed_head": reviewed_head,
                "reviewed_tree": reviewed_tree,
                "tree_match": tree_match,
            }
        )
    )
    return 0 if tree_match else 1


def cmd_usage(args):
    directory = task_dir(args.root, args.repo, args.task)
    events = read_events(directory)
    if args.input == "-":
        text = sys.stdin.read()
    else:
        text = Path(args.input).read_text(encoding="utf-8")
    if not text.strip():
        raise StateError("usage input is empty")
    parsed_session, total, by_model = parse_usage_input(text)
    session = args.session if args.session is not None else parsed_session
    if not session:
        raise StateError(
            "usage needs the conductor session id: pass --session or input "
            "with session_id"
        )
    if not SESSION_RE.fullmatch(session):
        raise StateError(f"usage session id must be one word, got {session!r}")
    cumulative = {"total": total, "by_model": by_model}
    notes = []
    found = session_baseline(directory.parent, session, cumulative, notes)
    if found:
        baseline_task, baseline_event = found
        segment = usage_difference(cumulative, baseline_event["cumulative"], notes)
        baseline = {
            "task": baseline_task,
            "at": baseline_event.get("at"),
            "tokens": baseline_event["cumulative"]["total"]["tokens"],
        }
    else:
        segment = usage_difference(cumulative, None, notes)
        baseline = None
    segments = [
        event["segment"]
        for event in events
        if event.get("event") == "usage"
        and isinstance(event.get("segment"), dict)
        and usage_snapshot_ok(event["segment"])
    ]
    task_usage = usage_sum(segments + [segment])
    summary = replay(events, args.repo, args.task)
    worker_usage = [run.get("usage") for run in summary["runs"]]
    split_models, notes = split_worker_usage(
        task_usage["by_model"], worker_usage, notes
    )
    event = {
        "event": "usage",
        "session": session,
        "cumulative": cumulative,
        "baseline": baseline,
        "segment": segment,
        "total": task_usage["total"],
        "by_model": split_models,
        "notes": notes,
    }
    append_event(directory, event)
    print(
        json.dumps(
            {
                "session": session,
                "baseline": baseline,
                "total": task_usage["total"],
                "by_model": split_models,
                "notes": notes,
            }
        )
    )
    return 0


def cmd_show(args):
    directory, summary = summarize(args)
    shown = {"state_dir": str(directory)}
    shown.update(summary)
    print(json.dumps(shown, indent=2))
    return 0


def cmd_missing(args):
    directory, summary = summarize(args)
    missing = missing_fields(directory, summary)
    report = {
        "repo": args.repo,
        "task": args.task,
        "reached_pr": summary["publish"] is not None,
        "complete": not missing,
        "missing": missing,
    }
    print(json.dumps(report, indent=2))
    return 0 if not missing else 1


def task_parser(sub, name, help_text):
    parser = sub.add_parser(name, help=help_text)
    parser.add_argument(
        "--root",
        default=str(DEFAULT_ROOT),
        help=f"task state root (default: {DEFAULT_ROOT})",
    )
    parser.add_argument("--repo", required=True, help="OWNER/NAME")
    parser.add_argument("--task", required=True, help="task name")
    return parser


def build_parser():
    parser = argparse.ArgumentParser(
        description="Record and inspect issue-pipeline task state."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = task_parser(sub, "init", "initialize one task")
    p.add_argument("--base-branch")
    p.add_argument("--base-sha")
    p.set_defaults(handler=cmd_init)

    p = task_parser(
        sub, "intake", "initialize a task, freeze its issue and copy it for workers"
    )
    p.add_argument("--input", required=True, help="file, or - for stdin")
    p.add_argument("--source", help="issue URL or source")
    p.add_argument("--comment", action="append", default=[], help="included comment id")
    p.add_argument(
        "--dir",
        required=True,
        help="directory for the worker copy, e.g. <checkout>/.worktrees/<task>.inputs",
    )
    p.set_defaults(handler=cmd_intake)

    p = task_parser(sub, "base", "record the base branch and SHA")
    p.add_argument("--branch", required=True)
    p.add_argument("--sha", required=True)
    p.set_defaults(handler=cmd_base)

    p = task_parser(sub, "freeze-issue", "freeze issue text and included comments")
    p.add_argument("--input", required=True, help="file, or - for stdin")
    p.add_argument("--source", help="issue URL or source")
    p.add_argument("--comment", action="append", default=[], help="included comment id")
    p.set_defaults(handler=cmd_freeze_issue)

    p = task_parser(sub, "inputs", "copy the frozen issue where workers can read it")
    p.add_argument(
        "--dir",
        required=True,
        help="directory for the worker copy, e.g. <checkout>/.worktrees/<task>.inputs",
    )
    p.set_defaults(handler=cmd_inputs)

    p = task_parser(sub, "procedure", "record a resolved phase procedure")
    p.add_argument("--phase", required=True)
    p.add_argument("--path", required=True)
    p.add_argument("--repo-commit", required=True)
    p.set_defaults(handler=cmd_procedure)

    p = task_parser(sub, "procedures", "record every resolved phase procedure")
    p.add_argument(
        "--procedure",
        action="append",
        default=[],
        metavar="PHASE=PATH",
        help="a phase procedure to record (repeat for each phase)",
    )
    p.add_argument("--repo-commit", required=True)
    p.set_defaults(handler=cmd_procedures)

    p = task_parser(
        sub, "risk", "record a risk-route result for a base and snapshot"
    )
    p.add_argument("--base", required=True, help="base commit SHA")
    p.add_argument("--snapshot", required=True, help="snapshot commit SHA")
    p.add_argument(
        "--input",
        required=True,
        help="risk_route.py JSON, or - for stdin",
    )
    p.set_defaults(handler=cmd_risk)

    p = task_parser(sub, "check", "record a check command and exit status")
    p.add_argument("--command", required=True)
    result = p.add_mutually_exclusive_group(required=True)
    result.add_argument("--exit", type=int, help="the real exit status")
    result.add_argument("--deferred", metavar="REASON", help="a check not run")
    p.add_argument(
        "--expect",
        type=int,
        help="exit status at which the check passes (default: 0)",
    )
    p.add_argument("--phase")
    p.add_argument("--timeout", type=int)
    p.add_argument(
        "--session",
        help="dispatched conversation id; derives --agent and --phase",
    )
    p.add_argument("--agent", help="a dispatched agent name")
    p.add_argument("--head")
    p.set_defaults(handler=cmd_check)

    p = task_parser(
        sub, "operator-validation", "record a validation command the operator ran"
    )
    p.add_argument("--command", required=True)
    p.add_argument("--exit", type=int, required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--note")
    p.set_defaults(handler=cmd_operator_validation)

    p = task_parser(sub, "dispatch", "record a worker session right after creating it")
    p.add_argument("--session", required=True, help="the conversation id")
    p.add_argument("--agent", required=True, help="roster agent name, with any suffix")
    p.add_argument("--phase", required=True, choices=RUN_PHASES)
    p.add_argument("--title", required=True)
    p.add_argument(
        "--escalate-from",
        metavar="AGENT",
        help="record an escalation from AGENT before this dispatch",
    )
    p.add_argument(
        "--escalate-to",
        metavar="AGENT",
        help="record an escalation to AGENT before this dispatch",
    )
    p.add_argument(
        "--trigger",
        choices=ESCALATION_TRIGGERS,
        help="the escalation trigger (with --escalate-from and --escalate-to)",
    )
    p.set_defaults(handler=cmd_dispatch)

    p = task_parser(
        sub,
        "record-turn",
        "record a reported worker turn's dispatch, run record and checks",
    )
    p.add_argument(
        "--session",
        help="conversation id (default: the run block's session; with --agent, "
        "--phase and --title it records a missing dispatch)",
    )
    p.add_argument("--agent", help="agent name when recording a missing dispatch")
    p.add_argument("--phase", choices=RUN_PHASES, help="phase for a missing dispatch")
    p.add_argument("--title", help="title for a missing dispatch")
    p.add_argument(
        "--report",
        dest="from_report",
        required=True,
        metavar="PATH",
        help="worker's report file",
    )
    p.add_argument(
        "--head",
        help="snapshot head SHA for the report's imported checks",
    )
    p.add_argument("--input", help="file with an AGENT-KIT-RUN block, or - for stdin")
    p.add_argument("--field", action="append", default=[], help="KEY=VALUE run field")
    p.add_argument(
        "--verdict",
        help="must agree with the report's verdict when given",
    )
    p.add_argument(
        "--cause",
        choices=RUN_CAUSES,
        help="cause of a BLOCKED verdict (boot-failure or quota-exhausted)",
    )
    p.set_defaults(handler=cmd_record_turn)

    p = task_parser(sub, "run", "record one worker session's AGENT-KIT-RUN block")
    p.add_argument("--input", help="file with an AGENT-KIT-RUN block, or - for stdin")
    p.add_argument("--field", action="append", default=[], help="KEY=VALUE run field")
    p.add_argument(
        "--verdict",
        help="the verdict of the session's latest FACTORY-REPORT "
        "(taken from --from-report when given; if both, they must agree)",
    )
    p.add_argument(
        "--from-report",
        metavar="PATH",
        help="worker's report file; validate its FACTORY-REPORT and take its verdict",
    )
    p.add_argument(
        "--import-checks",
        action="store_true",
        help="append the report's checks: lines as check records for the session "
        "(--from-report)",
    )
    p.add_argument(
        "--head",
        help="snapshot head SHA for checks imported with --import-checks",
    )
    p.add_argument(
        "--cause",
        choices=RUN_CAUSES,
        help="cause of a BLOCKED verdict (boot-failure or quota-exhausted)",
    )
    p.set_defaults(handler=cmd_run)

    p = task_parser(
        sub, "close", "record a worker session's close outcome for its run record"
    )
    p.add_argument("--session", required=True, help="the conversation id")
    p.add_argument(
        "--closed",
        required=True,
        help="`yes (<reason>)` or `no (<reason>)`",
    )
    p.set_defaults(handler=cmd_close)

    p = task_parser(sub, "escalation", "record an escalation and its trigger")
    p.add_argument("--from", dest="from_", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--trigger", required=True, choices=ESCALATION_TRIGGERS)
    p.set_defaults(handler=cmd_escalation)

    p = task_parser(
        sub,
        "hooks",
        "record whether a warm-up or commit changed the shared git hooks",
    )
    p.add_argument("--step", required=True, choices=HOOK_STEPS)
    p.add_argument(
        "--worktree", required=True, help="the worktree the step ran in"
    )
    outcome = p.add_mutually_exclusive_group()
    outcome.add_argument(
        "--unchanged",
        action="store_true",
        help="the hooks hash listing was the same before and after",
    )
    outcome.add_argument(
        "--changed",
        action="append",
        default=[],
        metavar="PATH",
        help="a hook path whose hash changed (repeat for each)",
    )
    p.set_defaults(handler=cmd_hooks)

    p = task_parser(sub, "head", "record the final head SHA and its tree")
    p.add_argument("--sha", required=True)
    p.add_argument("--tree", required=True)
    p.set_defaults(handler=cmd_head)

    p = task_parser(sub, "usage", "record the conductor session usage at publish")
    p.add_argument(
        "--input",
        required=True,
        help="sys_session_get_info JSON or its usage object, or - for stdin",
    )
    p.add_argument(
        "--session",
        help="conductor conversation id (default: the input's session_id; "
        "one of them is required)",
    )
    p.set_defaults(handler=cmd_usage)

    p = task_parser(sub, "publish", "record the publication and tree comparison")
    p.add_argument("--pr", required=True)
    p.add_argument("--published-head", required=True)
    p.add_argument("--published-tree", required=True)
    p.add_argument("--reviewed-head", required=True)
    p.add_argument("--reviewed-tree", required=True)
    p.set_defaults(handler=cmd_publish)

    p = task_parser(sub, "show", "print the replayed task state as JSON")
    p.set_defaults(handler=cmd_show)

    p = task_parser(sub, "missing", "report missing Evaluability-required fields")
    p.set_defaults(handler=cmd_missing)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except StateError as error:
        print(error_text.error_line(error, prefix="task_state"), file=sys.stderr)
        return 2
    except OSError as error:
        print(error_text.error_line(error, prefix="task_state"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
