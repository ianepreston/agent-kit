import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BATCH_SCRIPT = Path(__file__).with_name("batch_state.py").resolve()
HEAD1 = "1" * 40
HEAD2 = "2" * 40
PR1 = "https://example.invalid/pull/1"
PR2 = "https://example.invalid/pull/2"


class FactoryEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "test-repo"
        (self.repo / ".agents").mkdir(parents=True)
        self.manifest = self.repo / ".agents" / "factory.yaml"
        self.manifest.write_text(
            """\
version: 2
agents_md: AGENTS.md
grants: AGENTS.md#authorization
phases:
  implement: implement.md
  review: review.md
  validate: validate.md
  publish: publish.md
check:
  command: make check
  timeout: 600
dev_environment:
  command_prefix: nix develop -c
  apply_to_check: true
claims:
  build:
    commands:
      - "nix build*"
      - "task check*"
    exclude:
      - "task check:quick*"
preflight: test -e .preflight-ok
""",
            encoding="utf-8",
        )
        self.state_root = self.root / "state" / "batches"

    def batch(self, *args, expect=0, stdin=None):
        process = subprocess.run(
            [
                sys.executable,
                str(BATCH_SCRIPT),
                args[0],
                "--root",
                str(self.state_root),
                "--repo",
                "owner/repo",
                "--batch",
                "e2e",
                *args[1:],
            ],
            input=stdin,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            process.returncode,
            expect,
            f"args {args}\nstdout: {process.stdout}\nstderr: {process.stderr}",
        )
        return process

    def event_log(self):
        return self.state_root / "owner" / "repo" / "e2e" / "events.jsonl"

    def events(self):
        return [
            json.loads(line)
            for line in self.event_log().read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_two_paired_issues_validate_serially_and_resume_after_takeover(self):
        self.batch(
            "init",
            "--cap",
            "2",
            "--issue",
            "1",
            "--issue",
            "2",
            "--pair",
            "1,2",
            "--supervisor",
            "conv_1",
        )
        self.batch("claim", "--issue", "1", "--task", "issue-1")
        self.batch("claim", "--issue", "2", "--task", "issue-2")

        # Build claim uses the manifest's command family and refuses outside it.
        self.batch(
            "slot-claim",
            "--slot",
            "build",
            "--issue",
            "1",
            "--note",
            "nix develop -c timeout 600 nix build .#check",
        )
        grant = json.loads(
            self.batch(
                "build-grant",
                "--issue",
                "1",
                "--manifest",
                str(self.manifest),
                "--command",
                "nix develop -c timeout 600 nix build .#check",
            ).stdout
        )
        self.assertEqual(grant["command"], "nix build .#check")
        self.assertEqual(
            grant["run"], "nix develop -c timeout 600 nix build .#check"
        )
        self.assertEqual(grant["matched"], "nix build*")
        self.assertEqual(grant["timeout"], 600)
        self.assertEqual(grant["prefix"], "nix develop -c")
        self.batch(
            "build-grant",
            "--issue",
            "1",
            "--manifest",
            str(self.manifest),
            "--command",
            "nix flake check",
            expect=2,
        )
        self.batch(
            "slot-release",
            "--slot",
            "build",
            "--issue",
            "1",
            "--evidence",
            "build exited 0",
        )

        # The preflight is current and read-only before the first live run.
        (self.repo / ".preflight-ok").touch()
        preflight = subprocess.run(
            "test -e .preflight-ok", shell=True, cwd=self.repo, check=False
        )
        self.assertEqual(preflight.returncode, 0)

        # A paired second issue runs in parallel but waits for the validation slot.
        self.batch(
            "slot-claim",
            "--slot",
            "validation",
            "--issue",
            "1",
            "--note",
            "driver and observation",
        )
        self.batch(
            "slot-claim",
            "--slot",
            "validation",
            "--issue",
            "2",
            expect=2,
        )
        self.batch(
            "slot-release",
            "--slot",
            "validation",
            "--issue",
            "1",
            "--evidence-passed",
            "--evidence",
            "driver and observation passed",
        )
        # A second live run needs a fresh preflight, not the first report.
        (self.repo / ".preflight-ok").unlink()
        stale_preflight = subprocess.run(
            "test -e .preflight-ok", shell=True, cwd=self.repo, check=False
        )
        self.assertEqual(stale_preflight.returncode, 1)
        (self.repo / ".preflight-ok").touch()
        preflight = subprocess.run(
            "test -e .preflight-ok", shell=True, cwd=self.repo, check=False
        )
        self.assertEqual(preflight.returncode, 0)
        self.batch(
            "slot-claim",
            "--slot",
            "validation",
            "--issue",
            "2",
            "--note",
            "driver and observation",
        )
        self.batch(
            "slot-release",
            "--slot",
            "validation",
            "--issue",
            "2",
            "--evidence-passed",
            "--evidence",
            "driver and observation passed",
        )

        # Issue 1 stops on a material decision; issue 2 reaches its open PR.
        self.batch(
            "stop",
            "--issue",
            "1",
            "--status",
            "awaiting_decision",
            "--resume-condition",
            "user chooses option A or B",
        )
        self.batch(
            "publish",
            "--issue",
            "2",
            "--pr",
            PR2,
            "--head",
            HEAD2,
        )
        self.batch(
            "pr-state",
            "--issue",
            "2",
            "--pr",
            PR2,
            "--state",
            "open",
            "--head",
            HEAD2,
        )

        # A new supervisor takes over, then the user's answer resumes issue 1.
        self.batch(
            "takeover",
            "--session",
            "conv_2",
            "--note",
            "new conductor session",
        )
        self.batch("resume", "--issue", "1")
        self.batch(
            "publish",
            "--issue",
            "1",
            "--pr",
            PR1,
            "--head",
            HEAD1,
        )
        self.batch(
            "pr-state",
            "--issue",
            "1",
            "--pr",
            PR1,
            "--state",
            "open",
            "--head",
            HEAD1,
        )

        shown = json.loads(self.batch("show").stdout)
        self.assertEqual(shown["pairs"], [[1, 2]])
        self.assertEqual(shown["child_cap"], 2)
        self.assertEqual(shown["supervisor"], "conv_2")
        self.assertEqual(shown["slots"], {"build": None, "validation": None})
        self.assertEqual(shown["issues"]["1"]["status"], "published")
        self.assertEqual(shown["issues"]["2"]["status"], "published")
        self.assertEqual(shown["issues"]["1"]["pr"], PR1)
        self.assertEqual(shown["issues"]["2"]["pr"], PR2)

        validation_log = [
            (item["event"], item["issue"])
            for item in shown["slot_history"]
            if item["slot"] == "validation"
        ]
        self.assertEqual(
            validation_log,
            [
                ("slot-claim", 1),
                ("slot-release", 1),
                ("slot-claim", 2),
                ("slot-release", 2),
            ],
        )
        events = self.events()
        kinds = [event["event"] for event in events]
        self.assertLess(kinds.index("stop"), kinds.index("takeover"))
        self.assertLess(kinds.index("takeover"), kinds.index("resume"))
        self.assertLess(kinds.index("resume"), kinds.index("publish", kinds.index("resume")))
        self.assertEqual(shown["build_grants"][0]["command"], "nix build .#check")
        self.assertEqual(
            shown["build_grants"][0]["run"],
            "nix develop -c timeout 600 nix build .#check",
        )
        self.assertEqual(
            [
                event["issue"]
                for event in events
                if event["event"] == "pr-state" and event["state"] == "open"
            ],
            [2, 1],
        )


if __name__ == "__main__":
    unittest.main()
