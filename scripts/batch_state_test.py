import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("batch_state.py").resolve()
REPO = "owner/repo"
BATCH = "batch-1"
HEAD = "a" * 40
HEAD2 = "b" * 40
PR = "https://example.invalid/pull/1"


class BatchStateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "batches"

    def run_cli(
        self,
        subcommand,
        *args,
        expect=0,
        root=None,
        repo=REPO,
        batch=BATCH,
        stdin=None,
    ):
        command = [
            sys.executable,
            str(SCRIPT),
            subcommand,
            "--root",
            str(root if root is not None else self.root),
            "--repo",
            repo,
            "--batch",
            batch,
            *args,
        ]
        process = subprocess.run(
            command,
            input=stdin,
            capture_output=True,
            text=True,
            check=False,
        )
        if expect is not None:
            self.assertEqual(
                process.returncode,
                expect,
                f"command {command}\nstdout: {process.stdout}\nstderr: {process.stderr}",
            )
        return process

    # -- helpers ------------------------------------------------------------

    def init_batch(
        self, issues=(1, 2), cap=2, supervisor="conv_1", extra=(), expect=0
    ):
        args = ["--cap", str(cap)]
        for issue in issues:
            args.extend(["--issue", str(issue)])
        args.extend(extra)
        args.extend(["--supervisor", supervisor])
        return self.run_cli("init", *args, expect=expect)

    def claim(self, issue, task=None, expect=0):
        return self.run_cli(
            "claim",
            "--issue",
            str(issue),
            "--task",
            task or f"issue-{issue}",
            expect=expect,
        )

    def stop(self, issue, status="awaiting_decision", condition="user picks X", expect=0):
        return self.run_cli(
            "stop",
            "--issue",
            str(issue),
            "--status",
            status,
            "--resume-condition",
            condition,
            expect=expect,
        )

    def resume(self, issue, expect=0):
        return self.run_cli("resume", "--issue", str(issue), expect=expect)

    def publish(self, issue, head=HEAD, pr=PR, expect=0):
        return self.run_cli(
            "publish", "--issue", str(issue), "--pr", pr, "--head", head, expect=expect
        )

    def done(self, issue, note=None, expect=0):
        args = ["--issue", str(issue)]
        if note is not None:
            args.extend(["--note", note])
        return self.run_cli("done", *args, expect=expect)

    def skip(self, issue, reason="not pursued", expect=0):
        return self.run_cli(
            "skip", "--issue", str(issue), "--reason", reason, expect=expect
        )

    def takeover(self, session="conv_2", note=None, expect=0):
        args = ["--session", session]
        if note is not None:
            args.extend(["--note", note])
        return self.run_cli("takeover", *args, expect=expect)

    def pr_state(self, issue, state="open", head=HEAD, pr=PR, note=None, expect=0):
        args = [
            "--issue",
            str(issue),
            "--pr",
            pr,
            "--state",
            state,
            "--head",
            head,
        ]
        if note is not None:
            args.extend(["--note", note])
        return self.run_cli("pr-state", *args, expect=expect)

    def evidence(
        self,
        issue,
        condition="ci",
        status="pass",
        detail="checks are green",
        head=HEAD,
        qualifier=None,
        expect=0,
    ):
        args = [
            "--issue",
            str(issue),
            "--head",
            head,
            "--condition",
            condition,
            "--status",
            status,
            "--detail",
            detail,
        ]
        if qualifier is not None:
            args.extend(["--qualifier", qualifier])
        return self.run_cli("evidence", *args, expect=expect)

    def ready(self, issue, head=HEAD, require=(), expect=None):
        args = ["--issue", str(issue), "--head", head]
        for condition in require:
            args.extend(["--require", condition])
        process = self.run_cli("ready", *args, expect=expect)
        return process, json.loads(process.stdout)

    def show(self):
        return json.loads(self.run_cli("show").stdout)

    def missing_report(self, expect=None):
        process = self.run_cli("missing", expect=expect)
        return json.loads(process.stdout)

    def missing_text(self):
        report = self.missing_report(expect=1)
        self.assertFalse(report["complete"])
        return "\n".join(report["missing"])

    def ready_issue(self, issue=1, head=HEAD):
        self.pr_state(issue, "open", head)
        for condition in ("ci", "generated", "affected"):
            self.evidence(issue, condition, "pass", f"{condition} OK", head=head)

    def slot_claim(self, slot, issue, note=None, expect=0):
        args = ["--slot", slot, "--issue", str(issue)]
        if note is not None:
            args.extend(["--note", note])
        return self.run_cli("slot-claim", *args, expect=expect)

    def slot_release(
        self,
        slot,
        issue=None,
        evidence="confirmed",
        evidence_passed=False,
        operator_confirmed=False,
        expect=0,
    ):
        args = ["--slot", slot, "--evidence", evidence]
        if issue is not None:
            args.extend(["--issue", str(issue)])
        if evidence_passed:
            args.append("--evidence-passed")
        if operator_confirmed:
            args.append("--operator-confirmed")
        return self.run_cli("slot-release", *args, expect=expect)

    def write_manifest(self, text):
        path = Path(self.temp.name) / "factory.yaml"
        path.write_text(text, encoding="utf-8")
        return path

    def build_grant(self, issue, manifest, command, note=None, expect=0):
        args = [
            "--issue",
            str(issue),
            "--manifest",
            str(manifest),
            "--command",
            command,
        ]
        if note is not None:
            args.extend(["--note", note])
        return self.run_cli("build-grant", *args, expect=expect)

    # -- init and state storage --------------------------------------------

    def test_init_records_plan_metadata_and_show_replays_it(self):
        self.init_batch(issues=(7, 3), cap=4)
        shown = self.show()
        self.assertEqual(shown["repo"], REPO)
        self.assertEqual(shown["batch"], BATCH)
        self.assertEqual(shown["cap"], 4)
        self.assertEqual(shown["issue_order"], [7, 3])
        self.assertEqual(shown["supervisor"], "conv_1")
        self.assertEqual(shown["events"], ["init"])
        self.assertEqual(shown["issues"]["7"]["status"], "queued")
        self.assertEqual(shown["issues"]["3"]["status"], "queued")
        self.assertTrue(
            (
                self.root / "owner" / "repo" / BATCH / "events.jsonl"
            ).is_file()
        )

    def test_init_refuses_duplicates_bad_plan_and_bad_names(self):
        self.init_batch()
        self.init_batch(expect=2)
        bad_plans = [
            (
                "dup-issues",
                ["--cap", "2", "--issue", "1", "--issue", "1", "--supervisor", "conv_1"],
            ),
            ("empty-issues", ["--cap", "1", "--supervisor", "conv_1"]),
            (
                "zero-cap",
                ["--cap", "0", "--issue", "1", "--supervisor", "conv_1"],
            ),
            (
                "over-cap",
                ["--cap", "1", "--issue", "1", "--issue", "2", "--supervisor", "conv_1"],
            ),
            (
                "negative",
                ["--cap", "2", "--issue", "-1", "--supervisor", "conv_1"],
            ),
            (
                "bad-session",
                ["--cap", "1", "--issue", "1", "--supervisor", "conv 1"],
            ),
        ]
        for batch, args in bad_plans:
            with self.subTest(batch=batch):
                self.run_cli("init", *args, batch=batch, expect=2)
        process = self.run_cli(
            "init",
            "--cap",
            "1",
            "--issue",
            "1",
            "--supervisor",
            "conv_1",
            repo="a/b/c",
            batch="weird-repo",
            expect=2,
        )
        self.assertIn("repo", process.stderr)
        weird = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "init",
                "--root",
                str(self.root),
                "--repo",
                REPO,
                "--batch",
                "../escape",
                "--cap",
                "1",
                "--issue",
                "1",
                "--supervisor",
                "conv_1",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(weird.returncode, 2)
        nested = self.root / "a" / "b" / "c" / "weird-repo" / "events.jsonl"
        self.assertFalse(nested.exists())
        self.assertFalse(
            (self.root / "owner" / "repo" / "dup-issues" / "events.jsonl").exists()
        )

    def test_uninitialized_batch_is_an_error(self):
        process = self.run_cli("show", expect=2)
        self.assertIn("not initialized", process.stderr)
        line = process.stderr.strip()
        self.assertTrue(line.startswith("batch_state: BatchError: "))
        self.assertIn("<tmp>", line)
        self.assertNotIn(str(self.root), line)
        self.assertLessEqual(len(line), 200)
        self.run_cli("missing", expect=2)
        self.run_cli("claim", "--issue", "1", "--task", "issue-1", expect=2)

    def test_bad_batch_name_and_no_dir_collision(self):
        process = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "init",
                "--root",
                str(self.root),
                "--repo",
                REPO,
                "--batch",
                "../escape",
                "--cap",
                "1",
                "--issue",
                "1",
                "--supervisor",
                "conv_1",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(process.returncode, 2)
        def init(repo, batch):
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "init",
                    "--root",
                    str(self.root),
                    "--repo",
                    repo,
                    "--batch",
                    batch,
                    "--cap",
                    "1",
                    "--issue",
                    "1",
                    "--supervisor",
                    "conv_1",
                ],
                check=True,
                capture_output=True,
                text=True,
            )

        init("a-b/c", "x")
        init("a/b-c", "x")
        self.assertTrue((self.root / "a-b" / "c" / "x" / "events.jsonl").is_file())
        self.assertTrue((self.root / "a" / "b-c" / "x" / "events.jsonl").is_file())

    # -- claims and serial transitions -------------------------------------

    def test_claim_queued_issue_records_task_and_supervisor(self):
        self.init_batch()
        self.claim(1, task="issue-1-2")
        shown = self.show()
        rec = shown["issues"]["1"]
        self.assertEqual(rec["status"], "running")
        self.assertEqual(rec["claim"], "issue:1")
        self.assertEqual(rec["task"], "issue-1-2")
        self.assertEqual(rec["claimed_by"], "conv_1")
        self.assertEqual(shown["events"], ["init", "claim"])

    def test_claim_refuses_already_claimed_unknown_and_second_running(self):
        self.init_batch()
        process = self.claim(9, expect=2)
        self.assertIn("not in this batch", process.stderr)
        self.claim(1)
        process = self.claim(1, expect=2)
        self.assertIn("already claimed", process.stderr)
        process = self.claim(2, expect=2)
        self.assertIn("already running", process.stderr)
        self.assertIn("serially", process.stderr)
        process = self.claim(2, task="bad task", expect=2)
        self.assertIn("bad --task", process.stderr)
        shown = self.show()
        self.assertEqual(shown["issues"]["1"]["status"], "running")
        self.assertEqual(shown["issues"]["2"]["status"], "queued")
        self.assertEqual(shown["events"].count("claim"), 1)

    def test_serial_invariant_allows_a_second_claim_after_publish(self):
        self.init_batch()
        self.claim(1)
        self.publish(1)
        self.claim(2)
        shown = self.show()
        self.assertEqual(shown["issues"]["1"]["status"], "published")
        self.assertEqual(shown["issues"]["2"]["status"], "running")

    def test_stop_requires_a_resumable_status_and_a_resume_condition(self):
        self.init_batch()
        self.claim(1)
        self.stop(1, status="awaiting_decision", condition="   ", expect=2)
        self.stop(1, status="queued", expect=2)
        self.stop(1, status="awaiting_manual", condition="operator runs deploy")
        rec = self.show()["issues"]["1"]
        self.assertEqual(rec["status"], "awaiting_manual")
        self.assertEqual(rec["resume_condition"], "operator runs deploy")
        self.stop(1, status="blocked", condition="another", expect=2)
        self.claim(2)
        self.publish(2)
        self.stop(2, status="blocked", condition="PR closed; user decides")
        self.assertEqual(self.show()["issues"]["2"]["status"], "blocked")

    def test_resume_needs_stopped_status_and_recorded_condition(self):
        self.init_batch()
        self.claim(1)
        self.resume(1, expect=2)
        self.stop(1, condition="user picks X")
        self.resume(1)
        rec = self.show()["issues"]["1"]
        self.assertEqual(rec["status"], "running")
        self.assertEqual(rec["last_resume_condition"], "user picks X")
        self.assertIsNone(rec["resume_condition"])
        self.resume(1, expect=2)

    def test_resume_refuses_without_a_recorded_condition_in_the_log(self):
        self.init_batch()
        self.claim(1)
        raw_stop = {
            "at": "2026-01-01T00:00:00Z",
            "event": "stop",
            "issue": 1,
            "status": "awaiting_decision",
        }
        path = self.root / "owner" / "repo" / BATCH / "events.jsonl"
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(raw_stop) + "\n")
        process = self.resume(1, expect=2)
        self.assertIn("no recorded resume condition", process.stderr)
        shown = self.show()
        self.assertEqual(shown["issues"]["1"]["status"], "awaiting_decision")
        self.assertIn(
            "issue 1 is awaiting_decision without a recorded resume condition",
            self.missing_text(),
        )

    def test_resume_refuses_while_another_issue_runs(self):
        self.init_batch()
        self.claim(1)
        self.stop(1, condition="user picks X")
        self.claim(2)
        process = self.resume(1, expect=2)
        self.assertIn("already running", process.stderr)
        self.assertEqual(self.show()["issues"]["1"]["status"], "awaiting_decision")

    def test_stop_records_pre_stop_status_and_resume_restores_running(self):
        self.init_batch()
        self.claim(1)
        self.stop(1, condition="user picks X")
        rec = self.show()["issues"]["1"]
        self.assertEqual(rec["stopped_from"], "running")
        self.resume(1)
        rec = self.show()["issues"]["1"]
        self.assertEqual(rec["status"], "running")
        self.assertIsNone(rec["stopped_from"])
        path = self.root / "owner" / "repo" / BATCH / "events.jsonl"
        events = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual(events[2]["from"], "running")
        self.assertEqual(events[3]["status"], "running")

    def test_stopped_published_issue_resumes_to_the_ready_to_merge_gate(self):
        self.init_batch()
        self.claim(1)
        self.publish(1)
        self.stop(1, status="blocked", condition="CI failing; user decides")
        rec = self.show()["issues"]["1"]
        self.assertEqual(rec["status"], "blocked")
        self.assertEqual(rec["stopped_from"], "published")
        self.evidence(1, "ci", "pass", "CI OK", expect=2)
        self.resume(1)
        rec = self.show()["issues"]["1"]
        self.assertEqual(rec["status"], "published")
        self.assertEqual(rec["published_head"], HEAD)
        self.assertEqual(rec["pr"], PR)
        self.assertEqual(rec["last_resume_condition"], "CI failing; user decides")
        self.ready_issue(1)
        process, report = self.ready(1, expect=0)
        self.assertTrue(report["ready"], report)
        self.done(1, note="merged")
        self.assertEqual(self.show()["issues"]["1"]["status"], "done")

    def test_resumed_published_issue_does_not_block_the_next_claim(self):
        self.init_batch(issues=(1, 2, 3), cap=3)
        self.claim(1)
        self.publish(1)
        self.stop(1, status="awaiting_decision", condition="user picks merge")
        self.resume(1)
        self.claim(2)
        shown = self.show()
        self.assertEqual(shown["issues"]["1"]["status"], "published")
        self.assertEqual(shown["issues"]["2"]["status"], "running")
        self.stop(1, status="blocked", condition="PR head moved; user decides")
        self.resume(1)
        shown = self.show()
        self.assertEqual(shown["issues"]["1"]["status"], "published")
        self.assertEqual(shown["issues"]["2"]["status"], "running")
        process = self.claim(3, expect=2)
        self.assertIn("issue 2 is already running", process.stderr)

    def test_stopped_published_issue_can_reach_done_after_resume_when_merged(self):
        self.init_batch()
        self.claim(1)
        self.publish(1)
        self.stop(1, status="awaiting_manual", condition="operator merges PR")
        self.done(1, expect=2)
        self.resume(1)
        self.pr_state(1, "merged", HEAD)
        self.done(1, note="merged while stopped")
        self.assertEqual(self.show()["issues"]["1"]["status"], "done")

    def test_supervisor_takeover_records_the_new_session(self):
        self.init_batch()
        self.takeover("conv_1", expect=2)
        self.takeover("conv 2", expect=2)
        self.takeover("conv_2", note="old supervisor stopped")
        shown = self.show()
        self.assertEqual(shown["supervisor"], "conv_2")
        self.assertEqual(shown["takeovers"][0]["session"], "conv_2")
        self.assertEqual(shown["takeovers"][0]["from"], "conv_1")
        self.assertEqual(shown["takeovers"][0]["note"], "old supervisor stopped")
        self.claim(1)
        self.assertEqual(self.show()["issues"]["1"]["claimed_by"], "conv_2")
        self.takeover("conv_1")
        self.assertEqual(self.show()["supervisor"], "conv_1")

    # -- pairing, slots and build grants -----------------------------------

    def test_init_records_child_cap_and_pairs_and_refuses_bad_pairs(self):
        self.init_batch(
            issues=(1, 2, 3),
            cap=3,
            extra=["--pair", "1,2", "--pair", "2,3", "--child-cap", "3"],
        )
        shown = self.show()
        self.assertEqual(shown["pairs"], [[1, 2], [2, 3]])
        self.assertEqual(shown["child_cap"], 3)
        self.assertEqual(shown["slots"], {"build": None, "validation": None})

        self.run_cli(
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
            batch="default-child-cap",
            expect=0,
        )
        shown = json.loads(
            self.run_cli("show", batch="default-child-cap").stdout
        )
        self.assertEqual(shown["child_cap"], 2)
        self.assertEqual(shown["pairs"], [[1, 2]])

        bad = [
            ("self", ["--pair", "1,1"]),
            ("unknown", ["--pair", "1,9"]),
            ("malformed", ["--pair", "1"]),
            ("duplicate", ["--pair", "1,2", "--pair", "1,2"]),
            ("zero-cap", ["--pair", "1,2", "--child-cap", "0"]),
            ("pair-low-cap", ["--pair", "1,2", "--child-cap", "1"]),
        ]
        for batch, extra in bad:
            with self.subTest(batch=batch):
                self.run_cli(
                    "init",
                    "--cap",
                    "2",
                    "--issue",
                    "1",
                    "--issue",
                    "2",
                    *extra,
                    "--supervisor",
                    "conv_1",
                    batch=batch,
                    expect=2,
                )

    def test_unpaired_second_claim_is_refused_unless_pair_recorded(self):
        self.init_batch(issues=(1, 2, 3), cap=3, extra=["--child-cap", "2"])
        self.claim(1)
        process = self.claim(2, expect=2)
        self.assertIn("already running", process.stderr)
        self.assertIn("not paired", process.stderr)
        self.claim(3, expect=2)
        shown = self.show()
        self.assertEqual(shown["issues"]["1"]["status"], "running")
        self.assertEqual(shown["issues"]["2"]["status"], "queued")

    def test_pair_allows_parallel_claims_within_child_cap(self):
        self.init_batch(issues=(1, 2, 3), cap=3, extra=["--pair", "1,2"])
        self.claim(1)
        self.claim(2)
        shown = self.show()
        self.assertEqual(shown["issues"]["1"]["status"], "running")
        self.assertEqual(shown["issues"]["2"]["status"], "running")
        process = self.claim(3, expect=2)
        self.assertIn("child cap 2", process.stderr)

    def test_resume_of_running_issue_obeys_pairing_and_child_cap(self):
        self.init_batch(issues=(1, 2), cap=2)
        self.claim(1)
        self.stop(1, condition="user picks X")
        self.claim(2)
        process = self.resume(1, expect=2)
        self.assertIn("already running", process.stderr)

        # A separate batch exercises paired resume.
        self.run_cli(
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
            batch="paired-resume",
            expect=0,
        )
        self.run_cli(
            "claim",
            "--issue",
            "1",
            "--task",
            "issue-1",
            batch="paired-resume",
            expect=0,
        )
        self.run_cli(
            "stop",
            "--issue",
            "1",
            "--status",
            "awaiting_decision",
            "--resume-condition",
            "user picks X",
            batch="paired-resume",
            expect=0,
        )
        self.run_cli(
            "claim",
            "--issue",
            "2",
            "--task",
            "issue-2",
            batch="paired-resume",
            expect=0,
        )
        self.run_cli("resume", "--issue", "1", batch="paired-resume", expect=0)
        paired = json.loads(
            self.run_cli("show", batch="paired-resume").stdout
        )
        self.assertEqual(paired["issues"]["1"]["status"], "running")
        self.assertEqual(paired["issues"]["2"]["status"], "running")

    def test_slots_are_one_each_and_serialize_validation_across_parallel_issues(
        self,
    ):
        self.init_batch(issues=(1, 2), cap=2, extra=["--pair", "1,2"])
        self.claim(1)
        self.claim(2)
        self.slot_claim("validation", 1, note="validate driver and observation")
        process = self.slot_claim("validation", 2, expect=2)
        self.assertIn("already held for issue 1", process.stderr)
        self.slot_claim("build", 2, note="build command")
        process = self.slot_claim("build", 1, expect=2)
        self.assertIn("already held for issue 2", process.stderr)

        self.slot_release("build", 2, evidence="build exited 0")
        self.slot_claim("build", 1, note="build command")
        self.slot_release(
            "validation",
            1,
            evidence="driver and observation passed",
            evidence_passed=True,
        )
        self.slot_claim("validation", 2, note="validate driver and observation")
        self.slot_release(
            "validation",
            2,
            evidence="driver and observation passed",
            evidence_passed=True,
        )
        self.slot_release("build", 1, evidence="build exited 0")
        shown = self.show()
        self.assertEqual(shown["slots"], {"build": None, "validation": None})
        history = shown["slot_history"]
        self.assertEqual(
            [(item["event"], item["slot"], item["issue"]) for item in history],
            [
                ("slot-claim", "validation", 1),
                ("slot-claim", "build", 2),
                ("slot-release", "build", 2),
                ("slot-claim", "build", 1),
                ("slot-release", "validation", 1),
                ("slot-claim", "validation", 2),
                ("slot-release", "validation", 2),
                ("slot-release", "build", 1),
            ],
        )
        validation_events = [
            (item["event"], item["issue"])
            for item in history
            if item["slot"] == "validation"
        ]
        self.assertEqual(
            validation_events,
            [
                ("slot-claim", 1),
                ("slot-release", 1),
                ("slot-claim", 2),
                ("slot-release", 2),
            ],
        )

    def test_slot_claim_and_release_validation_rules(self):
        self.init_batch()
        self.slot_claim("build", 1, expect=2)
        self.claim(1)
        self.slot_claim("validation", 1, note="driver")
        process = self.slot_claim("validation", 1, expect=2)
        self.assertIn("already held", process.stderr)
        self.slot_claim("build", 1, note="build command")
        self.run_cli(
            "slot-release",
            "--slot",
            "build",
            "--evidence",
            "   ",
            expect=2,
        )
        self.slot_release("build", evidence_passed=True, expect=2)
        self.slot_release(
            "validation",
            evidence="passed",
            evidence_passed=True,
            operator_confirmed=True,
            expect=2,
        )
        process = self.slot_release(
            "validation", evidence="hold", expect=2
        )
        self.assertIn("exactly one", process.stderr)
        self.slot_release("build", evidence="command exited")
        process = self.slot_release("build", evidence="again", expect=2)
        self.assertIn("not held", process.stderr)
        self.slot_release(
            "validation",
            evidence="checks and observation passed",
            evidence_passed=True,
        )
        self.assertEqual(
            self.show()["slots"], {"build": None, "validation": None}
        )

    def test_slots_survive_takeover_with_stricter_validation_release(self):
        self.init_batch()
        self.claim(1)
        self.slot_claim("validation", 1, note="driver and observation")
        self.slot_claim("build", 1, note="build command")
        self.takeover("conv_2", note="new supervisor")
        shown = self.show()
        self.assertEqual(shown["slots"]["validation"]["claimed_by"], "conv_1")
        self.assertEqual(shown["slots"]["build"]["claimed_by"], "conv_1")
        process = self.slot_release(
            "validation",
            1,
            evidence="driver passed",
            evidence_passed=True,
            expect=2,
        )
        self.assertIn("after a takeover only --operator-confirmed", process.stderr)
        self.slot_release(
            "validation",
            1,
            evidence="operator confirms host safe",
            operator_confirmed=True,
        )
        self.slot_release("build", 1, evidence="child terminated, build exited")
        self.assertEqual(
            self.show()["slots"], {"build": None, "validation": None}
        )

    def test_slot_claim_is_never_cleared_by_age(self):
        self.init_batch()
        self.claim(1)
        path = self.root / "owner" / "repo" / BATCH / "events.jsonl"
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "at": "2000-01-01T00:00:00Z",
                        "event": "slot-claim",
                        "slot": "build",
                        "issue": 1,
                        "session": "conv_1",
                    }
                )
                + "\n"
            )
        shown = self.show()
        self.assertEqual(shown["slots"]["build"]["issue"], 1)
        joined = self.missing_text()
        self.assertIn("build slot is held for issue 1", joined)
        self.slot_release("build", evidence="confirmed exited")

    def test_build_grant_requires_held_slot_and_refuses_uncovered_commands(self):
        manifest = self.write_manifest(
            """\
version: 2
claims:
  build:
    commands:
      - "nix build*"
      - "task check*"
    exclude:
      - "task check:quick*"
      - "git diff --check*"
"""
        )
        self.init_batch()
        self.claim(1)
        process = self.build_grant(1, manifest, "nix build .#x", expect=2)
        self.assertIn("build slot is not held", process.stderr)
        self.slot_claim("build", 1, note="nix build .#x")
        process = self.build_grant(1, manifest, "nix build .#x --no-link")
        grant = json.loads(process.stdout)
        self.assertEqual(grant["issue"], 1)
        self.assertEqual(grant["slot"], "build")
        self.assertEqual(grant["command"], "nix build .#x --no-link")
        self.assertEqual(grant["matched"], "nix build*")
        self.assertEqual(grant["granted_by"], "conv_1")
        process = self.build_grant(
            1, manifest, "  task check  ", note="cheap check family"
        )
        self.assertEqual(json.loads(process.stdout)["command"], "task check")
        process = self.build_grant(1, manifest, "task check:quick", expect=2)
        self.assertIn("excluded by task check:quick*", process.stderr)
        process = self.build_grant(1, manifest, "git diff --check", expect=2)
        self.assertIn("excluded by git diff --check*", process.stderr)
        process = self.build_grant(1, manifest, "nix flake check", expect=2)
        self.assertIn("not matched by claims.build", process.stderr)
        process = self.build_grant(1, manifest, "echo hi", expect=2)
        self.assertIn("not matched by claims.build", process.stderr)
        shown = self.show()
        self.assertEqual(len(shown["build_grants"]), 2)
        self.assertEqual(shown["build_grants"][0]["matched"], "nix build*")
        self.assertEqual(shown["events"].count("build-grant"), 2)

    def test_build_grant_accepts_wrapped_commands_and_states_exact_run(self):
        manifest = self.write_manifest(
            """\
version: 2
dev_environment:
  command_prefix: nix develop -c
  apply_to_check: true
claims:
  build:
    commands: ["nix build*"]
"""
        )
        self.init_batch()
        self.claim(1)
        self.slot_claim("build", 1, note="wrapped build")
        command = "nix develop -c timeout 600 nix build .#check"
        process = self.build_grant(1, manifest, command)
        grant = json.loads(process.stdout)
        self.assertEqual(grant["command"], "nix build .#check")
        self.assertEqual(grant["run"], command)
        self.assertEqual(grant["matched"], "nix build*")
        self.assertEqual(grant["timeout"], 600)
        self.assertEqual(grant["prefix"], "nix develop -c")
        process = self.build_grant(1, manifest, "timeout 600 nix build .#other")
        grant = json.loads(process.stdout)
        self.assertEqual(grant["command"], "nix build .#other")
        self.assertEqual(grant["run"], "timeout 600 nix build .#other")
        self.assertEqual(grant["timeout"], 600)
        self.assertIsNone(grant.get("prefix"))
        shown = self.show()
        self.assertEqual(
            shown["build_grants"][0]["run"], command
        )
        self.assertEqual(shown["build_grants"][0]["timeout"], 600)
        self.assertEqual(
            shown["build_grants"][0]["prefix"], "nix develop -c"
        )
        process = self.build_grant(
            1, manifest, "nix develop -c git diff --check", expect=2
        )
        self.assertIn("not matched by claims.build", process.stderr)

    def test_build_grant_accepts_cd_and_names_the_parts_of_a_compound(self):
        manifest = self.write_manifest(
            """\
version: 2
claims:
  build:
    commands: ["nix build*"]
    exclude: ["shellcheck *"]
"""
        )
        self.init_batch()
        self.claim(1)
        self.slot_claim("build", 1, note="worktree build")
        command = "cd .worktrees/issue-1 && timeout 600 nix build .#x"
        grant = json.loads(self.build_grant(1, manifest, command).stdout)
        self.assertEqual(grant["command"], "nix build .#x")
        self.assertEqual(grant["run"], command)
        self.assertEqual(grant["cwd"], ".worktrees/issue-1")
        self.assertEqual(grant["timeout"], 600)
        process = self.build_grant(
            1, manifest, "shellcheck a && nix build .#y", expect=2
        )
        self.assertIn("request each covered part alone", process.stderr)
        self.assertIn("nix build .#y", process.stderr)
        process = self.build_grant(
            1, manifest, "timeout 10m nix build .#y", expect=2
        )
        self.assertIn("timeout <seconds>", process.stderr)
        process = self.build_grant(
            1, manifest, "cd w && shellcheck a", expect=2
        )
        self.assertIn("excluded by shellcheck *", process.stderr)
        shown = self.show()
        self.assertEqual(len(shown["build_grants"]), 1)
        self.assertEqual(
            shown["build_grants"][0]["cwd"], ".worktrees/issue-1"
        )
        self.build_grant(1, manifest, "timeout 600 nix build .#y")

    def test_build_grant_checks_slot_issue_and_current_supervisor(self):
        manifest = self.write_manifest(
            """\
version: 2
claims:
  build:
    commands: ["nix build*"]
"""
        )
        self.init_batch(issues=(1, 2), cap=2, extra=["--pair", "1,2"])
        self.claim(1)
        self.claim(2)
        self.slot_claim("build", 2, note="build for 2")
        process = self.build_grant(1, manifest, "nix build .#a", expect=2)
        self.assertIn("held for issue 2", process.stderr)
        self.build_grant(2, manifest, "nix build .#a")
        self.takeover("conv_2", note="takeover")
        process = self.build_grant(2, manifest, "nix build .#a", expect=2)
        self.assertIn("held by conv_1", process.stderr)
        self.slot_release("build", 2, evidence="old child stopped; build exited")
        self.slot_claim("build", 2, note="build for 2")
        self.build_grant(2, manifest, "nix build .#a")

    def test_missing_reports_held_slot_claims(self):
        self.init_batch()
        self.claim(1)
        self.slot_claim("validation", 1, note="driver")
        joined = self.missing_text()
        self.assertIn("validation slot is held for issue 1", joined)
        self.slot_release(
            "validation", evidence="passed", evidence_passed=True
        )
        joined = self.missing_text()
        self.assertNotIn("validation slot is held", joined)

    # -- publish, done, skip -----------------------------------------------

    def test_publish_validates_state_pr_and_head(self):
        self.init_batch()
        self.publish(1, expect=2)
        self.claim(1)
        self.publish(1, pr="   ", expect=2)
        self.publish(1, head="not-a-sha", expect=2)
        self.publish(1, head="a" * 7, expect=2)
        self.publish(1)
        self.publish(1, expect=2)
        rec = self.show()["issues"]["1"]
        self.assertEqual(rec["status"], "published")
        self.assertEqual(rec["pr"], PR)
        self.assertEqual(rec["published_head"], HEAD)

    def test_done_requires_published_and_skip_refusals(self):
        self.init_batch()
        self.done(1, expect=2)
        self.skip(1, reason="not needed")
        self.claim(1, expect=2)
        self.claim(2)
        self.skip(2, reason="running", expect=2)
        self.skip(2, reason="   ", expect=2)
        self.publish(2)
        self.done(2, note="ready-to-merge gate passed")
        self.done(2, expect=2)
        rec = self.show()["issues"]["2"]
        self.assertEqual(rec["status"], "done")
        self.assertEqual(rec["done_note"], "ready-to-merge gate passed")
        shown = self.show()
        self.assertEqual(shown["issues"]["1"]["status"], "skipped")
        self.assertEqual(shown["issues"]["1"]["skip_reason"], "not needed")

    def test_skip_is_allowed_from_published_and_stopped(self):
        self.init_batch(issues=(1, 2, 3), cap=3)
        self.claim(1)
        self.publish(1)
        self.skip(1, reason="PR closed unmerged")
        self.claim(2)
        self.stop(2, status="blocked", condition="waiting")
        self.skip(2, reason="user dropped it")
        shown = self.show()
        self.assertEqual(shown["issues"]["1"]["status"], "skipped")
        self.assertEqual(shown["issues"]["2"]["status"], "skipped")

    # -- PR state, evidence, ready-to-merge gate ---------------------------

    def test_pr_state_records_gh_input_and_refuses_bad_input(self):
        self.init_batch()
        self.pr_state(1, expect=2)
        self.claim(1)
        self.pr_state(1, expect=2)
        self.publish(1)
        self.pr_state(1, pr="https://example.invalid/pull/9", expect=2)
        self.pr_state(1, state="draft", expect=2)
        self.pr_state(1, head="bad", expect=2)
        self.pr_state(1, state="OPEN", note="checked in gh")
        shown = self.show()
        self.assertEqual(
            shown["pr_states"][0]["state"], "open"
        )
        self.assertEqual(shown["pr_states"][0]["head"], HEAD)
        self.assertEqual(shown["pr_states"][0]["issue"], 1)
        self.assertEqual(shown["pr_states"][0]["note"], "checked in gh")

    def test_evidence_is_per_head_and_latest_condition_wins(self):
        self.init_batch()
        self.evidence(1, expect=2)
        self.claim(1)
        self.evidence(1, expect=2)
        self.publish(1)
        self.evidence(1, head=HEAD2, expect=2)
        self.evidence(1, condition="bad condition", expect=2)
        self.evidence(1, status="maybe", expect=2)
        self.evidence(1, detail="  ", expect=2)
        self.evidence(1, condition="ci", detail="green", qualifier="checked by hand")
        self.evidence(1, condition="ci", status="fail", detail="red", head=HEAD)
        shown = self.show()
        self.assertEqual(len(shown["evidence"]), 2)
        self.assertEqual(shown["evidence"][0]["qualifier"], "checked by hand")
        _, report = self.ready(1, expect=1)
        self.assertFalse(report["ready"])
        self.assertTrue(
            any("evidence for ci" in gap and "is fail: red" in gap for gap in report["missing"]),
            report,
        )

    def test_ready_requires_pr_state_and_evidence_for_default_conditions(self):
        self.init_batch()
        self.claim(1)
        self.publish(1)
        _, report = self.ready(1, expect=1)
        self.assertFalse(report["ready"])
        self.assertIn("no PR-state reconcile", "\n".join(report["missing"]))
        for condition in ("ci", "generated", "affected"):
            self.assertIn(
                f"lacks ready-to-merge evidence for {condition} at {HEAD}",
                "\n".join(report["missing"]),
            )
        self.pr_state(1, "open", HEAD)
        self.evidence(1, "ci", "pass", "CI green")
        self.evidence(1, "generated", "pass", "clean diff")
        _, report = self.ready(1, expect=1)
        self.assertIn(
            "lacks ready-to-merge evidence for affected at " + HEAD,
            "\n".join(report["missing"]),
        )
        self.evidence(
            1,
            "affected",
            "pass",
            "affected check green",
            qualifier="rule from readiness",
        )
        process, report = self.ready(1, expect=0)
        self.assertTrue(report["ready"])
        self.assertEqual(report["missing"], [])
        self.assertEqual(
            [item["condition"] for item in report["evidence"]],
            ["affected", "ci", "generated"],
        )
        self.assertEqual(
            report["evidence"][0]["qualifier"], "rule from readiness"
        )

    def test_ready_refuses_missing_ci_or_generated_evidence(self):
        self.init_batch()
        self.claim(1)
        self.publish(1)
        self.pr_state(1, "open", HEAD)
        self.evidence(1, "ci", "pass", "CI green")
        process, report = self.ready(1, expect=1)
        joined = "\n".join(report["missing"])
        self.assertIn("lacks ready-to-merge evidence for generated", joined)
        self.assertIn("lacks ready-to-merge evidence for affected", joined)
        self.assertNotIn("for ci", joined)
        self.evidence(1, "generated", "pass", "clean diff")
        self.evidence(1, "affected", "pass", "affected check green")
        _, report = self.ready(1, expect=0)
        self.assertTrue(report["ready"])

    def test_ready_refuses_wrong_head_closed_pr_and_non_published_status(self):
        self.init_batch()
        self.claim(1)
        self.publish(1)
        self.ready_issue(1)
        _, report = self.ready(1, head=HEAD2, expect=1)
        self.assertIn(f"is not issue 1's published head {HEAD}", "\n".join(report["missing"]))
        self.pr_state(1, "closed", HEAD)
        _, report = self.ready(1, expect=1)
        self.assertIn("PR state is closed, not open", "\n".join(report["missing"]))
        self.pr_state(1, "open", HEAD)
        self.pr_state(1, "open", HEAD2)
        _, report = self.ready(1, expect=1)
        self.assertIn(f"PR head {HEAD2} is not {HEAD}", "\n".join(report["missing"]))
        self.pr_state(1, "open", HEAD)
        self.done(1)
        _, report = self.ready(1, expect=1)
        self.assertIn("issue 1 is done, not published", "\n".join(report["missing"]))

    def test_ready_accepts_custom_required_conditions(self):
        self.init_batch()
        self.claim(1)
        self.publish(1)
        self.pr_state(1, "open", HEAD)
        self.evidence(1, "ci", "pass", "green")
        self.evidence(1, "extra", "pass", "extra evidence")
        _, report = self.ready(1, require=("ci", "extra"), expect=0)
        self.assertTrue(report["ready"])
        self.assertEqual(report["required"], ["ci", "extra"])
        self.run_cli(
            "ready",
            "--issue",
            "1",
            "--head",
            HEAD,
            "--require",
            "bad cond",
            expect=2,
        )

    def test_ready_surfaces_backup_verification_from_task_risk(self):
        self.init_batch()
        self.claim(1, task="issue-1")
        self.publish(1)
        self.ready_issue(1)
        _, report = self.ready(1, expect=0)
        self.assertIsNone(report["risk"])
        self.assertFalse(report["backup"])
        self.assertEqual(report["labels"], [])
        self.assertEqual(report["verification"], [])

        self.write_task_log(
            "issue-1",
            [
                {
                    "at": "2026-01-01T00:00:00Z",
                    "event": "risk",
                    "base": "a" * 40,
                    "snapshot": HEAD,
                    "level": "high",
                    "backup": True,
                    "rules": ["backup"],
                    "matched": [],
                }
            ],
        )
        _, report = self.ready(1, expect=0)
        self.assertEqual(report["risk"]["level"], "high")
        self.assertTrue(report["backup"])
        self.assertEqual(report["labels"], ["backup-verification"])
        self.assertEqual(
            report["verification"],
            ["after merge, confirm a dry-run restore or snapshot listing"],
        )

        custom = Path(self.temp.name) / "custom-tasks"
        self.write_task_log(
            "issue-1",
            [
                {
                    "at": "2026-01-01T00:00:00Z",
                    "event": "risk",
                    "level": "standard",
                    "backup": False,
                    "rules": [],
                    "matched": [],
                }
            ],
            root=custom,
        )
        process = self.run_cli(
            "ready",
            "--issue",
            "1",
            "--head",
            HEAD,
            "--tasks-root",
            str(custom),
            expect=0,
        )
        custom_report = json.loads(process.stdout)
        self.assertFalse(custom_report["backup"])
        self.assertEqual(custom_report["verification"], [])

    # -- conductor usage ---------------------------------------------------

    def record_usage(self, data, *extra, expect=0):
        return self.run_cli(
            "usage",
            "--input",
            "-",
            *extra,
            stdin=json.dumps(data),
            expect=expect,
        )

    def write_task_log(self, task, events, root=None):
        tasks_root = (
            root if root is not None else self.root.parent / "tasks"
        )
        path = tasks_root / "owner" / "repo" / task / "events.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "".join(json.dumps(event) + "\n" for event in events),
            encoding="utf-8",
        )
        return path

    @staticmethod
    def usage_payload():
        return {
            "session_id": "conv_1",
            "usage": {
                "total_cost_usd": 1.0,
                "cost_hidden": False,
                "input_tokens": 110,
                "output_tokens": 50,
                "cache_read_input_tokens": 0,
                "total_tokens": 160,
                "by_model": {
                    "vendor/priced-model": {
                        "input_tokens": 100,
                        "output_tokens": 40,
                        "cache_read_input_tokens": 0,
                        "total_tokens": 140,
                        "total_cost_usd": 1.0,
                    },
                    "opencode-go/deepseek": {
                        "input_tokens": 10,
                        "output_tokens": 10,
                        "cache_read_input_tokens": 0,
                        "total_tokens": 20,
                        "total_cost_usd": 0.0,
                    },
                },
            },
        }

    def test_usage_splits_claimed_task_workers_from_the_supervisor(self):
        self.init_batch()
        self.claim(1, task="issue-1")
        self.write_task_log(
            "issue-1",
            [
                {
                    "at": "2026-01-01T00:00:00Z",
                    "event": "run",
                    "fields": {
                        "session": "conv_w1 title w",
                        "usage": "vendor/priced-model=$0.10",
                    },
                },
                {
                    "at": "2026-01-01T00:00:01Z",
                    "event": "run",
                    "fields": {
                        "session": "conv_w1 title w",
                        "usage": "vendor/priced-model=$0.40",
                    },
                },
                {
                    "at": "2026-01-01T00:00:02Z",
                    "event": "run",
                    "fields": {
                        "session": "conv_w2 title w",
                        "usage": "opencode-go/deepseek=unpriced "
                        "(10 tokens: 5 in, 5 out, 0 cache read)",
                    },
                },
            ],
        )
        result = json.loads(
            self.record_usage(self.usage_payload()).stdout
        )
        opus = result["by_model"]["vendor/priced-model"]
        self.assertEqual(opus["workers"]["sessions"], 1)
        self.assertEqual(opus["workers"]["cost_usd"], 0.4)
        self.assertEqual(opus["conductor"]["cost_usd"], 0.6)
        self.assertIsNone(opus["conductor"]["tokens"])
        deepseek = result["by_model"]["opencode-go/deepseek"]
        self.assertEqual(deepseek["workers"]["tokens"], 10)
        self.assertEqual(deepseek["conductor"]["tokens"], 10)
        self.assertIsNone(deepseek["conductor"]["cost_usd"])
        self.assertTrue(any("unpriced" in note for note in result["notes"]))
        shown = self.show()
        self.assertEqual(shown["events"].count("usage"), 1)
        self.assertEqual(shown["usage"]["session"], "conv_1")
        self.assertEqual(shown["usage"]["by_model"], result["by_model"])

    def test_usage_names_missing_task_logs_and_accepts_tasks_root(self):
        self.init_batch()
        self.claim(1, task="issue-1")
        result = json.loads(
            self.record_usage(self.usage_payload()).stdout
        )
        self.assertTrue(
            any(
                "no task log for issue 1 (task issue-1)" in note
                for note in result["notes"]
            )
        )
        self.assertEqual(
            result["by_model"]["vendor/priced-model"]["conductor"]["cost_usd"],
            1.0,
        )
        custom = Path(self.temp.name) / "custom-tasks"
        self.write_task_log(
            "issue-1",
            [
                {
                    "at": "2026-01-01T00:00:00Z",
                    "event": "run",
                    "fields": {
                        "session": "conv_w1 title w",
                        "usage": "vendor/priced-model=$0.25",
                    },
                }
            ],
            root=custom,
        )
        result = json.loads(
            self.record_usage(
                self.usage_payload(),
                "--tasks-root",
                str(custom),
            ).stdout
        )
        self.assertEqual(
            result["by_model"]["vendor/priced-model"]["workers"]["cost_usd"], 0.25
        )
        self.assertEqual(
            result["by_model"]["vendor/priced-model"]["conductor"]["cost_usd"], 0.75
        )

    def test_usage_refuses_bad_input_and_uninitialized_batch(self):
        self.record_usage(self.usage_payload(), expect=2)
        self.init_batch()
        for data in (
            None,
            [],
            {},
            {"usage": None},
            {"by_model": {}},
            {
                "by_model": {
                    "m": {
                        "total_tokens": -1,
                        "total_cost_usd": 0,
                    }
                }
            },
            {
                "by_model": {
                    "m": {
                        "total_tokens": 1,
                        "total_cost_usd": "cheap",
                    }
                }
            },
        ):
            with self.subTest(data=data):
                self.run_cli(
                    "usage",
                    "--input",
                    "-",
                    stdin="not json" if data is None else json.dumps(data),
                    expect=2,
                )
        self.run_cli(
            "usage", "--input", "-", stdin="  ", expect=2
        )
        shown = self.show()
        self.assertIsNone(shown["usage"])
        self.assertNotIn("usage", shown["events"])

    # -- completeness check ------------------------------------------------

    def test_missing_reports_gaps_a_partial_run_leaves(self):
        self.init_batch()
        joined = self.missing_text()
        self.assertIn("issue 1 is queued", joined)
        self.assertIn("issue 2 is queued", joined)
        self.claim(1)
        joined = self.missing_text()
        self.assertIn("issue 1 is running", joined)
        self.assertIn("issue 2 is queued", joined)
        self.stop(1, status="awaiting_decision", condition="user picks approach A or B")
        joined = self.missing_text()
        self.assertIn(
            "issue 1 is awaiting_decision (resume condition: user picks approach A or B)",
            joined,
        )
        self.resume(1)
        self.publish(1)
        joined = self.missing_text()
        self.assertIn("issue 1 is published but not done", joined)
        self.assertIn(
            f"ready-to-merge: issue 1 lacks ready-to-merge evidence for ci at {HEAD}",
            joined,
        )
        self.ready_issue(1)
        self.done(1, note="ready-to-merge gate passed")
        joined = self.missing_text()
        self.assertNotIn("issue 1 is published", joined)
        self.assertNotIn("ready-to-merge: issue 1", joined)
        self.assertIn("issue 2 is queued", joined)
        self.skip(2, reason="excluded by a label")
        report = self.missing_report(expect=0)
        self.assertTrue(report["complete"])
        self.assertEqual(report["missing"], [])
        self.assertEqual(report["issues"], {"1": "done", "2": "skipped"})

    def test_missing_reports_missing_publication_fields_in_a_corrupt_log(self):
        self.init_batch()
        self.claim(1)
        path = self.root / "owner" / "repo" / BATCH / "events.jsonl"
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "at": "2026-01-01T00:00:00Z",
                        "event": "publish",
                        "issue": 1,
                    }
                )
                + "\n"
            )
        joined = self.missing_text()
        self.assertIn("issue 1 publication is missing PR URL or head", joined)
        self.assertIn("issue 1 is published but not done", joined)


    # -- queued stops for dependencies and overlapping PRs -----------------

    def test_stop_queued_issue_with_pr_resume_condition_and_resume_to_queued(self):
        self.init_batch(issues=(1, 2), cap=2)
        self.claim(1)
        self.publish(1, pr=PR, head=HEAD)
        condition = f"PR {PR} is merged"
        self.stop(2, status="blocked", condition=condition)
        shown = json.loads(self.run_cli("show").stdout)
        issue = shown["issues"]["2"]
        self.assertEqual(issue["status"], "blocked")
        self.assertEqual(issue["stopped_from"], "queued")
        self.assertEqual(issue["resume_condition"], condition)
        self.assertIsNone(issue["task"])
        self.assertIsNone(issue["claimed_by"])
        missing = json.loads(self.run_cli("missing", expect=1).stdout)
        self.assertIn(
            f"issue 2 is blocked (resume condition: {condition})",
            missing["missing"],
        )
        self.assertNotIn("issue 2 claim has no task", missing["missing"])
        # A stopped queued issue cannot be claimed or stopped again.
        self.claim(2, expect=2)
        self.stop(2, status="blocked", condition=condition, expect=2)
        self.resume(2)
        after_resume = json.loads(self.run_cli("show").stdout)
        issue = after_resume["issues"]["2"]
        self.assertEqual(issue["status"], "queued")
        self.assertIsNone(issue["stopped_from"])
        self.assertEqual(issue["last_resume_condition"], condition)
        self.claim(2)
        self.assertEqual(
            json.loads(self.run_cli("show").stdout)["issues"]["2"]["status"],
            "running",
        )


if __name__ == "__main__":
    unittest.main()
