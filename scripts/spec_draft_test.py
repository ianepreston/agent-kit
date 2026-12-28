import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "spec_draft.py"
HEAD = "b" * 40
SPEC = """# install: list leftovers

## Problem

A line with `$HOME`, "quotes" and trailing words.

    FACTORY-REPORT

## Acceptance

- One.
"""


def report(spec=SPEC, role="spec", verdict="DONE", head=HEAD):
    block = "" if spec is None else f"BEGIN-SPEC\n{spec}\nEND-SPEC\n\n"
    return (
        f"Notes for the conductor.\n\n{block}"
        f"FACTORY-REPORT\nrole: {role}\nhead: {head}\npr: none\nchecks: none\n"
        f"verdict: {verdict}\nstill-running: none\nEND-FACTORY-REPORT\n"
    )


class SpecDraftTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.report = self.dir / "conv_1-report.md"

    def run_cli(self, *args, stdin="", expect=0):
        process = subprocess.run(
            [sys.executable, str(SCRIPT), *map(str, args)],
            input=stdin.encode("utf-8"),
            capture_output=True,
            check=False,
        )
        self.assertEqual(process.returncode, expect, process.stderr.decode())
        return process.stdout.decode(), process.stderr.decode()

    def extract(self, text=None, expect=0):
        self.report.write_text(report() if text is None else text, encoding="utf-8")
        out, err = self.run_cli("extract", "--report", self.report, expect=expect)
        return json.loads(out) if expect == 0 else err

    def draft_args(self, result):
        return ("--draft", result["draft"], "--sha256", result["sha256"])

    def test_extract_writes_the_spec_and_prints_its_file_sha256(self):
        result = self.extract()
        path = Path(result["draft"])
        self.assertEqual(path, self.dir / f"draft-{result['sha256'][:12]}.md")
        self.assertEqual(path.read_text(encoding="utf-8"), SPEC)
        self.assertEqual(
            result["sha256"], hashlib.sha256(path.read_bytes()).hexdigest()
        )
        self.assertEqual(result["title"], "install: list leftovers")
        self.assertEqual(result["head"], HEAD)
        self.assertEqual(self.extract(), result)

    def test_changed_spec_gets_a_new_draft_and_keeps_the_old_one(self):
        first = self.extract()
        second = self.extract(report(SPEC.replace("- One.", "- Two.")))
        self.assertNotEqual(first["sha256"], second["sha256"])
        self.assertEqual(Path(first["draft"]).read_text(encoding="utf-8"), SPEC)
        _, err = self.run_cli(
            "print", "--draft", second["draft"], "--sha256", first["sha256"], expect=2
        )
        self.assertIn("needs a new review and approval", err)

    def test_edited_draft_is_refused_by_print_verify_and_extract(self):
        result = self.extract()
        with open(result["draft"], "a", encoding="utf-8") as handle:
            handle.write("- Slipped in.\n")
        for part in ("all", "title", "body"):
            out, err = self.run_cli(
                "print", "--part", part, *self.draft_args(result), expect=2
            )
            self.assertEqual(out, "")
            self.assertIn("needs a new review and approval", err)
        self.run_cli("verify", *self.draft_args(result), stdin="{}", expect=2)
        self.assertIn("different content", self.extract(expect=2))

    def test_refuses_unusable_reports(self):
        cases = {
            "not DONE": report(verdict="BLOCKED"),
            "not 'spec'": report(role="explore"),
            "researched commit SHA": report(head="none"),
            "found 0 and 0": report(spec=None),
            "found 2 and 1": report(spec=SPEC + "\nBEGIN-SPEC"),
            "first line must be": report(spec="## Problem\n\nNo title.\n"),
            "has no body": report(spec="# Only a title\n"),
            "over 256 characters": report(spec="# " + "t" * 257 + "\n\nBody.\n"),
            "over 65536 characters": report(spec="# T\n\n" + "b" * 65537 + "\n"),
            "no END-FACTORY-REPORT": report().replace("END-FACTORY-REPORT\n", ""),
        }
        for message, text in cases.items():
            with self.subTest(message=message):
                self.assertIn(message, self.extract(text, expect=2))
        self.assertEqual(list(self.dir.glob("draft-*")), [])

    def test_shell_substitution_and_verify_round_trip(self):
        result = self.extract()
        args = self.draft_args(result)
        title, _ = self.run_cli("print", "--part", "title", *args)
        body, _ = self.run_cli("print", "--part", "body", *args)
        whole, _ = self.run_cli("print", *args)
        self.assertEqual(whole, SPEC)
        # $(...) drops trailing newlines; GitHub may return CRLF line endings.
        issue = {
            "title": title.rstrip("\n"),
            "body": body.rstrip("\n").replace("\n", "\r\n"),
        }
        out, _ = self.run_cli("verify", *args, stdin=json.dumps(issue))
        self.assertEqual(json.loads(out), {"match": True, "differs": []})
        issue["body"] += "\r\nextra"
        out, _ = self.run_cli("verify", *args, stdin=json.dumps(issue), expect=1)
        self.assertEqual(json.loads(out), {"match": False, "differs": ["body"]})
        self.run_cli("verify", *args, stdin="not json", expect=2)

    def test_freeze_is_write_once(self):
        path = self.dir / "scope-x.inputs" / "request.md"
        out, _ = self.run_cli("freeze", "--out", path, stdin="\nAn idea: $0.12\n\n")
        result = json.loads(out)
        self.assertEqual(path.read_text(encoding="utf-8"), "An idea: $0.12\n")
        self.assertEqual(
            result["sha256"], hashlib.sha256(path.read_bytes()).hexdigest()
        )
        self.run_cli("freeze", "--out", path, stdin="An idea: $0.12")
        _, err = self.run_cli("freeze", "--out", path, stdin="Other", expect=2)
        self.assertIn("different content", err)
        self.run_cli("freeze", "--out", self.dir / "empty.md", stdin=" \n", expect=2)
        self.assertFalse((self.dir / "empty.md").exists())


if __name__ == "__main__":
    unittest.main()
