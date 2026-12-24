import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("task_state.py").resolve()
REPO = "owner/repo"
TASK = "issue-1"
BASE = "a" * 40
SNAP = "b" * 40
TREE = "c" * 40
OTHER_TREE = "d" * 40
FINAL = "e" * 40
S1 = "1" * 40
S2 = "2" * 40
RUN_BLOCK = """```text
AGENT-KIT-RUN
task: implement issue 1
session: conv_1 title implement-1 worktree .worktrees/issue-1
agent: builder id abc v1
agent-kit: 1234567 dirty=false
intended: build = opencode-native opencode-go/deepseek effort high vendor deepseek
resolved: opencode-native opencode-go/deepseek effort high
usage: opencode-go/deepseek=unpriced (10 tokens: 5 in, 5 out, 0 cache read)
mismatch: none
procedure: skills/implement/SKILL.md at %s
repo: /repo base %s head none
refs: fetched; head verified via git
corrections: none
base-checkout: unchanged
escalations: none
END-AGENT-KIT-RUN
```""" % (BASE, BASE)


class TaskStateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "tasks"

    def run_cli(self, subcommand, *args, stdin=None, expect=0):
        command = [
            sys.executable,
            str(SCRIPT),
            subcommand,
            "--root",
            str(self.root),
            "--repo",
            REPO,
            "--task",
            TASK,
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

    def init_task(self):
        self.run_cli("init", "--base-branch", "main", "--base-sha", BASE)

    def freeze_task(self):
        self.run_cli(
            "freeze-issue",
            "--input",
            "-",
            "--source",
            "https://example.invalid/issues/1",
            "--comment",
            "cmt_1",
            stdin="Issue title\n\nIssue body\n\nComment cmt_1\n",
        )

    def prelude(self):
        self.init_task()
        self.freeze_task()
        for phase in ("implement", "review", "validate", "publish"):
            self.run_cli(
                "procedure",
                "--phase",
                phase,
                "--path",
                f"skills/{phase}/SKILL.md",
                "--repo-commit",
                BASE,
            )

    @staticmethod
    def block(session, agent, escalations="none", head="none", corrections="none"):
        return (
            RUN_BLOCK.replace("session: conv_1 ", f"session: {session} ")
            .replace("agent: builder id", f"agent: {agent} id")
            .replace("escalations: none", f"escalations: {escalations}")
            .replace("head none", f"head {head}")
            .replace("corrections: none", f"corrections: {corrections}")
        )

    def dispatch(self, session, agent, phase, expect=0):
        return self.run_cli(
            "dispatch",
            "--session",
            session,
            "--agent",
            agent,
            "--phase",
            phase,
            "--title",
            f"{phase}-{session}",
            expect=expect,
        )

    def record(self, session, agent, verdict, expect=0, **block):
        return self.run_cli(
            "run",
            "--verdict",
            verdict,
            "--input",
            "-",
            stdin=self.block(session, agent, **block),
            expect=expect,
        )

    def session(self, phase, session, agent, verdict, **block):
        self.dispatch(session, agent, phase)
        self.record(session, agent, verdict, **block)

    def check(self, phase, exit_status, head=None, command="cargo test", expected=None):
        args = ["--phase", phase, "--command", command, "--exit", str(exit_status)]
        if expected is not None:
            args += ["--expect", str(expected)]
        if head:
            args += ["--head", head]
        self.run_cli("check", *args)

    def escalate(self, trigger, source="builder", target="builder-strong"):
        self.run_cli(
            "escalation", "--from", source, "--to", target, "--trigger", trigger
        )

    def finish(self, reviewed_head=SNAP):
        self.run_cli("head", "--sha", FINAL, "--tree", TREE)
        return self.run_cli(
            "publish",
            "--pr",
            "https://example.invalid/pull/2",
            "--published-head",
            "f" * 40,
            "--published-tree",
            TREE,
            "--reviewed-head",
            reviewed_head,
            "--reviewed-tree",
            TREE,
        )

    def full_task(self, validate=True):
        """Every session of a task with one fix cycle and one escalation."""
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 0, head=S1)
        self.session("review", "conv_2", "critic", "REQUEST_CHANGES", head=S1)
        self.escalate("blocking-finding")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: blocking-finding",
        )
        self.check("implement", 0, head=SNAP)
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        if validate:
            self.check("validate", 0, command="deploy dev-1")
            self.session("validate", "conv_5", "builder", "DONE", head=SNAP)
        self.finish()

    def report(self, expect=None):
        process = self.run_cli("missing", expect=expect)
        return json.loads(process.stdout)

    def missing_text(self):
        result = self.report(expect=1)
        self.assertFalse(result["complete"])
        return "\n".join(result["missing"])

    def assert_complete(self):
        result = self.report()
        self.assertTrue(result["complete"], result)
        self.assertEqual(result["missing"], [])

    # -- the complete flow ----------------------------------------------------

    def test_full_task_with_every_session_is_complete(self):
        self.full_task()
        self.assert_complete()
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(
            [(run["phase"], run["verdict"]) for run in shown["runs"]],
            [
                ("implement", "DONE"),
                ("review", "REQUEST_CHANGES"),
                ("implement", "DONE"),
                ("review", "APPROVE"),
                ("validate", "DONE"),
            ],
        )
        self.assertEqual(len(shown["dispatches"]), 5)
        self.assertEqual(shown["base"], {"branch": "main", "sha": BASE})
        self.assertEqual(shown["issue"]["comments"], ["cmt_1"])
        self.assertEqual(
            shown["issue"]["sha256"],
            hashlib.sha256(b"Issue title\n\nIssue body\n\nComment cmt_1\n").hexdigest(),
        )
        self.assertEqual(shown["procedures"]["publish"]["repo_commit"], BASE)
        self.assertEqual(shown["escalations"][0]["trigger"], "blocking-finding")
        self.assertEqual(shown["head"], {"sha": FINAL, "tree": TREE})
        self.assertTrue(shown["publish"]["tree_match"])

    def test_full_task_without_validation_is_complete(self):
        self.full_task(validate=False)
        self.assert_complete()

    def test_missing_on_partial_task(self):
        self.init_task()
        result = self.report(expect=1)
        self.assertFalse(result["reached_pr"])
        joined = "\n".join(result["missing"])
        for needle in (
            "frozen issue",
            "check command",
            "worker run record",
            "implementer (implement) session",
            "critic (review) session",
            "final head",
            "publication",
        ):
            self.assertIn(needle, joined)

    # -- dispatch and run records ---------------------------------------------

    def test_critics_exact_sequence_is_incomplete(self):
        """builder, blocking-finding escalation, builder-strong, one critic."""
        self.prelude()
        self.check("implement", 0)
        self.session("implement", "conv_1", "builder", "DONE")
        self.escalate("blocking-finding")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: blocking-finding",
        )
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        self.finish()
        self.assertIn(
            "blocking-finding needs a review session dispatched before it "
            "with verdict REQUEST_CHANGES",
            self.missing_text(),
        )

    def test_dispatched_session_without_run_record_is_missing(self):
        self.full_task()
        self.dispatch("conv_6", "critic-alt", "review")
        self.assertIn(
            "run record for dispatched review session conv_6 (critic-alt)",
            self.missing_text(),
        )

    def test_dispatched_validate_session_needs_its_run(self):
        self.full_task(validate=False)
        self.check("validate", 0, command="deploy dev-1")
        self.dispatch("conv_5", "builder", "validate")
        self.assertIn("run record for dispatched validate session conv_5", self.missing_text())

    def test_run_record_needs_a_dispatch_and_matching_agent(self):
        self.init_task()
        process = self.record("conv_9", "builder", "DONE", expect=2)
        self.assertIn("no dispatch record", process.stderr)
        self.dispatch("conv_9", "builder", "implement")
        process = self.record("conv_9", "builder-strong", "DONE", expect=2)
        self.assertIn("does not match the dispatched agent", process.stderr)
        self.record("conv_9", "builder", "DONE")

    def test_verdict_must_fit_the_phase(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        self.dispatch("conv_2", "critic", "review")
        self.record("conv_1", "builder", "APPROVE", expect=2)
        self.record("conv_2", "critic", "DONE", expect=2)
        self.record("conv_2", "critic", "approve", expect=2)
        self.run_cli("run", "--input", "-", stdin=self.block("conv_2", "critic"), expect=2)
        self.record("conv_1", "builder", "BLOCKED")
        self.record("conv_2", "critic", "BLOCKED")

    def test_dispatch_is_idempotent_per_session(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        self.dispatch("conv_1", "builder", "implement")
        self.dispatch("conv_1", "builder", "review", expect=2)
        self.dispatch("conv_1", "critic", "implement", expect=2)
        self.dispatch("conv 1", "builder", "implement", expect=2)
        self.run_cli(
            "dispatch", "--session", "conv_2", "--agent", "builder", "--phase",
            "publish", "--title", "x", expect=2,
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"].count("dispatch"), 1)

    def test_missing_requires_implementer_and_critic_sessions(self):
        self.init_task()
        self.session("implement", "conv_1", "builder", "DONE")
        joined = self.missing_text()
        self.assertIn("critic (review) session", joined)
        self.assertNotIn("implementer (implement) session", joined)

    # -- ordering and verdicts --------------------------------------------------

    def test_last_review_must_approve(self):
        self.prelude()
        self.check("implement", 0)
        self.session("implement", "conv_1", "builder", "DONE")
        self.session("review", "conv_2", "critic", "APPROVE", head=SNAP)
        self.session("review", "conv_3", "critic", "REQUEST_CHANGES", head=SNAP)
        self.finish()
        self.assertIn("APPROVE verdict from the last review session conv_3", self.missing_text())

    def test_blocked_review_corrected_to_approve_counts(self):
        self.prelude()
        self.check("implement", 0)
        self.session("implement", "conv_1", "builder", "DONE")
        self.session("review", "conv_2", "critic", "BLOCKED", head=SNAP)
        self.assertIn("APPROVE verdict", self.missing_text())
        self.record(
            "conv_2", "critic", "APPROVE", head=SNAP, corrections="1: wrong head SHA"
        )
        self.finish()
        self.assert_complete()

    def test_implement_turn_after_the_approval_needs_a_new_review(self):
        self.prelude()
        self.check("implement", 0)
        self.session("implement", "conv_1", "builder", "DONE")
        self.session("review", "conv_2", "critic", "APPROVE", head=SNAP)
        self.record("conv_1", "builder", "DONE", corrections="1: late fix")
        self.finish()
        self.assertIn("review session after the final implement run record", self.missing_text())

    def test_approving_review_must_cover_the_reviewed_head(self):
        self.prelude()
        self.check("implement", 0)
        self.session("implement", "conv_1", "builder", "DONE")
        self.session("review", "conv_2", "critic", "APPROVE", head=S1)
        self.finish(reviewed_head=SNAP)
        self.assertIn(
            "approving review run record's `repo:` head equals the publication's "
            "reviewed head",
            self.missing_text(),
        )

    def test_check_failing_needs_a_failed_check_before_it(self):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 0)
        self.escalate("check-failing")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: check-failing",
        )
        self.check("implement", 1)
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        self.finish()
        self.assertIn(
            "check-failing needs a failed implement check recorded before it",
            self.missing_text(),
        )

    def test_check_failing_with_a_failed_check_is_complete(self):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 124)
        self.escalate("check-failing")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: check-failing",
        )
        self.check("implement", 0)
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        self.finish()
        self.assert_complete()

    def second_fix_cycle_task(self, before):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        before()
        self.escalate("second-fix-cycle")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: second-fix-cycle",
        )
        self.check("implement", 0)
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        self.finish()

    def test_second_fix_cycle_needs_two_triggers(self):
        self.second_fix_cycle_task(
            lambda: self.session("review", "conv_2", "critic", "REQUEST_CHANGES", head=S1)
        )
        self.assertIn("second-fix-cycle needs two fix-cycle triggers", self.missing_text())

    def test_second_fix_cycle_failed_checks_at_one_head_count_once(self):
        def before():
            self.check("implement", 1, head=S1)
            self.check("implement", 1, head=S1, command="cargo clippy")
        self.second_fix_cycle_task(before)
        self.assertIn("second-fix-cycle needs two fix-cycle triggers", self.missing_text())

    def test_second_fix_cycle_with_two_triggers_is_complete(self):
        def before():
            self.check("implement", 1, head=S1)
            self.session("review", "conv_2", "critic", "REQUEST_CHANGES", head=S2)
        self.second_fix_cycle_task(before)
        self.assert_complete()

    def test_second_fix_cycle_with_failed_checks_at_two_heads_is_complete(self):
        def before():
            self.check("implement", 1, head=S1)
            self.check("implement", 2, head=S2)
        self.second_fix_cycle_task(before)
        self.assert_complete()

    def test_hard_at_intake_needs_no_earlier_evidence(self):
        self.prelude()
        self.escalate("hard-at-intake")
        self.session(
            "implement",
            "conv_1",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: hard-at-intake",
        )
        self.check("implement", 0)
        self.session("review", "conv_2", "critic-alt", "APPROVE", head=SNAP)
        self.finish()
        self.assert_complete()

    # -- validation -------------------------------------------------------------

    def test_validate_check_needs_a_validate_session(self):
        self.full_task(validate=False)
        self.check("validate", 0, command="deploy dev-1")
        self.assertIn("validate session (validate checks are recorded)", self.missing_text())

    def test_validate_session_needs_a_validate_check(self):
        self.full_task(validate=False)
        self.session("validate", "conv_5", "builder", "DONE", head=SNAP)
        self.assertIn(
            "validate check or operator-validation record (a validate session is recorded)",
            self.missing_text(),
        )

    # -- operator-run validation ----------------------------------------------

    def operator_validation(
        self, command="deploy dev-1", exit_status=0, head=SNAP, note=None, expect=0
    ):
        args = [
            "operator-validation",
            "--command",
            command,
            "--exit",
            str(exit_status),
            "--head",
            head,
        ]
        if note is not None:
            args += ["--note", note]
        return self.run_cli(*args, expect=expect)

    def test_operator_validation_is_recorded_as_its_own_event(self):
        self.init_task()
        self.operator_validation(
            command="deploy dev-1", exit_status=0, head=SNAP, note="ran by hand"
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"].count("operator-validation"), 1)
        self.assertEqual(shown["checks"], [])
        self.assertEqual(
            shown["operator_validations"],
            [
                {
                    "seq": 2,
                    "at": shown["operator_validations"][0]["at"],
                    "role": "operator",
                    "command": "deploy dev-1",
                    "exit": 0,
                    "head": SNAP,
                    "note": "ran by hand",
                }
            ],
        )

    def test_operator_validation_refuses_bad_input(self):
        self.operator_validation(head=SNAP, expect=2)
        self.init_task()
        self.operator_validation(command="", head=SNAP, expect=2)
        self.operator_validation(command="   ", head=SNAP, expect=2)
        self.operator_validation(head="not-a-sha", expect=2)
        self.operator_validation(note="", expect=2)
        self.operator_validation(note="   ", expect=2)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["operator_validations"], [])

    def test_operator_validation_satisfies_a_validate_session(self):
        self.full_task(validate=False)
        self.session("validate", "conv_5", "builder", "DONE", head=SNAP)
        self.assertIn("operator-validation record", self.missing_text())
        self.operator_validation(exit_status=0, head=SNAP, note="ran by hand")
        self.assert_complete()

    def test_validate_checks_still_need_a_validate_session(self):
        self.full_task(validate=False)
        self.check("validate", 0, command="deploy dev-1")
        self.operator_validation()
        self.assertIn(
            "validate session (validate checks are recorded)", self.missing_text()
        )

    # -- escalation records -----------------------------------------------------

    def test_escalation_needs_a_target_session_listing_it(self):
        self.prelude()
        self.check("implement", 0)
        self.session("implement", "conv_1", "builder", "DONE")
        self.session("review", "conv_2", "critic", "REQUEST_CHANGES", head=S1)
        self.escalate("blocking-finding")
        joined = self.missing_text()
        self.assertIn("no implement session for builder-strong dispatched after it", joined)
        self.assertIn("is not in a builder-strong run record's escalations", joined)

    def test_target_dispatched_before_the_escalation_does_not_count(self):
        self.prelude()
        self.dispatch("conv_3", "builder-strong", "implement")
        self.escalate("hard-at-intake")
        self.record(
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: hard-at-intake",
        )
        self.assertIn(
            "no implement session for builder-strong dispatched after it",
            self.missing_text(),
        )

    def test_escalation_field_without_record_is_missing(self):
        self.prelude()
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: hard-at-intake",
        )
        self.assertIn(
            "lists escalation builder -> builder-strong: hard-at-intake "
            "with no escalation record",
            self.missing_text(),
        )

    def test_escalation_trigger_must_agree(self):
        self.prelude()
        self.escalate("hard-at-intake")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: blocking-finding",
        )
        joined = self.missing_text()
        self.assertIn("with no escalation record", joined)
        self.assertIn("is not in a builder-strong run record's escalations", joined)

    def test_updated_run_record_supplies_the_escalation(self):
        self.prelude()
        self.escalate("hard-at-intake")
        self.session("implement", "conv_3", "builder-strong", "DONE")
        self.assertIn("escalations field", self.missing_text())
        self.record(
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: hard-at-intake",
        )
        self.assertNotIn("escalation", self.missing_text())

    # -- parsing and other commands ----------------------------------------------

    def test_run_parsing_rejects_bad_blocks(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        missing_usage = RUN_BLOCK.replace(
            "usage: opencode-go/deepseek=unpriced (10 tokens: 5 in, 5 out, 0 cache read)\n",
            "",
        )
        unknown = RUN_BLOCK.replace("mismatch: none", "mismatch: none\nextra: value")
        bad_resolved = RUN_BLOCK.replace(
            "resolved: opencode-native opencode-go/deepseek effort high",
            "resolved: opencode-native",
        )
        bad_escalations = RUN_BLOCK.replace(
            "escalations: none", "escalations: builder to builder-strong"
        )
        for text in (missing_usage, unknown, bad_resolved, bad_escalations):
            self.run_cli("run", "--verdict", "DONE", "--input", "-", stdin=text, expect=2)
        self.run_cli("run", "--verdict", "DONE", expect=2)
        self.run_cli("run", "--verdict", "DONE", "--input", "-", stdin=RUN_BLOCK)

    def test_run_fields_option(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        fields = {
            "task": "implement issue 1",
            "session": "conv_1",
            "agent": "builder id abc v1",
            "agent-kit": "1234567 dirty=false",
            "intended": "build = opencode-native opencode-go/deepseek effort high vendor deepseek",
            "resolved": "opencode-native opencode-go/deepseek effort high",
            "usage": "none",
            "mismatch": "none",
            "procedure": "skills/implement/SKILL.md at %s" % BASE,
            "repo": "/repo base %s head none" % BASE,
            "refs": "fetched",
            "corrections": "none",
            "base-checkout": "unchanged",
            "escalations": "none",
        }
        args = []
        for key, value in fields.items():
            args.extend(["--field", f"{key}={value}"])
        self.run_cli("run", "--verdict", "DONE", *args)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"][0]["resolved"], fields["resolved"])
        self.assertEqual(shown["runs"][0]["phase"], "implement")

    def test_later_run_record_for_a_session_replaces_the_earlier(self):
        self.init_task()
        self.session("implement", "conv_1", "builder", "BLOCKED")
        self.record("conv_1", "builder", "DONE", corrections="1: wrong base SHA in packet")
        self.session("review", "conv_2", "critic", "APPROVE")
        runs = json.loads(self.run_cli("show").stdout)["runs"]
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0]["corrections"], "1: wrong base SHA in packet")
        self.assertEqual(runs[0]["verdict"], "DONE")
        self.assertEqual(runs[0]["updates"], 1)
        self.assertTrue(runs[1]["session"].startswith("conv_2 "))

    def test_publish_tree_mismatch_exits_one_and_is_reported(self):
        self.prelude()
        self.run_cli("head", "--sha", FINAL, "--tree", TREE)
        result = json.loads(
            self.run_cli(
                "publish",
                "--pr",
                "https://example.invalid/pull/2",
                "--published-head",
                FINAL,
                "--published-tree",
                OTHER_TREE,
                "--reviewed-head",
                SNAP,
                "--reviewed-tree",
                TREE,
                expect=1,
            ).stdout
        )
        self.assertFalse(result["tree_match"])
        shown = json.loads(self.run_cli("show").stdout)
        self.assertFalse(shown["publish"]["tree_match"])
        self.assertIn("published tree equals reviewed tree", self.missing_text())

    def test_freeze_idempotent_and_immutable(self):
        self.init_task()
        self.freeze_task()
        self.freeze_task()
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"].count("issue"), 1)
        self.run_cli(
            "freeze-issue",
            "--input",
            "-",
            stdin="different text",
            expect=2,
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"].count("issue"), 1)

    def test_bad_names_and_uninitialized(self):
        bad_task = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "init",
                "--root",
                str(self.root),
                "--repo",
                REPO,
                "--task",
                "../escape",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad_task.returncode, 2)
        bad_repo = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "init",
                "--root",
                str(self.root),
                "--repo",
                "a/b/c",
                "--task",
                TASK,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad_repo.returncode, 2)
        self.run_cli("show", expect=2)

    def test_duplicate_init_and_base_refused(self):
        self.init_task()
        self.run_cli("init", expect=2)
        self.run_cli("base", "--branch", "main", "--sha", BASE, expect=2)

    def test_missing_on_uninitialized_task_is_an_error(self):
        process = self.run_cli("missing", expect=2)
        self.assertIn("not initialized", process.stderr)

    def test_state_dirs_do_not_collide(self):
        def init(repo):
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "init",
                    "--root",
                    str(self.root),
                    "--repo",
                    repo,
                    "--task",
                    TASK,
                ],
                capture_output=True,
                text=True,
                check=True,
            )

        init("a-b/c")
        init("a/b-c")
        self.assertTrue((self.root / "a-b" / "c" / TASK / "events.jsonl").is_file())
        self.assertTrue((self.root / "a" / "b-c" / TASK / "events.jsonl").is_file())
        self.init_task()
        self.assertTrue((self.root / "owner" / "repo" / TASK / "events.jsonl").is_file())

    def test_check_deferred_and_publish_phase(self):
        self.init_task()
        self.run_cli(
            "check",
            "--phase",
            "validate",
            "--command",
            "make test-linux",
            "--deferred",
            "no linux builder reachable",
        )
        self.run_cli(
            "check", "--phase", "publish", "--command", "git diff --check", "--exit", "0"
        )
        self.run_cli("check", "--command", "x", "--exit", "0", "--deferred", "y", expect=2)
        self.run_cli("check", "--command", "x", expect=2)
        self.run_cli("check", "--phase", "deploy", "--command", "x", "--exit", "0", expect=2)
        checks = json.loads(self.run_cli("show").stdout)["checks"]
        self.assertEqual(checks[0]["deferred"], "no linux builder reachable")
        self.assertNotIn("exit", checks[0])
        self.assertEqual(checks[1]["phase"], "publish")
        self.assertEqual(checks[1]["exit"], 0)
        missing = json.loads(self.run_cli("missing", expect=1).stdout)["missing"]
        self.assertFalse(any(item.startswith("check") for item in missing), missing)

    def test_only_deferred_checks_are_missing_an_exit_status(self):
        self.init_task()
        self.run_cli("check", "--command", "make test", "--deferred", "not run")
        missing = json.loads(self.run_cli("missing", expect=1).stdout)["missing"]
        self.assertIn("check command and exit status", missing)

    def test_check_records_expected_and_passed(self):
        self.init_task()
        self.check("implement", 1, command="false")
        self.check("implement", 1, command="git diff --quiet", expected=1)
        self.check("implement", 0, command="grep -q needle", expected=1)
        self.check("implement", 0, command="true", expected=0)
        self.run_cli(
            "check", "--command", "make deploy", "--deferred", "no host reachable"
        )
        shown = json.loads(self.run_cli("show").stdout)["checks"]
        self.assertEqual(
            [
                (check["exit"], check["expected"], check["passed"])
                for check in shown[:4]
            ],
            [
                (1, 0, False),
                (1, 1, True),
                (0, 1, False),
                (0, 0, True),
            ],
        )
        self.assertFalse(shown[4]["passed"])
        self.assertNotIn("exit", shown[4])
        self.assertNotIn("expected", shown[4])
        events = [
            json.loads(line)
            for line in (
                self.root / "owner" / "repo" / TASK / "events.jsonl"
            ).read_text(encoding="utf-8").splitlines()
        ]
        checks = [event for event in events if event["event"] == "check"]
        self.assertEqual(checks[1]["exit"], 1)
        self.assertEqual(checks[1]["expected"], 1)
        self.assertTrue(checks[1]["passed"])
        self.assertEqual(checks[2]["expected"], 1)
        self.assertFalse(checks[2]["passed"])
        self.assertFalse(checks[4]["passed"])

    def test_check_agent_must_be_exactly_a_dispatched_agent(self):
        self.init_task()
        self.dispatch("conv_1", "builder-strong", "implement")
        self.run_cli(
            "check",
            "--phase",
            "implement",
            "--agent",
            "builder-strong",
            "--command",
            "true",
            "--exit",
            "0",
        )
        process = self.run_cli(
            "check",
            "--phase",
            "implement",
            "--agent",
            "builder",
            "--command",
            "false",
            "--exit",
            "1",
            expect=2,
        )
        self.assertIn("not the agent of a dispatched session", process.stderr)
        shown = json.loads(self.run_cli("show").stdout)["checks"]
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0]["agent"], "builder-strong")

    def test_check_refuses_empty_agent(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        process = self.run_cli(
            "check",
            "--agent",
            "",
            "--command",
            "true",
            "--exit",
            "0",
            expect=2,
        )
        self.assertIn(
            "--agent '' is not the agent of a dispatched session", process.stderr
        )
        shown = json.loads(self.run_cli("show").stdout)["checks"]
        self.assertEqual(shown, [])

    def test_check_session_derives_agent_phase_and_session(self):
        self.init_task()
        self.dispatch("conv_1", "builder-strong", "implement")
        self.run_cli(
            "check",
            "--session",
            "conv_1",
            "--command",
            "cargo test",
            "--exit",
            "0",
        )
        self.run_cli(
            "check",
            "--session",
            "conv_1",
            "--agent",
            "builder-strong",
            "--phase",
            "implement",
            "--command",
            "cargo clippy",
            "--exit",
            "1",
        )
        shown = json.loads(self.run_cli("show").stdout)["checks"]
        self.assertEqual(
            [
                (check["command"], check["agent"], check["phase"], check["session"])
                for check in shown
            ],
            [
                ("cargo test", "builder-strong", "implement", "conv_1"),
                ("cargo clippy", "builder-strong", "implement", "conv_1"),
            ],
        )

    def test_check_session_must_be_dispatched_and_agree(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        process = self.run_cli(
            "check",
            "--session",
            "conv_missing",
            "--command",
            "x",
            "--exit",
            "0",
            expect=2,
        )
        self.assertIn("has no dispatch record", process.stderr)
        process = self.run_cli(
            "check",
            "--session",
            "conv_1",
            "--agent",
            "builder-strong",
            "--command",
            "x",
            "--exit",
            "0",
            expect=2,
        )
        self.assertIn("does not match the dispatched agent", process.stderr)
        process = self.run_cli(
            "check",
            "--session",
            "conv_1",
            "--phase",
            "review",
            "--command",
            "x",
            "--exit",
            "0",
            expect=2,
        )
        self.assertIn("does not match the dispatched phase", process.stderr)
        self.run_cli(
            "check", "--session", "conv 1", "--command", "x", "--exit", "0", expect=2
        )
        shown = json.loads(self.run_cli("show").stdout)["checks"]
        self.assertEqual(shown, [])

    def test_check_without_agent_or_session_still_works(self):
        self.init_task()
        self.run_cli(
            "check",
            "--phase",
            "publish",
            "--command",
            "git diff --check",
            "--exit",
            "0",
        )
        self.run_cli("check", "--command", "make test", "--exit", "0")
        shown = json.loads(self.run_cli("show").stdout)["checks"]
        self.assertEqual(
            [(check["command"], check.get("phase")) for check in shown],
            [("git diff --check", "publish"), ("make test", None)],
        )
        self.assertNotIn("agent", shown[0])
        self.assertNotIn("session", shown[0])

    def test_expect_with_deferred_is_refused(self):
        self.init_task()
        self.run_cli(
            "check",
            "--command",
            "make test",
            "--deferred",
            "not run",
            "--expect",
            "1",
            expect=2,
        )
        self.run_cli("check", "--command", "make test", "--expect", "1", expect=2)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["checks"], [])

    def test_check_failing_trigger_uses_passed(self):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 1, expected=1)
        self.escalate("check-failing")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: check-failing",
        )
        self.check("implement", 0)
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        self.finish()
        self.assertIn(
            "check-failing needs a failed implement check recorded before it",
            self.missing_text(),
        )

    def test_check_failing_trigger_counts_exit_not_matching_expected(self):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 1, expected=2)
        self.escalate("check-failing")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: check-failing",
        )
        self.check("implement", 0)
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        self.finish()
        self.assert_complete()

    def test_old_check_records_without_expected_replay(self):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        log = self.root / "owner" / "repo" / TASK / "events.jsonl"
        with log.open("a", encoding="utf-8") as handle:
            for record in (
                {
                    "at": "2026-01-01T00:00:00Z",
                    "event": "check",
                    "command": "old passing check",
                    "exit": 0,
                    "phase": "implement",
                },
                {
                    "at": "2026-01-01T00:00:01Z",
                    "event": "check",
                    "command": "old failing check",
                    "exit": 1,
                    "phase": "implement",
                },
                {
                    "at": "2026-01-01T00:00:02Z",
                    "event": "check",
                    "command": "old deferred check",
                    "deferred": "no host",
                    "phase": "implement",
                },
            ):
                handle.write(json.dumps(record) + "\n")
        shown = json.loads(self.run_cli("show").stdout)["checks"]
        self.assertEqual(
            [
                (check["command"], check.get("expected"), check["passed"])
                for check in shown[:3]
            ],
            [
                ("old passing check", 0, True),
                ("old failing check", 0, False),
                ("old deferred check", None, False),
            ],
        )
        self.assertNotIn("expected", shown[2])
        self.escalate("check-failing")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: check-failing",
        )
        self.check("implement", 0)
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        self.finish()
        self.assert_complete()

    def test_procedure_repo_commit_must_be_a_sha(self):
        self.init_task()
        self.run_cli(
            "procedure",
            "--phase",
            "implement",
            "--path",
            "skills/implement/SKILL.md",
            "--repo-commit",
            "main",
            expect=2,
        )

    def test_inputs_copies_the_frozen_issue_for_workers(self):
        self.init_task()
        self.run_cli("inputs", "--dir", str(Path(self.temp.name) / "x.inputs"), expect=2)
        self.freeze_task()
        inputs = Path(self.temp.name) / "checkout" / ".worktrees" / "issue-1.inputs"
        result = json.loads(self.run_cli("inputs", "--dir", str(inputs)).stdout)
        copy = inputs / "issue.md"
        self.assertEqual(result["file"], str(copy.resolve()))
        self.assertEqual(result["sha256"], hashlib.sha256(copy.read_bytes()).hexdigest())
        self.run_cli("inputs", "--dir", str(inputs))
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"].count("inputs"), 1)
        self.assertEqual(shown["inputs"]["sha256"], shown["issue"]["sha256"])
        copy.write_text("tampered")
        self.run_cli("inputs", "--dir", str(inputs), expect=2)

    # -- shared git hooks outcomes ---------------------------------------------

    def hooks(self, step, worktree, *changed, expect=0):
        args = ["--step", step, "--worktree", worktree]
        if changed:
            for path in changed:
                args += ["--changed", path]
        else:
            args.append("--unchanged")
        return self.run_cli("hooks", *args, expect=expect)

    def test_hooks_records_unchanged_and_changed_outcomes(self):
        self.init_task()
        self.hooks("warm-up", ".worktrees/issue-1")
        self.hooks(
            "commit",
            ".worktrees/issue-1",
            ".git/hooks/pre-commit",
            ".git/hooks/pre-push",
            ".git/hooks/pre-commit",
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(
            [
                (item["step"], item["worktree"], item["outcome"], item["changed"])
                for item in shown["hooks"]
            ],
            [
                ("warm-up", ".worktrees/issue-1", "unchanged", []),
                (
                    "commit",
                    ".worktrees/issue-1",
                    "changed",
                    [".git/hooks/pre-commit", ".git/hooks/pre-push"],
                ),
            ],
        )
        self.assertEqual(shown["events"].count("hooks"), 2)

    def test_hooks_keeps_every_step_and_worktree_in_order(self):
        self.init_task()
        self.hooks("warm-up", ".worktrees/issue-1", ".git/hooks/pre-commit")
        self.hooks("warm-up", ".worktrees/issue-1-review-1")
        self.hooks("warm-up", ".worktrees/issue-1-validate-1")
        self.hooks("commit", ".worktrees/issue-1")
        shown = json.loads(self.run_cli("show").stdout)["hooks"]
        self.assertEqual(
            [(item["step"], item["worktree"], item["outcome"]) for item in shown],
            [
                ("warm-up", ".worktrees/issue-1", "changed"),
                ("warm-up", ".worktrees/issue-1-review-1", "unchanged"),
                ("warm-up", ".worktrees/issue-1-validate-1", "unchanged"),
                ("commit", ".worktrees/issue-1", "unchanged"),
            ],
        )
        self.assertEqual(
            [item["seq"] for item in shown], sorted(item["seq"] for item in shown)
        )

    def test_hooks_refuses_bad_input(self):
        self.run_cli(
            "hooks", "--step", "warm-up", "--worktree", "w", "--unchanged", expect=2
        )
        self.init_task()
        refused = (
            ("--step", "warm-up", "--worktree", "w"),
            ("--step", "warm-up", "--worktree", "w", "--unchanged", "--changed", "x"),
            ("--step", "warm-up", "--worktree", "w", "--changed", ""),
            ("--step", "warm-up", "--worktree", "w", "--changed", "  "),
            ("--step", "warm-up", "--worktree", " ", "--unchanged"),
            ("--step", "push", "--worktree", "w", "--unchanged"),
            ("--worktree", "w", "--unchanged"),
            ("--step", "commit", "--unchanged"),
        )
        for args in refused:
            with self.subTest(args=args):
                self.run_cli("hooks", *args, expect=2)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["hooks"], [])
        self.assertNotIn("hooks", shown["events"])

    def test_hooks_records_do_not_change_missing(self):
        self.full_task()
        self.assert_complete()
        self.hooks("warm-up", ".worktrees/issue-1", ".git/hooks/pre-commit")
        self.hooks("commit", ".worktrees/issue-1")
        self.assert_complete()



if __name__ == "__main__":
    unittest.main()
