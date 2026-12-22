#!/usr/bin/env python3
"""Record and inspect issue-pipeline task state in an append-only log.

State lives outside the target repo and its worktree, under
<agent-kit>/state/tasks/<owner>/<repo>/<task>/ (owner and repo lowercased):

  events.jsonl   append-only events, one JSON object per line
  issue.md       frozen issue text and design-changing comments

Commands: init, base, freeze-issue, inputs, procedure, check, run,
escalation, head, publish, show, missing. See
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

KIT = Path(__file__).resolve().parent.parent
DEFAULT_ROOT = KIT / "state" / "tasks"

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TASK_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
FULL_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
RESOLVED_RE = re.compile(r"^\S+ \S+ effort \S+$")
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
)
PHASES = ("implement", "review", "validate", "publish")
RUN_PHASES = ("implement", "review", "validate")
ESCALATION_ENTRY_RE = re.compile(r"^(\S+)\s*->\s*(\S+)\s*:\s*(\S+)$")
ESCALATION_TRIGGERS = (
    "check-failing",
    "blocking-finding",
    "second-fix-cycle",
    "hard-at-intake",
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
        "runs": [],
        "escalations": [],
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
            item = {"at": event["at"]}
            for key in (
                "command",
                "exit",
                "deferred",
                "phase",
                "timeout",
                "agent",
                "head",
            ):
                if key in event:
                    item[key] = event[key]
            summary["checks"].append(item)
        elif kind == "run":
            fields = {key: event["fields"].get(key) for key in RUN_KEYS}
            fields["phase"] = event.get("phase")
            fields["recorded_at"] = event["at"]
            fields["first_seq"] = seq
            session = session_id(fields.get("session"))
            for index, earlier in enumerate(summary["runs"]):
                if session and session_id(earlier.get("session")) == session:
                    fields["updates"] = earlier.get("updates", 0) + 1
                    fields["first_seq"] = earlier["first_seq"]
                    summary["runs"][index] = fields
                    break
            else:
                summary["runs"].append(fields)
        elif kind == "inputs":
            summary["inputs"] = {"file": event["file"], "sha256": event["sha256"]}
        elif kind == "escalation":
            summary["escalations"].append(
                {
                    "seq": seq,
                    "at": event["at"],
                    "from": event["from"],
                    "to": event["to"],
                    "trigger": event["trigger"],
                }
            )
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


def validate_run_fields(fields):
    missing = [key for key in RUN_KEYS if not fields.get(key)]
    if missing:
        raise StateError("missing run record field(s): " + ", ".join(missing))
    if not RESOLVED_RE.fullmatch(fields["resolved"]):
        raise StateError(
            "run record `resolved` must be `<harness> <model> effort <effort>`"
        )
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
    if not runs:
        missing.append("worker run record with resolved harness, model and effort")
    run_escalations = []
    for index, run in enumerate(runs, 1):
        for key in RUN_KEYS:
            if not run.get(key):
                missing.append(f"run {index} field {key}")
        if not run.get("resolved") or not RESOLVED_RE.fullmatch(run["resolved"]):
            missing.append(f"run {index} resolved harness, model and effort")
        if run.get("phase") not in RUN_PHASES:
            missing.append(f"run {index} phase (implement, review or validate)")
        entries = parse_escalations(run.get("escalations"))
        if entries is None:
            missing.append(
                f"run {index} escalations field is not `none` or "
                "`<from> -> <to>: <trigger>; ...`"
            )
            entries = []
        run_escalations.append(entries)

    # Every phase the task went through has the run record of a worker session.
    phases_run = {run.get("phase") for run in runs}
    for phase, label in (("implement", "implementer"), ("review", "critic")):
        if phase not in phases_run:
            missing.append(f"{label} ({phase}) run record")
    validated = any(check.get("phase") == "validate" for check in summary["checks"])
    if validated and "validate" not in phases_run:
        missing.append("validate run record (validate checks are recorded)")
    if "validate" in phases_run and not validated:
        missing.append("validate check (a validate run is recorded)")

    # Escalation events and the run records' `escalations` fields agree both
    # ways, and each escalation's target ran an implement session after it.
    events_set = set()
    for index, escalation in enumerate(summary["escalations"], 1):
        if not escalation.get("trigger"):
            missing.append(f"escalation {index} trigger")
        key = (escalation["from"], escalation["to"], escalation["trigger"])
        events_set.add(key)
        target_runs = [
            (run, entries)
            for run, entries in zip(runs, run_escalations)
            if agent_name(run.get("agent")) == escalation["to"]
        ]
        if not any(
            run.get("phase") == "implement" and run["first_seq"] > escalation["seq"]
            for run, _ in target_runs
        ):
            missing.append(
                f"escalation {index} ({escalation['from']} -> {escalation['to']}): "
                f"no implement run record for {escalation['to']} after it"
            )
        if not any(key in entries for _, entries in target_runs):
            missing.append(
                f"escalation {index} ({escalation['from']} -> {escalation['to']}: "
                f"{escalation['trigger']}) is not in a {escalation['to']} "
                "run record's escalations field"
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


def cmd_check(args):
    directory = task_dir(args.root, args.repo, args.task)
    read_events(directory)
    if not args.command.strip():
        raise StateError("--command must not be empty")
    event = {"event": "check", "command": args.command}
    if args.deferred is not None:
        if not args.deferred.strip():
            raise StateError("--deferred needs a reason")
        event["deferred"] = args.deferred.strip()
    else:
        event["exit"] = args.exit
    if args.phase:
        if args.phase not in PHASES:
            raise StateError(f"--phase must be one of {', '.join(PHASES)}")
        event["phase"] = args.phase
    if args.timeout is not None:
        if args.timeout < 0:
            raise StateError("--timeout must be non-negative")
        event["timeout"] = args.timeout
    if args.agent:
        event["agent"] = args.agent
    if args.head:
        event["head"] = check_sha(args.head, "--head", full=False)
    append_event(directory, event)
    return 0


def cmd_run(args):
    directory = task_dir(args.root, args.repo, args.task)
    read_events(directory)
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
    append_event(directory, {"event": "run", "phase": args.phase, "fields": fields})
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

    p = task_parser(sub, "check", "record a check command and exit status")
    p.add_argument("--command", required=True)
    result = p.add_mutually_exclusive_group(required=True)
    result.add_argument("--exit", type=int, help="the real exit status")
    result.add_argument("--deferred", metavar="REASON", help="a check not run")
    p.add_argument("--phase")
    p.add_argument("--timeout", type=int)
    p.add_argument("--agent")
    p.add_argument("--head")
    p.set_defaults(handler=cmd_check)

    p = task_parser(sub, "run", "record one worker session's AGENT-KIT-RUN block")
    p.add_argument("--input", help="file with an AGENT-KIT-RUN block, or - for stdin")
    p.add_argument("--field", action="append", default=[], help="KEY=VALUE run field")
    p.add_argument(
        "--phase",
        required=True,
        choices=RUN_PHASES,
        help="the phase the worker session ran",
    )
    p.set_defaults(handler=cmd_run)

    p = task_parser(sub, "escalation", "record an escalation and its trigger")
    p.add_argument("--from", dest="from_", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--trigger", required=True, choices=ESCALATION_TRIGGERS)
    p.set_defaults(handler=cmd_escalation)

    p = task_parser(sub, "head", "record the final head SHA and its tree")
    p.add_argument("--sha", required=True)
    p.add_argument("--tree", required=True)
    p.set_defaults(handler=cmd_head)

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
        print(f"task_state: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"task_state: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
