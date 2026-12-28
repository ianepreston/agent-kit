#!/usr/bin/env python3
"""Freeze a scope request and handle issue-spec drafts by their sha256.

The conductor cannot write files, so the scope skill uses this helper for the
files under <checkout>/.worktrees/<task>.inputs/ and to read a draft back:

  freeze    write the frozen request from stdin and print its sha256
  extract   copy the spec out of a specifier's report into
            draft-<first 12 of its sha256>.md beside the report
  print     print a draft, or only its title or body
  verify    compare a published issue (gh issue view --json title,body on
            stdin) with a draft

A draft is `# <title>`, a blank line and the body. `print` and `verify` take
the sha256 that was reviewed and approved and refuse a file that does not
match it, so the reviewed, approved and published text are the same. See
skills/scope/SKILL.md.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import error_text  # noqa: E402
from task_state import StateError, parse_report_text  # noqa: E402

BEGIN = "BEGIN-SPEC"
END = "END-SPEC"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
# GitHub's limits for an issue.
MAX_TITLE_CHARS = 256
MAX_BODY_CHARS = 65536


class DraftError(Exception):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_text(path, label):
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise DraftError(f"cannot read {label} {path}: {exc.strerror}") from exc
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DraftError(f"{label} {path} is not UTF-8") from exc


def read_stdin():
    try:
        return sys.stdin.buffer.read().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DraftError("stdin is not UTF-8") from exc


def normalize(text):
    """LF line endings, no leading blank lines, no trailing whitespace."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    return "\n".join(lines).rstrip()


def split_draft(text):
    """Return a draft's title and body, or raise if it is not publishable."""
    first, _, rest = text.partition("\n")
    match = re.fullmatch(r"# (\S.*)", first.rstrip())
    if not match:
        raise DraftError("the spec's first line must be `# <title>`")
    title, body = match.group(1), normalize(rest)
    if len(title) > MAX_TITLE_CHARS:
        raise DraftError(f"the title is over {MAX_TITLE_CHARS} characters")
    if not body:
        raise DraftError("the spec has no body")
    if len(body) > MAX_BODY_CHARS:
        raise DraftError(f"the body is over {MAX_BODY_CHARS} characters")
    if "\0" in text:
        raise DraftError("the spec contains a NUL character")
    return title, body


def extract_spec(report_text):
    """Return the one spec between the marker lines of a report."""
    lines = report_text.replace("\r\n", "\n").split("\n")
    begins = [i for i, line in enumerate(lines) if line.rstrip() == BEGIN]
    ends = [i for i, line in enumerate(lines) if line.rstrip() == END]
    if len(begins) != 1 or len(ends) != 1 or ends[0] < begins[0]:
        raise DraftError(
            f"the report must have one {BEGIN} line followed by one {END} "
            f"line, found {len(begins)} and {len(ends)}"
        )
    title, body = split_draft(
        normalize("\n".join(lines[begins[0] + 1 : ends[0]]))
    )
    return f"# {title}\n\n{body}\n"


def write_once(path, data):
    """Write a new file; the same content again is a no-op, other content an error."""
    try:
        with open(path, "xb") as handle:
            handle.write(data)
    except FileExistsError:
        if Path(path).read_bytes() != data:
            raise DraftError(f"{path} already exists with different content")
    except OSError as exc:
        raise DraftError(f"cannot write {path}: {exc.strerror}") from exc


def load_draft(path, expected):
    """Return a draft's text after checking it against the approved sha256."""
    if not SHA256_RE.fullmatch(expected):
        raise DraftError("--sha256 must be 64 lowercase hex characters")
    text = read_text(path, "draft")
    actual = sha256(text.encode("utf-8"))
    if actual != expected:
        raise DraftError(
            f"draft sha256 is {actual[:12]}, not {expected[:12]}: changed text "
            "needs a new review and approval"
        )
    return text


def cmd_freeze(args):
    text = normalize(read_stdin())
    if not text:
        raise DraftError("the request on stdin is empty")
    data = (text + "\n").encode("utf-8")
    try:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DraftError(f"cannot create the output directory: {exc.strerror}") from exc
    write_once(args.out, data)
    print(json.dumps({"file": args.out, "sha256": sha256(data)}))


def cmd_extract(args):
    text = read_text(args.report, "report")
    report = parse_report_text(text)
    if report["role"] != "spec":
        raise DraftError(f"report role is {report['role']!r}, not 'spec'")
    if report["verdict"] != "DONE":
        raise DraftError(f"report verdict is {report['verdict']}, not DONE")
    draft = extract_spec(text)
    data = draft.encode("utf-8")
    digest = sha256(data)
    path = Path(args.report).parent / f"draft-{digest[:12]}.md"
    write_once(path, data)
    title, body = split_draft(draft)
    print(
        json.dumps(
            {
                "draft": str(path),
                "sha256": digest,
                "title": title,
                "body_chars": len(body),
                "head": report["head"],
            }
        )
    )


def cmd_print(args):
    text = load_draft(args.draft, args.sha256)
    title, body = split_draft(text)
    if args.part == "title":
        print(title)
    elif args.part == "body":
        print(body)
    else:
        sys.stdout.write(text)


def cmd_verify(args):
    title, body = split_draft(load_draft(args.draft, args.sha256))
    try:
        issue = json.loads(read_stdin())
        published = (issue["title"].strip(), normalize(issue["body"]))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise DraftError(
            "stdin must be the JSON of `gh issue view --json title,body`"
        ) from exc
    differs = [
        name
        for name, got, want in (
            ("title", published[0], title),
            ("body", published[1], body),
        )
        if got != want
    ]
    print(json.dumps({"match": not differs, "differs": differs}))
    return 1 if differs else 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)

    freeze = commands.add_parser("freeze", help="write the frozen request from stdin")
    freeze.add_argument("--out", required=True, help="file to create")
    freeze.set_defaults(func=cmd_freeze)

    extract = commands.add_parser("extract", help="copy the spec out of a report")
    extract.add_argument("--report", required=True)
    extract.set_defaults(func=cmd_extract)

    show = commands.add_parser("print", help="print a draft or one part of it")
    show.add_argument("--part", choices=("all", "title", "body"), default="all")
    show.set_defaults(func=cmd_print)

    verify = commands.add_parser("verify", help="compare a published issue on stdin")
    verify.set_defaults(func=cmd_verify)

    for command in (show, verify):
        command.add_argument("--draft", required=True)
        command.add_argument("--sha256", required=True, help="the approved sha256")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except (DraftError, StateError) as exc:
        print(error_text.error_line(exc, prefix="spec_draft"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
