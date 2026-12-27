#!/usr/bin/env python3
"""Record and inspect a factory batch in an append-only log.

State lives under <agent-kit>/state/batches/<owner>/<repo>/<batch>/:

  events.jsonl   append-only events, one JSON object per line

Commands: init, claim, stop, resume, publish, done, skip, takeover, pr-state,
evidence, ready, usage, slot-claim, slot-release, build-grant, show, missing.
See skills/factory/references/queue.md.
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_claim  # noqa: E402
import error_text  # noqa: E402
from task_state import (  # noqa: E402
    StateError as UsageStateError,
    parse_usage_input,
    split_worker_usage,
)

KIT = Path(__file__).resolve().parent.parent
DEFAULT_ROOT = KIT / "state" / "batches"

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BATCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
TASK_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
FULL_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
SESSION_RE = re.compile(r"^\S+$")
CONDITION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

STOPPED = ("awaiting_decision", "awaiting_manual", "blocked")
RESUMABLE = ("running", "published")
RESTORABLE = ("queued",) + RESUMABLE
STATUSES = (
    "queued",
    "running",
    "awaiting_decision",
    "awaiting_manual",
    "blocked",
    "published",
    "done",
    "skipped",
)
PR_STATES = ("open", "merged", "closed")
SLOTS = ("build", "validation")
DEFAULT_READY_CONDITIONS = ("ci", "generated", "affected")
BACKUP_VERIFICATION_LABEL = "backup-verification"
BACKUP_VERIFICATION_NOTE = (
    "after merge, confirm a dry-run restore or snapshot listing"
)


class BatchError(Exception):
    pass


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def batch_dir(root, repo, batch):
    if not REPO_RE.fullmatch(repo):
        raise BatchError(f"--repo must be <owner>/<name>, got {repo!r}")
    if any(part in (".", "..") for part in repo.split("/")):
        raise BatchError(f"bad --repo {repo!r}")
    if not BATCH_RE.fullmatch(batch):
        raise BatchError(f"bad --batch {batch!r}")
    owner, name = repo.lower().split("/")
    return Path(root) / owner / name / batch


def check_sha(value, label, full=True):
    pattern = FULL_SHA_RE if full else SHA_RE
    if not pattern.fullmatch(value):
        raise BatchError(f"{label} is not a valid commit SHA: {value!r}")
    return value.lower()


def check_session(value, label="--session"):
    if not isinstance(value, str) or not SESSION_RE.fullmatch(value):
        raise BatchError(f"{label} must be one word, got {value!r}")
    return value


def check_text(value, label):
    value = (value or "").strip()
    if not value:
        raise BatchError(f"{label} must not be empty")
    return value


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
        raise BatchError(f"batch not initialized: {directory}")
    events = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as error:
            raise BatchError(f"corrupt events.jsonl line {number}: {error}")
        if not isinstance(event, dict) or not isinstance(event.get("event"), str):
            raise BatchError(f"events.jsonl line {number} has no event name")
        events.append(event)
    return events


def replay(events, repo, batch):
    summary = {
        "repo": repo,
        "batch": batch,
        "cap": None,
        "child_cap": None,
        "pairs": [],
        "issue_order": [],
        "issues": {},
        "supervisor": None,
        "takeovers": [],
        "pr_states": [],
        "evidence": [],
        "usage": None,
        "slots": {"build": None, "validation": None},
        "slot_history": [],
        "build_grants": [],
        "events": [],
    }
    for seq, event in enumerate(events):
        kind = event["event"]
        summary["events"].append(kind)
        if kind == "init":
            summary["cap"] = event.get("cap")
            summary["child_cap"] = event.get("child_cap", 1)
            summary["pairs"] = [
                [int(pair[0]), int(pair[1])]
                for pair in event.get("pairs", [])
                if isinstance(pair, (list, tuple)) and len(pair) == 2
            ]
            summary["supervisor"] = event.get("supervisor")
            for number in event.get("issues", []):
                summary["issue_order"].append(number)
                summary["issues"][str(number)] = {
                    "number": number,
                    "status": "queued",
                    "claim": None,
                    "task": None,
                    "claimed_by": None,
                    "claimed_at": None,
                    "resume_condition": None,
                    "last_resume_condition": None,
                    "stopped_at": None,
                    "stopped_from": None,
                    "pr": None,
                    "published_head": None,
                    "published_at": None,
                    "done_note": None,
                    "done_at": None,
                    "skip_reason": None,
                    "skipped_at": None,
                }
        elif kind == "claim":
            rec = summary["issues"].get(str(event.get("issue")))
            if rec is not None:
                rec["status"] = "running"
                rec["claim"] = event.get("claim", f"issue:{event.get('issue')}")
                rec["task"] = event.get("task")
                rec["claimed_by"] = event.get("session")
                rec["claimed_at"] = event["at"]
                rec["resume_condition"] = None
        elif kind == "stop":
            rec = summary["issues"].get(str(event.get("issue")))
            if rec is not None:
                previous = rec["status"]
                rec["stopped_from"] = event.get(
                    "from", previous if previous in RESTORABLE else "running"
                )
                rec["status"] = event.get("status")
                rec["resume_condition"] = event.get("resume_condition")
                rec["stopped_at"] = event["at"]
        elif kind == "resume":
            rec = summary["issues"].get(str(event.get("issue")))
            if rec is not None:
                restored = event.get("status", rec.get("stopped_from"))
                rec["status"] = restored if restored in RESTORABLE else "running"
                rec["stopped_from"] = None
                rec["last_resume_condition"] = event.get("resume_condition")
                rec["resume_condition"] = None
                rec["resumed_at"] = event["at"]
        elif kind == "publish":
            rec = summary["issues"].get(str(event.get("issue")))
            if rec is not None:
                rec["status"] = "published"
                rec["pr"] = event.get("pr")
                rec["published_head"] = event.get("head")
                rec["published_at"] = event["at"]
        elif kind == "done":
            rec = summary["issues"].get(str(event.get("issue")))
            if rec is not None:
                rec["status"] = "done"
                rec["done_note"] = event.get("note")
                rec["done_at"] = event["at"]
        elif kind == "skip":
            rec = summary["issues"].get(str(event.get("issue")))
            if rec is not None:
                rec["status"] = "skipped"
                rec["skip_reason"] = event.get("reason")
                rec["skipped_at"] = event["at"]
        elif kind == "takeover":
            summary["supervisor"] = event.get("session")
            item = {
                "seq": seq,
                "at": event["at"],
                "session": event.get("session"),
                "from": event.get("from"),
            }
            if "note" in event:
                item["note"] = event["note"]
            summary["takeovers"].append(item)
        elif kind == "pr-state":
            item = {
                "seq": seq,
                "at": event["at"],
                "issue": event.get("issue"),
                "pr": event.get("pr"),
                "state": event.get("state"),
                "head": event.get("head"),
            }
            if "note" in event:
                item["note"] = event["note"]
            summary["pr_states"].append(item)
        elif kind == "evidence":
            item = {
                "seq": seq,
                "at": event["at"],
                "issue": event.get("issue"),
                "head": event.get("head"),
                "condition": event.get("condition"),
                "status": event.get("status"),
                "detail": event.get("detail"),
            }
            if "qualifier" in event:
                item["qualifier"] = event["qualifier"]
            summary["evidence"].append(item)
        elif kind in ("slot-claim", "slot-release"):
            slot = event.get("slot")
            if slot in summary["slots"]:
                item = {
                    "seq": seq,
                    "at": event["at"],
                    "event": kind,
                    "slot": slot,
                    "issue": event.get("issue"),
                    "session": event.get("session"),
                }
                if kind == "slot-claim":
                    if "note" in event:
                        item["note"] = event["note"]
                    summary["slots"][slot] = {
                        "slot": slot,
                        "issue": event.get("issue"),
                        "claimed_by": event.get("session"),
                        "claimed_at": event["at"],
                    }
                    if "note" in event:
                        summary["slots"][slot]["note"] = event["note"]
                else:
                    for key in ("mode", "evidence"):
                        if key in event:
                            item[key] = event[key]
                    summary["slots"][slot] = None
                summary["slot_history"].append(item)
        elif kind == "build-grant":
            item = {
                "seq": seq,
                "at": event["at"],
                "issue": event.get("issue"),
                "command": event.get("command"),
                "run": event.get("run"),
                "matched": event.get("matched"),
                "session": event.get("session"),
            }
            for key in ("cwd", "timeout", "prefix"):
                if key in event:
                    item[key] = event[key]
            if "note" in event:
                item["note"] = event["note"]
            summary["build_grants"].append(item)
        elif kind == "usage":
            item = {
                "total": event.get("total"),
                "by_model": event.get("by_model"),
                "notes": event.get("notes", []),
            }
            if "session" in event:
                item["session"] = event["session"]
            summary["usage"] = item
    return summary


def load_summary(args):
    directory = batch_dir(args.root, args.repo, args.batch)
    summary = replay(read_events(directory), args.repo, args.batch)
    return directory, summary


def get_issue(summary, number):
    rec = summary["issues"].get(str(number))
    if rec is None:
        raise BatchError(f"issue {number} is not in this batch")
    return rec


def running_issues(summary, number):
    return [
        other
        for other in summary["issue_order"]
        if other != number
        and summary["issues"][str(other)]["status"] == "running"
    ]


def is_paired(summary, first, second):
    wanted = sorted((first, second))
    return any(sorted(pair) == wanted for pair in summary.get("pairs", []))


def parallel_blocker(summary, number):
    """Why issue `number` may not become running beside the current ones."""
    running = running_issues(summary, number)
    if not running:
        return None
    cap = summary.get("child_cap") or 1
    if len(running) >= cap:
        if cap == 1:
            return f"issue {running[0]} is already running; this batch runs serially"
        return (
            f"issue {running[0]} is already running; child cap {cap} reached "
            f"({len(running)} running)"
        )
    unpaired = [other for other in running if not is_paired(summary, number, other)]
    if unpaired:
        others = ", ".join(str(other) for other in unpaired)
        return (
            f"issue {running[0]} is already running and issue {number} is not "
            f"paired with issue {others}; record a pair at intake to run them "
            "in parallel"
        )
    return None


def ready_gaps(summary, number, head, required):
    rec = get_issue(summary, number)
    gaps = []
    status = rec["status"]
    if status != "published":
        gaps.append(f"issue {number} is {status}, not published")
    published_head = rec.get("published_head")
    if not published_head:
        gaps.append(f"issue {number} has no published head")
        target = head
    else:
        target = published_head
        if head != published_head:
            gaps.append(
                f"head {head} is not issue {number}'s published head {published_head}"
            )
    states = [
        item for item in summary["pr_states"] if item.get("issue") == number
    ]
    if not states:
        gaps.append(f"issue {number} has no PR-state reconcile at {target}")
    else:
        latest = states[-1]
        if latest.get("state") != "open":
            gaps.append(
                f"issue {number} PR state is {latest.get('state')}, not open"
            )
        if latest.get("head") != target:
            gaps.append(
                f"issue {number} PR head {latest.get('head')} is not {target}"
            )
    for condition in required:
        matches = [
            item
            for item in summary["evidence"]
            if item.get("issue") == number
            and item.get("head") == target
            and item.get("condition") == condition
        ]
        if not matches:
            gaps.append(
                f"issue {number} lacks ready-to-merge evidence for "
                f"{condition} at {target}"
            )
        else:
            latest = matches[-1]
            if latest.get("status") != "pass":
                gaps.append(
                    f"issue {number} ready-to-merge evidence for {condition} "
                    f"at {target} is fail: {latest.get('detail')}"
                )
    return gaps


def latest_evidence(summary, number, head):
    items = {}
    for item in summary["evidence"]:
        if item.get("issue") == number and item.get("head") == head:
            items[item.get("condition")] = {
                "condition": item.get("condition"),
                "status": item.get("status"),
                "detail": item.get("detail"),
                **(
                    {"qualifier": item["qualifier"]}
                    if "qualifier" in item
                    else {}
                ),
            }
    return [items[key] for key in sorted(items)]


def missing_gaps(summary):
    gaps = []
    if summary["cap"] is None or not summary["issue_order"]:
        gaps.append("batch cap and issue list")
    if summary["supervisor"] is None:
        gaps.append("supervisor session")
    for number in summary["issue_order"]:
        rec = summary["issues"][str(number)]
        status = rec["status"]
        if status == "queued":
            gaps.append(f"issue {number} is queued (not claimed)")
        elif status == "running":
            if not rec.get("task"):
                gaps.append(f"issue {number} claim has no task")
            gaps.append(f"issue {number} is running (not published or stopped)")
        elif status in STOPPED:
            if not rec.get("task") and rec.get("stopped_from") != "queued":
                gaps.append(f"issue {number} claim has no task")
            condition = rec.get("resume_condition")
            if not condition:
                gaps.append(
                    f"issue {number} is {status} without a recorded resume condition"
                )
            else:
                gaps.append(
                    f"issue {number} is {status} (resume condition: {condition})"
                )
        elif status == "published":
            if not rec.get("task"):
                gaps.append(f"issue {number} claim has no task")
            if not rec.get("pr") or not rec.get("published_head"):
                gaps.append(
                    f"issue {number} publication is missing PR URL or head"
                )
            gaps.append(f"issue {number} is published but not done")
            if rec.get("published_head"):
                for gap in ready_gaps(
                    summary,
                    number,
                    rec["published_head"],
                    DEFAULT_READY_CONDITIONS,
                ):
                    gaps.append(f"ready-to-merge: {gap}")
        elif status == "done":
            if not rec.get("task"):
                gaps.append(f"issue {number} claim has no task")
            if not rec.get("pr") or not rec.get("published_head"):
                gaps.append(
                    f"issue {number} done without a recorded publication"
                )
        elif status == "skipped":
            if not rec.get("skip_reason"):
                gaps.append(f"issue {number} skipped without a reason")
        else:
            gaps.append(f"issue {number} has unknown status {status}")
    for slot in SLOTS:
        held = summary.get("slots", {}).get(slot)
        if held:
            gaps.append(
                f"{slot} slot is held for issue {held.get('issue')} "
                f"by {held.get('claimed_by')}"
            )
    seen = set()
    unique = []
    for gap in gaps:
        if gap not in seen:
            seen.add(gap)
            unique.append(gap)
    return unique


def parse_pair(raw, issues):
    parts = raw.split(",")
    if len(parts) != 2:
        raise BatchError(f"--pair must be <issue>,<issue>, got {raw!r}")
    try:
        first, second = (int(part.strip()) for part in parts)
    except ValueError:
        raise BatchError(f"--pair must be <issue>,<issue>, got {raw!r}")
    if first <= 0 or second <= 0:
        raise BatchError("--pair issues must be positive integers")
    if first == second:
        raise BatchError(f"--pair needs two different issues, got {raw!r}")
    if first not in issues or second not in issues:
        raise BatchError(f"--pair {first},{second} names an issue not in the batch")
    return sorted((first, second))


def cmd_init(args):
    directory = batch_dir(args.root, args.repo, args.batch)
    if (directory / "events.jsonl").exists():
        raise BatchError(f"batch already initialized: {directory}")
    if not args.issues:
        raise BatchError("init needs at least one --issue")
    if any(number <= 0 for number in args.issues):
        raise BatchError("--issue numbers must be positive integers")
    if len(set(args.issues)) != len(args.issues):
        raise BatchError("--issue numbers must be unique")
    if args.cap <= 0:
        raise BatchError("--cap must be a positive integer")
    if len(args.issues) > args.cap:
        raise BatchError(
            f"batch has {len(args.issues)} issues, more than its cap {args.cap}"
        )
    issue_set = set(args.issues)
    pairs = []
    for raw in args.pair:
        pair = parse_pair(raw, issue_set)
        if pair in pairs:
            raise BatchError(f"duplicate --pair {pair[0]},{pair[1]}")
        pairs.append(pair)
    if args.child_cap is None:
        child_cap = 2 if pairs else 1
    else:
        child_cap = args.child_cap
    if child_cap <= 0:
        raise BatchError("--child-cap must be a positive integer")
    if pairs and child_cap < 2:
        raise BatchError("--pair needs --child-cap of at least 2")
    supervisor = check_session(args.supervisor, "--supervisor")
    directory.mkdir(parents=True, exist_ok=True)
    append_event(
        directory,
        {
            "event": "init",
            "repo": args.repo,
            "batch": args.batch,
            "issues": list(args.issues),
            "cap": args.cap,
            "child_cap": child_cap,
            "pairs": pairs,
            "supervisor": supervisor,
        },
    )
    return 0


def cmd_claim(args):
    directory, summary = load_summary(args)
    rec = get_issue(summary, args.issue)
    if rec["status"] == "skipped":
        raise BatchError(f"issue {args.issue} is skipped")
    if rec["status"] != "queued":
        raise BatchError(
            f"issue {args.issue} is already claimed ({rec['status']})"
        )
    if not TASK_RE.fullmatch(args.task):
        raise BatchError(f"bad --task {args.task!r}")
    blocker = parallel_blocker(summary, args.issue)
    if blocker is not None:
        raise BatchError(blocker)
    if summary["supervisor"] is None:
        raise BatchError("batch has no supervisor session; record a takeover")
    append_event(
        directory,
        {
            "event": "claim",
            "issue": args.issue,
            "claim": f"issue:{args.issue}",
            "task": args.task,
            "session": summary["supervisor"],
        },
    )
    return 0


def cmd_stop(args):
    directory, summary = load_summary(args)
    rec = get_issue(summary, args.issue)
    if rec["status"] not in RESTORABLE:
        raise BatchError(
            f"issue {args.issue} is {rec['status']}; only a queued, running or "
            "published issue can be stopped"
        )
    if args.status not in STOPPED:
        raise BatchError("--status must be one of " + ", ".join(STOPPED))
    condition = check_text(args.resume_condition, "--resume-condition")
    append_event(
        directory,
        {
            "event": "stop",
            "issue": args.issue,
            "from": rec["status"],
            "status": args.status,
            "resume_condition": condition,
            "session": summary["supervisor"],
        },
    )
    return 0


def cmd_resume(args):
    directory, summary = load_summary(args)
    rec = get_issue(summary, args.issue)
    if rec["status"] not in STOPPED:
        raise BatchError(
            f"issue {args.issue} is {rec['status']}, not stopped"
        )
    condition = rec.get("resume_condition")
    if not isinstance(condition, str) or not condition.strip():
        raise BatchError(
            f"issue {args.issue} has no recorded resume condition; "
            "refusing to resume"
        )
    restored = rec.get("stopped_from")
    if restored not in RESTORABLE:
        restored = "running"
    if restored == "published" and not rec.get("published_head"):
        raise BatchError(
            f"issue {args.issue} was stopped after publication but has no "
            "recorded published head; refusing to resume"
        )
    if restored == "running":
        blocker = parallel_blocker(summary, args.issue)
        if blocker is not None:
            raise BatchError(blocker)
    if summary["supervisor"] is None:
        raise BatchError("batch has no supervisor session; record a takeover")
    append_event(
        directory,
        {
            "event": "resume",
            "issue": args.issue,
            "status": restored,
            "session": summary["supervisor"],
            "resume_condition": condition,
        },
    )
    return 0


def cmd_publish(args):
    directory, summary = load_summary(args)
    rec = get_issue(summary, args.issue)
    if rec["status"] != "running":
        raise BatchError(
            f"issue {args.issue} is {rec['status']}; only a running issue "
            "can be published"
        )
    pr = check_text(args.pr, "--pr")
    head = check_sha(args.head, "--head")
    append_event(
        directory,
        {
            "event": "publish",
            "issue": args.issue,
            "pr": pr,
            "head": head,
            "session": summary["supervisor"],
        },
    )
    return 0


def cmd_done(args):
    directory, summary = load_summary(args)
    rec = get_issue(summary, args.issue)
    if rec["status"] != "published":
        raise BatchError(
            f"issue {args.issue} is {rec['status']}; only a published issue "
            "can be marked done"
        )
    event = {
        "event": "done",
        "issue": args.issue,
        "session": summary["supervisor"],
    }
    if args.note is not None:
        event["note"] = check_text(args.note, "--note")
    append_event(directory, event)
    return 0


def cmd_skip(args):
    directory, summary = load_summary(args)
    rec = get_issue(summary, args.issue)
    if rec["status"] not in ("queued", "published") + STOPPED:
        raise BatchError(
            f"issue {args.issue} is {rec['status']}; a running, done or "
            "skipped issue cannot be skipped"
        )
    reason = check_text(args.reason, "--reason")
    append_event(
        directory,
        {
            "event": "skip",
            "issue": args.issue,
            "reason": reason,
            "session": summary["supervisor"],
        },
    )
    return 0


def cmd_takeover(args):
    directory, summary = load_summary(args)
    session = check_session(args.session)
    if summary["supervisor"] == session:
        raise BatchError(f"session {session} is already the supervisor")
    event = {
        "event": "takeover",
        "session": session,
        "from": summary["supervisor"],
    }
    if args.note is not None:
        event["note"] = check_text(args.note, "--note")
    append_event(directory, event)
    return 0


def cmd_pr_state(args):
    directory, summary = load_summary(args)
    rec = get_issue(summary, args.issue)
    if not rec.get("pr"):
        raise BatchError(
            f"issue {args.issue} has no published PR to reconcile"
        )
    pr = check_text(args.pr, "--pr")
    if pr != rec["pr"]:
        raise BatchError(
            f"issue {args.issue}'s recorded PR is {rec['pr']}, got {pr}"
        )
    state = args.state.lower()
    if state not in PR_STATES:
        raise BatchError("--state must be one of " + ", ".join(PR_STATES))
    head = check_sha(args.head, "--head")
    event = {
        "event": "pr-state",
        "issue": args.issue,
        "pr": pr,
        "state": state,
        "head": head,
        "session": summary["supervisor"],
    }
    if args.note is not None:
        event["note"] = check_text(args.note, "--note")
    append_event(directory, event)
    return 0


def cmd_evidence(args):
    directory, summary = load_summary(args)
    rec = get_issue(summary, args.issue)
    if rec["status"] != "published":
        raise BatchError(
            f"issue {args.issue} is {rec['status']}; ready-to-merge evidence "
            "is recorded for a published issue"
        )
    head = check_sha(args.head, "--head")
    if head != rec.get("published_head"):
        raise BatchError(
            f"head {head} is not issue {args.issue}'s published head "
            f"{rec.get('published_head')}"
        )
    if not CONDITION_RE.fullmatch(args.condition):
        raise BatchError(f"bad --condition {args.condition!r}")
    if args.status not in ("pass", "fail"):
        raise BatchError("--status must be pass or fail")
    detail = check_text(args.detail, "--detail")
    event = {
        "event": "evidence",
        "issue": args.issue,
        "head": head,
        "condition": args.condition,
        "status": args.status,
        "detail": detail,
        "session": summary["supervisor"],
    }
    if args.qualifier is not None:
        event["qualifier"] = check_text(args.qualifier, "--qualifier")
    append_event(directory, event)
    return 0


def cmd_slot_claim(args):
    directory, summary = load_summary(args)
    rec = get_issue(summary, args.issue)
    if rec.get("claim") is None or rec["status"] in ("queued", "done", "skipped"):
        raise BatchError(
            f"issue {args.issue} is {rec['status']}; claim the issue before "
            f"claiming the {args.slot} slot"
        )
    existing = summary["slots"].get(args.slot)
    if existing is not None:
        raise BatchError(
            f"{args.slot} slot is already held for issue {existing['issue']} "
            f"by {existing['claimed_by']}"
        )
    if summary["supervisor"] is None:
        raise BatchError("batch has no supervisor session; record a takeover")
    event = {
        "event": "slot-claim",
        "slot": args.slot,
        "issue": args.issue,
        "session": summary["supervisor"],
    }
    if args.note is not None:
        event["note"] = check_text(args.note, "--note")
    append_event(directory, event)
    return 0


def cmd_slot_release(args):
    directory, summary = load_summary(args)
    slot = args.slot
    existing = summary["slots"].get(slot)
    if existing is None:
        raise BatchError(f"{slot} slot is not held")
    if args.issue is not None and args.issue != existing["issue"]:
        raise BatchError(
            f"{slot} slot is held for issue {existing['issue']}, not {args.issue}"
        )
    evidence = check_text(args.evidence, "--evidence")
    if summary["supervisor"] is None:
        raise BatchError("batch has no supervisor session; record a takeover")
    if slot == "validation":
        if args.evidence_passed == args.operator_confirmed:
            raise BatchError(
                "releasing the validation slot needs exactly one of "
                "--evidence-passed or --operator-confirmed"
            )
        if args.evidence_passed and existing["claimed_by"] != summary["supervisor"]:
            raise BatchError(
                f"validation was claimed by {existing['claimed_by']}; after a "
                "takeover only --operator-confirmed can release it"
            )
        mode = (
            "same-supervisor-evidence"
            if args.evidence_passed
            else "operator-confirmed"
        )
    else:
        if args.evidence_passed or args.operator_confirmed:
            raise BatchError(
                "--evidence-passed and --operator-confirmed are only for the "
                "validation slot"
            )
        mode = "command-exited"
    append_event(
        directory,
        {
            "event": "slot-release",
            "slot": slot,
            "issue": existing["issue"],
            "session": summary["supervisor"],
            "mode": mode,
            "evidence": evidence,
        },
    )
    return 0


def cmd_build_grant(args):
    directory, summary = load_summary(args)
    get_issue(summary, args.issue)
    slot = summary["slots"].get("build")
    if slot is None:
        raise BatchError(
            "build slot is not held; claim it before granting a build command"
        )
    if slot["issue"] != args.issue:
        raise BatchError(
            f"build slot is held for issue {slot['issue']}, not {args.issue}"
        )
    if summary["supervisor"] is None:
        raise BatchError("batch has no supervisor session; record a takeover")
    if slot["claimed_by"] != summary["supervisor"]:
        raise BatchError(
            f"build slot is held by {slot['claimed_by']}; current supervisor "
            f"{summary['supervisor']} must release and reclaim it before granting"
        )
    try:
        config = build_claim.parse_build_claim_config(
            build_claim.load_manifest(args.manifest)
        )
        result = build_claim.check_command(config, args.command)
    except build_claim.BuildClaimError as error:
        raise BatchError(str(error))
    if not result["covered"]:
        if result["excluded_by"]:
            reason = f"excluded by {result['excluded_by']}"
        else:
            reason = "not matched by claims.build"
        raise BatchError(
            f"command is not covered by claims.build ({reason}): "
            f"{result['run']}"
        )
    if not result["grantable"]:
        raise BatchError(
            f"covered but not grantable as written: {result['refusal']}: "
            + " ; ".join(result["covered_parts"])
        )
    event = {
        "event": "build-grant",
        "issue": args.issue,
        "command": result["command"],
        "run": result["run"],
        "matched": result["matched"],
        "session": summary["supervisor"],
    }
    for key in ("cwd", "timeout", "prefix"):
        if result.get(key) is not None:
            event[key] = result[key]
    if args.note is not None:
        event["note"] = check_text(args.note, "--note")
    append_event(directory, event)
    grant = {
        "issue": args.issue,
        "slot": "build",
        "command": result["command"],
        "run": result["run"],
        "matched": result["matched"],
        "granted_by": summary["supervisor"],
    }
    for key in ("cwd", "timeout", "prefix"):
        if result.get(key) is not None:
            grant[key] = result[key]
    print(json.dumps(grant, indent=2))
    return 0


def task_risk(args, summary, number):
    """Latest recorded risk route from the issue's task state, or None."""
    rec = get_issue(summary, number)
    task = rec.get("task")
    if not task:
        return None
    tasks_root = (
        Path(args.tasks_root)
        if getattr(args, "tasks_root", None)
        else Path(args.root).parent / "tasks"
    )
    owner, name = args.repo.lower().split("/")
    log = tasks_root / owner / name / task / "events.jsonl"
    if not log.is_file():
        return None
    try:
        lines = log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    latest = None
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("event") == "risk":
            latest = {
                key: event.get(key)
                for key in ("base", "snapshot", "level", "backup", "rules", "matched")
            }
    return latest


def cmd_ready(args):
    directory, summary = load_summary(args)
    get_issue(summary, args.issue)
    head = check_sha(args.head, "--head")
    required = list(args.require) or list(DEFAULT_READY_CONDITIONS)
    seen = set()
    unique = []
    for condition in required:
        if not CONDITION_RE.fullmatch(condition):
            raise BatchError(f"bad --require condition {condition!r}")
        if condition not in seen:
            seen.add(condition)
            unique.append(condition)
    gaps = ready_gaps(summary, args.issue, head, unique)
    risk = task_risk(args, summary, args.issue)
    backup = bool(risk and risk.get("backup") is True)
    report = {
        "repo": args.repo,
        "batch": args.batch,
        "issue": args.issue,
        "head": head,
        "required": unique,
        "ready": not gaps,
        "missing": gaps,
        "evidence": latest_evidence(summary, args.issue, head),
        "risk": risk,
        "backup": backup,
        "labels": [BACKUP_VERIFICATION_LABEL] if backup else [],
        "verification": [BACKUP_VERIFICATION_NOTE] if backup else [],
    }
    print(json.dumps(report, indent=2))
    return 0 if not gaps else 1


def task_worker_usage(args, summary):
    """Collect worker run-record usage strings from claimed task logs."""
    tasks_root = (
        Path(args.tasks_root)
        if args.tasks_root
        else Path(args.root).parent / "tasks"
    )
    owner, name = args.repo.lower().split("/")
    notes = []
    values = []
    seen = set()
    for number in summary["issue_order"]:
        rec = summary["issues"].get(str(number)) or {}
        task = rec.get("task")
        if not task or task in seen:
            continue
        seen.add(task)
        log = tasks_root / owner / name / task / "events.jsonl"
        if not log.is_file():
            notes.append(f"no task log for issue {number} (task {task})")
            continue
        try:
            events = [
                json.loads(line)
                for line in log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        except (OSError, json.JSONDecodeError) as error:
            notes.append(
                f"unreadable task log for issue {number} (task {task}): "
                + error_text.error_line(error)
            )
            continue
        runs = {}
        for event in events:
            if not isinstance(event, dict) or event.get("event") != "run":
                continue
            fields = event.get("fields") or {}
            if not isinstance(fields, dict):
                fields = {}
            session = (fields.get("session") or "").split()
            key = session[0] if session else event.get("at")
            runs[key] = fields
        for fields in runs.values():
            if isinstance(fields.get("usage"), str):
                values.append(fields["usage"])
    return values, notes


def cmd_usage(args):
    directory, summary = load_summary(args)
    if args.input == "-":
        text = sys.stdin.read()
    else:
        text = Path(args.input).read_text(encoding="utf-8")
    if not text.strip():
        raise BatchError("usage input is empty")
    try:
        _, total, by_model = parse_usage_input(text)
    except UsageStateError as error:
        raise BatchError(str(error))
    worker_usage, notes = task_worker_usage(args, summary)
    split_models, notes = split_worker_usage(by_model, worker_usage, notes)
    event = {
        "event": "usage",
        "session": summary["supervisor"],
        "total": total,
        "by_model": split_models,
        "notes": notes,
    }
    append_event(directory, event)
    print(
        json.dumps(
            {"total": total, "by_model": split_models, "notes": notes}
        )
    )
    return 0


def cmd_show(args):
    directory, summary = load_summary(args)
    shown = {"state_dir": str(directory)}
    shown.update(summary)
    print(json.dumps(shown, indent=2))
    return 0


def cmd_missing(args):
    directory, summary = load_summary(args)
    gaps = missing_gaps(summary)
    report = {
        "repo": args.repo,
        "batch": args.batch,
        "complete": not gaps,
        "issues": {
            str(number): summary["issues"][str(number)]["status"]
            for number in summary["issue_order"]
        },
        "missing": gaps,
    }
    print(json.dumps(report, indent=2))
    return 0 if not gaps else 1


def parser_for(sub, name, help_text):
    parser = sub.add_parser(name, help=help_text)
    parser.add_argument(
        "--root",
        default=str(DEFAULT_ROOT),
        help=f"batch state root (default: {DEFAULT_ROOT})",
    )
    parser.add_argument("--repo", required=True, help="OWNER/NAME")
    parser.add_argument("--batch", required=True, help="batch name")
    return parser


def build_parser():
    parser = argparse.ArgumentParser(
        description="Record and inspect a serial factory batch."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = parser_for(sub, "init", "initialize a batch from its plan")
    p.add_argument("--cap", type=int, required=True, help="batch issue cap")
    p.add_argument(
        "--child-cap",
        type=int,
        default=None,
        help="max issues running at once (default: 2 with --pair, else 1)",
    )
    p.add_argument(
        "--pair",
        action="append",
        default=[],
        metavar="A,B",
        help="issue pair the user allows to run in parallel (repeat)",
    )
    p.add_argument(
        "--issue",
        dest="issues",
        type=int,
        action="append",
        required=True,
        help="issue number in plan order (repeat)",
    )
    p.add_argument("--supervisor", required=True, help="supervisor session id")
    p.set_defaults(handler=cmd_init)

    p = parser_for(sub, "claim", "claim a queued issue (issue:<n>)")
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--task", required=True, help="issue-pipeline task name")
    p.set_defaults(handler=cmd_claim)

    p = parser_for(sub, "slot-claim", "claim the one build or validation slot")
    p.add_argument("--slot", required=True, choices=SLOTS)
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--note")
    p.set_defaults(handler=cmd_slot_claim)

    p = parser_for(sub, "slot-release", "release a held slot under its rule")
    p.add_argument("--slot", required=True, choices=SLOTS)
    p.add_argument("--issue", type=int)
    p.add_argument(
        "--evidence",
        required=True,
        help="what confirms the release rule was met",
    )
    p.add_argument(
        "--evidence-passed",
        action="store_true",
        dest="evidence_passed",
        help="validation ran under this same supervisor and passed",
    )
    p.add_argument(
        "--operator-confirmed",
        action="store_true",
        dest="operator_confirmed",
        help="user or operator confirmed the validation host is safe to reuse",
    )
    p.set_defaults(handler=cmd_slot_release)

    p = parser_for(
        sub,
        "build-grant",
        "grant one command covered by claims.build under the build slot",
    )
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--manifest", required=True, help="manifest path or - for stdin")
    p.add_argument("--command", required=True, help="exact command string")
    p.add_argument("--note")
    p.set_defaults(handler=cmd_build_grant)

    p = parser_for(sub, "stop", "stop an issue with a recorded resume condition")
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--status", required=True, choices=STOPPED)
    p.add_argument("--resume-condition", required=True, dest="resume_condition")
    p.set_defaults(handler=cmd_stop)

    p = parser_for(
        sub, "resume", "resume a stopped issue to its pre-stop status"
    )
    p.add_argument("--issue", type=int, required=True)
    p.set_defaults(handler=cmd_resume)

    p = parser_for(sub, "publish", "record a published PR and its head")
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--pr", required=True)
    p.add_argument("--head", required=True)
    p.set_defaults(handler=cmd_publish)

    p = parser_for(sub, "done", "mark a published issue done")
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--note")
    p.set_defaults(handler=cmd_done)

    p = parser_for(sub, "skip", "skip an unworked or stopped issue")
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(handler=cmd_skip)

    p = parser_for(sub, "takeover", "record the new supervisor session")
    p.add_argument("--session", required=True, help="new supervisor session id")
    p.add_argument("--note")
    p.set_defaults(handler=cmd_takeover)

    p = parser_for(sub, "pr-state", "record PR state read from gh")
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--pr", required=True)
    p.add_argument("--state", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--note")
    p.set_defaults(handler=cmd_pr_state)

    p = parser_for(sub, "evidence", "record ready-to-merge evidence at a head")
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--condition", required=True)
    p.add_argument("--status", required=True)
    p.add_argument("--detail", required=True)
    p.add_argument("--qualifier")
    p.set_defaults(handler=cmd_evidence)

    p = parser_for(sub, "ready", "evaluate the ready-to-merge gate")
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--head", required=True)
    p.add_argument(
        "--require",
        action="append",
        default=[],
        metavar="CONDITION",
        help="required evidence condition (repeat; default: ci, generated, affected)",
    )
    p.add_argument(
        "--tasks-root",
        dest="tasks_root",
        help=(
            "task state root for the issue's risk route "
            "(default: <root>/../tasks)"
        ),
    )
    p.set_defaults(handler=cmd_ready)

    p = parser_for(sub, "usage", "record the conductor session usage at handoff")
    p.add_argument(
        "--input",
        required=True,
        help="sys_session_get_info JSON or its usage object, or - for stdin",
    )
    p.add_argument(
        "--tasks-root",
        dest="tasks_root",
        help="task state root for worker usage (default: <root>/../tasks)",
    )
    p.set_defaults(handler=cmd_usage)

    p = parser_for(sub, "show", "print the replayed batch state as JSON")
    p.set_defaults(handler=cmd_show)

    p = parser_for(sub, "missing", "report gaps a partial batch leaves")
    p.set_defaults(handler=cmd_missing)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except BatchError as error:
        print(error_text.error_line(error, prefix="batch_state"), file=sys.stderr)
        return 2
    except OSError as error:
        print(error_text.error_line(error, prefix="batch_state"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
