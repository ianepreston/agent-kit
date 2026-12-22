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

    def record_session(self, phase, session, agent, escalations="none"):
        block = (
            RUN_BLOCK.replace("session: conv_1 ", f"session: {session} ")
            .replace("agent: builder id", f"agent: {agent} id")
            .replace("escalations: none", f"escalations: {escalations}")
        )
        self.run_cli("run", "--phase", phase, "--input", "-", stdin=block)

    def record_full_task(self, validate=True):
        """Everything a published task with one escalation must record."""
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
        self.run_cli(
            "check", "--phase", "implement", "--command", "cargo test", "--exit", "0"
        )
        self.record_run()
        self.record_session("review", "conv_2", "critic")
        self.run_cli(
            "escalation",
            "--from",
            "builder",
            "--to",
            "builder-strong",
            "--trigger",
            "blocking-finding",
        )
        self.record_session(
            "implement",
            "conv_3",
            "builder-strong",
            "builder -> builder-strong: blocking-finding",
        )
        self.record_session("review", "conv_4", "critic-alt")
        if validate:
            self.run_cli(
                "check",
                "--phase",
                "validate",
                "--command",
                "deploy dev-1",
                "--exit",
                "0",
            )
            self.record_session("validate", "conv_5", "builder")
        self.run_cli("head", "--sha", FINAL, "--tree", TREE)
        self.run_cli(
            "publish",
            "--pr",
            "https://example.invalid/pull/2",
            "--published-head",
            FINAL,
            "--published-tree",
            TREE,
            "--reviewed-head",
            SNAP,
            "--reviewed-tree",
            TREE,
        )

    def missing_list(self, expect=1):
        return json.loads(self.run_cli("missing", expect=expect).stdout)["missing"]

    def record_run(self):
        self.run_cli("run", "--phase", "implement", "--input", "-", stdin=RUN_BLOCK)

    def test_full_flow_and_missing(self):
        self.init_task()
        self.freeze_task()
        for phase, path in (
            ("implement", "skills/implement/SKILL.md"),
            ("review", "skills/review/SKILL.md"),
            ("validate", "skills/validate/SKILL.md"),
            ("publish", "skills/publish/SKILL.md"),
        ):
            self.run_cli(
                "procedure",
                "--phase",
                phase,
                "--path",
                path,
                "--repo-commit",
                BASE,
            )
        self.run_cli(
            "check",
            "--phase",
            "implement",
            "--command",
            "cargo test",
            "--exit",
            "0",
            "--timeout",
            "1800",
            "--agent",
            "builder",
            "--head",
            SNAP,
        )
        self.record_run()
        self.run_cli(
            "escalation",
            "--from",
            "builder",
            "--to",
            "builder-strong",
            "--trigger",
            "blocking-finding",
        )
        self.record_session(
            "implement",
            "conv_2",
            "builder-strong",
            "builder -> builder-strong: blocking-finding",
        )
        self.record_session("review", "conv_3", "critic-alt")
        self.run_cli("head", "--sha", FINAL, "--tree", TREE)
        publish = self.run_cli(
            "publish",
            "--pr",
            "https://example.invalid/pull/2",
            "--published-head",
            "f" * 40,
            "--published-tree",
            TREE,
            "--reviewed-head",
            SNAP,
            "--reviewed-tree",
            TREE,
        )
        self.assertTrue(json.loads(publish.stdout)["tree_match"])

        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["base"], {"branch": "main", "sha": BASE})
        self.assertEqual(shown["issue"]["comments"], ["cmt_1"])
        self.assertEqual(
            shown["issue"]["sha256"],
            hashlib.sha256(
                b"Issue title\n\nIssue body\n\nComment cmt_1\n"
            ).hexdigest(),
        )
        self.assertEqual(shown["procedures"]["publish"]["repo_commit"], BASE)
        self.assertEqual(shown["checks"][0]["command"], "cargo test")
        self.assertEqual(shown["checks"][0]["exit"], 0)
        self.assertEqual(shown["checks"][0]["timeout"], 1800)
        self.assertEqual(shown["runs"][0]["resolved"], "opencode-native opencode-go/deepseek effort high")
        self.assertEqual(shown["escalations"][0]["trigger"], "blocking-finding")
        self.assertEqual(shown["head"], {"sha": FINAL, "tree": TREE})
        self.assertTrue(shown["publish"]["tree_match"])

        missing = json.loads(self.run_cli("missing").stdout)
        self.assertTrue(missing["complete"], missing)
        self.assertTrue(missing["reached_pr"])
        self.assertEqual(missing["missing"], [])

    def test_missing_on_partial_task(self):
        self.init_task()
        result = json.loads(self.run_cli("missing", expect=1).stdout)
        self.assertFalse(result["complete"])
        self.assertFalse(result["reached_pr"])
        joined = "\n".join(result["missing"])
        self.assertIn("frozen issue", joined)
        self.assertIn("check command", joined)
        self.assertIn("worker run record", joined)
        self.assertIn("final head", joined)
        self.assertIn("publication", joined)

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

    def test_publish_tree_mismatch_exits_one_and_is_reported(self):
        self.init_task()
        self.freeze_task()
        self.record_run()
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
        missing = self.run_cli("missing", expect=1).stdout
        self.assertIn("published tree equals reviewed tree", missing)

    def test_run_parsing_rejects_bad_blocks(self):
        self.init_task()
        missing_usage = RUN_BLOCK.replace(
            "usage: opencode-go/deepseek=unpriced (10 tokens: 5 in, 5 out, 0 cache read)\n",
            "",
        )
        self.run_cli(
            "run", "--phase", "implement", "--input", "-", stdin=missing_usage, expect=2
        )
        unknown = RUN_BLOCK.replace("mismatch: none", "mismatch: none\nextra: value")
        self.run_cli(
            "run", "--phase", "implement", "--input", "-", stdin=unknown, expect=2
        )
        bad_resolved = RUN_BLOCK.replace(
            "resolved: opencode-native opencode-go/deepseek effort high",
            "resolved: opencode-native",
        )
        self.run_cli(
            "run", "--phase", "implement", "--input", "-", stdin=bad_resolved, expect=2
        )
        self.run_cli("run", "--phase", "implement", expect=2)
        self.run_cli("run", "--input", "-", stdin=RUN_BLOCK, expect=2)
        self.run_cli(
            "run", "--phase", "publish", "--input", "-", stdin=RUN_BLOCK, expect=2
        )
        bad_escalations = RUN_BLOCK.replace(
            "escalations: none", "escalations: builder to builder-strong"
        )
        self.run_cli(
            "run", "--phase", "implement", "--input", "-", stdin=bad_escalations,
            expect=2,
        )

    def test_run_fields_option(self):
        self.init_task()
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
        self.run_cli("run", "--phase", "implement", *args)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"][0]["resolved"], fields["resolved"])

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

    def test_later_run_record_for_a_session_replaces_the_earlier(self):
        self.init_task()
        self.record_run()
        corrected = RUN_BLOCK.replace(
            "corrections: none", "corrections: 1: wrong base SHA in packet"
        )
        self.run_cli("run", "--phase", "implement", "--input", "-", stdin=corrected)
        other = RUN_BLOCK.replace("session: conv_1 ", "session: conv_2 ")
        self.run_cli("run", "--phase", "review", "--input", "-", stdin=other)
        runs = json.loads(self.run_cli("show").stdout)["runs"]
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0]["corrections"], "1: wrong base SHA in packet")
        self.assertEqual(runs[0]["updates"], 1)
        self.assertTrue(runs[1]["session"].startswith("conv_2 "))

    def test_full_task_with_validation_is_complete(self):
        self.record_full_task()
        result = json.loads(self.run_cli("missing").stdout)
        self.assertTrue(result["complete"], result)
        runs = json.loads(self.run_cli("show").stdout)["runs"]
        self.assertEqual(
            [run["phase"] for run in runs],
            ["implement", "review", "implement", "review", "validate"],
        )

    def test_missing_requires_a_critic_run(self):
        self.init_task()
        self.freeze_task()
        self.record_run()
        missing = self.missing_list()
        self.assertIn("critic (review) run record", missing)
        self.assertNotIn("implementer (implement) run record", missing)

    def test_missing_requires_an_implementer_run(self):
        self.init_task()
        self.record_session("review", "conv_2", "critic")
        self.assertIn("implementer (implement) run record", self.missing_list())

    def test_validate_checks_need_a_validate_run_and_back(self):
        self.init_task()
        self.run_cli(
            "check", "--phase", "validate", "--command", "deploy", "--exit", "0"
        )
        self.assertIn(
            "validate run record (validate checks are recorded)", self.missing_list()
        )
        self.record_session("validate", "conv_5", "builder")
        missing = self.missing_list()
        self.assertFalse(any(item.startswith("validate") for item in missing), missing)

    def test_validate_run_without_validate_check_is_missing(self):
        self.init_task()
        self.record_session("validate", "conv_5", "builder")
        self.assertIn("validate check (a validate run is recorded)", self.missing_list())

    def test_escalation_needs_a_target_run_listing_it(self):
        self.init_task()
        self.record_run()
        self.record_session("review", "conv_2", "critic")
        self.run_cli(
            "escalation",
            "--from",
            "builder",
            "--to",
            "builder-strong",
            "--trigger",
            "blocking-finding",
        )
        joined = "\n".join(self.missing_list())
        self.assertIn("no implement run record for builder-strong after it", joined)
        self.assertIn("is not in a builder-strong run record's escalations", joined)

    def test_target_run_before_the_escalation_does_not_count(self):
        self.init_task()
        self.record_session(
            "implement",
            "conv_3",
            "builder-strong",
            "builder -> builder-strong: blocking-finding",
        )
        self.run_cli(
            "escalation",
            "--from",
            "builder",
            "--to",
            "builder-strong",
            "--trigger",
            "blocking-finding",
        )
        joined = "\n".join(self.missing_list())
        self.assertIn("no implement run record for builder-strong after it", joined)

    def test_escalation_field_without_record_is_missing(self):
        self.init_task()
        self.record_session(
            "implement",
            "conv_3",
            "builder-strong",
            "builder -> builder-strong: hard-at-intake",
        )
        joined = "\n".join(self.missing_list())
        self.assertIn(
            "lists escalation builder -> builder-strong: hard-at-intake "
            "with no escalation record",
            joined,
        )

    def test_escalation_trigger_must_agree(self):
        self.init_task()
        self.run_cli(
            "escalation",
            "--from",
            "builder",
            "--to",
            "builder-strong",
            "--trigger",
            "check-failing",
        )
        self.record_session(
            "implement",
            "conv_3",
            "builder-strong",
            "builder -> builder-strong: blocking-finding",
        )
        joined = "\n".join(self.missing_list())
        self.assertIn("with no escalation record", joined)
        self.assertIn("is not in a builder-strong run record's escalations", joined)

    def test_updated_run_record_supplies_the_escalation(self):
        self.init_task()
        self.run_cli(
            "escalation",
            "--from",
            "builder",
            "--to",
            "builder-strong",
            "--trigger",
            "second-fix-cycle",
        )
        self.record_session("implement", "conv_3", "builder-strong")
        self.assertTrue(
            any("escalations field" in item for item in self.missing_list())
        )
        self.record_session(
            "implement",
            "conv_3",
            "builder-strong",
            "builder -> builder-strong: second-fix-cycle",
        )
        self.assertFalse(
            any("escalation" in item for item in self.missing_list())
        )


if __name__ == "__main__":
    unittest.main()
