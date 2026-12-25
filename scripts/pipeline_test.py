import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("pipeline.py").resolve()
TASK_STATE = Path(__file__).with_name("task_state.py").resolve()
REPO = "owner/repo"
TASK = "issue-1"


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "tasks"
        self.checkout = Path(self.temp.name) / "repo"
        self.checkout.mkdir()
        self.git("init")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.git("config", "user.name", "Test User")
        self.git("config", "user.email", "test@example.invalid")
        (self.checkout / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
        (self.checkout / "README.md").write_text("base\n", encoding="utf-8")
        self.git("add", ".gitignore", "README.md")
        self.git("commit", "-m", "base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def git(self, *args, cwd=None, check=True, env=None):
        process = subprocess.run(
            ["git", *args],
            cwd=str(self.checkout if cwd is None else cwd),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if check and process.returncode != 0:
            self.fail(
                f"git {' '.join(args)} failed ({process.returncode}): "
                f"{process.stdout}\n{process.stderr}"
            )
        return process.stdout

    def task_state_cli(self, subcommand, *args, expect=0, task=TASK, stdin=None):
        command = [
            sys.executable,
            str(TASK_STATE),
            subcommand,
            "--root",
            str(self.root),
            "--repo",
            REPO,
            "--task",
            task,
            *args,
        ]
        process = subprocess.run(
            command,
            input=stdin,
            cwd=str(self.checkout),
            capture_output=True,
            text=True,
            check=False,
        )
        if expect is not None:
            self.assertEqual(
                process.returncode,
                expect,
                f"{command}\nstdout: {process.stdout}\nstderr: {process.stderr}",
            )
        return process

    def run_pipeline(
        self, subcommand, *args, expect=0, task=TASK, with_state=True, cwd=None
    ):
        command = [sys.executable, str(SCRIPT), subcommand]
        if with_state:
            command += [
                "--root",
                str(self.root),
                "--repo",
                REPO,
                "--task",
                task,
            ]
        command += list(args)
        process = subprocess.run(
            command,
            cwd=str(self.checkout if cwd is None else cwd),
            capture_output=True,
            text=True,
            check=False,
        )
        if expect is not None:
            self.assertEqual(
                process.returncode,
                expect,
                f"{command}\nstdout: {process.stdout}\nstderr: {process.stderr}",
            )
        return process

    def init_task(self, task=TASK):
        self.task_state_cli("init", task=task)

    def show(self, task=TASK):
        return json.loads(self.task_state_cli("show", task=task).stdout)

    def prefix_script(self, name, body):
        path = Path(self.temp.name) / name
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)
        return str(path)

    def create_task_worktree(self, branch="issue-1-task"):
        self.git("worktree", "add", "-b", branch, f".worktrees/{TASK}", self.base)

    # -- warm-up ---------------------------------------------------------------

    def test_warm_up_records_unchanged_and_changed_shared_hooks(self):
        self.init_task()
        self.create_task_worktree()
        unchanged = json.loads(
            self.run_pipeline(
                "warm-up",
                "--worktree",
                f".worktrees/{TASK}",
                "--prefix",
                "true",
            ).stdout
        )
        self.assertEqual(unchanged["outcome"], "unchanged")
        self.assertEqual(unchanged["changed"], [])
        self.assertEqual(unchanged["worktree"], f".worktrees/{TASK}")
        script = self.prefix_script(
            "add-hook",
            "mkdir -p ../../.git/hooks\n"
            "printf '#!/bin/sh\\n' > ../../.git/hooks/pre-commit\n",
        )
        changed = json.loads(
            self.run_pipeline(
                "warm-up",
                "--worktree",
                f".worktrees/{TASK}",
                "--prefix",
                script,
            ).stdout
        )
        self.assertEqual(changed["outcome"], "changed")
        self.assertEqual(changed["changed"], [".git/hooks/pre-commit"])
        hooks = self.show()["hooks"]
        self.assertEqual(
            [
                (item["step"], item["worktree"], item["outcome"], item["changed"])
                for item in hooks
            ],
            [
                ("warm-up", f".worktrees/{TASK}", "unchanged", []),
                (
                    "warm-up",
                    f".worktrees/{TASK}",
                    "changed",
                    [".git/hooks/pre-commit"],
                ),
            ],
        )
        self.assertTrue((self.checkout / ".git" / "hooks" / "pre-commit").is_file())
        self.assertEqual(self.git("status", "--porcelain=v1"), "")

    def test_warm_up_command_failure_is_reported_and_not_recorded(self):
        self.init_task()
        self.create_task_worktree()
        failing = self.prefix_script("fail", "echo boom >&2\nexit 3")
        process = self.run_pipeline(
            "warm-up",
            "--worktree",
            f".worktrees/{TASK}",
            "--prefix",
            failing,
            expect=3,
        )
        self.assertIn("warm-up command failed", process.stderr)
        self.assertIn("boom", process.stderr)
        line = process.stderr.strip()
        self.assertTrue(line.startswith("pipeline: CommandFailed: "))
        self.assertIn("<tmp>", line)
        self.assertNotIn(self.temp.name, line)
        self.assertLessEqual(len(line), 200)
        self.assertNotIn("\n", line)
        self.assertEqual(self.show()["hooks"], [])

    def test_warm_up_without_task_state_just_prints_the_outcome(self):
        self.create_task_worktree()
        result = json.loads(
            self.run_pipeline(
                "warm-up",
                "--worktree",
                f".worktrees/{TASK}",
                "--prefix",
                "true",
                with_state=False,
            ).stdout
        )
        self.assertEqual(result["outcome"], "unchanged")
        self.assertFalse((self.root).exists())

    # -- task-prep -------------------------------------------------------------

    def test_task_prep_creates_worktrees_records_base_and_warms_up(self):
        self.init_task()
        script = self.prefix_script(
            "add-hook",
            "mkdir -p ../../.git/hooks\n"
            "printf '#!/bin/sh\\n' > ../../.git/hooks/pre-commit\n",
        )
        result = json.loads(
            self.run_pipeline(
                "task-prep",
                "--checkout",
                str(self.checkout),
                "--branch",
                "issue-1-prep",
                "--base-branch",
                "main",
                "--base",
                "main",
                "--base-sha",
                self.base,
                "--prefix",
                script,
            ).stdout
        )
        worktree = self.checkout / ".worktrees" / TASK
        procedure = self.checkout / ".worktrees" / f"{TASK}-base"
        self.assertEqual(result["worktree"], f".worktrees/{TASK}")
        self.assertEqual(result["procedure_worktree"], f".worktrees/{TASK}-base")
        self.assertEqual(result["base"], {"branch": "main", "sha": self.base})
        self.assertEqual(result["hooks"]["outcome"], "changed")
        self.assertEqual(result["hooks"]["changed"], [".git/hooks/pre-commit"])
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=worktree).strip(), self.base)
        self.assertEqual(
            self.git("symbolic-ref", "--short", "HEAD", cwd=worktree).strip(),
            "issue-1-prep",
        )
        self.assertEqual(
            self.git("rev-parse", "HEAD", cwd=procedure).strip(), self.base
        )
        self.assertNotEqual(
            self.git("symbolic-ref", "-q", "HEAD", cwd=procedure, check=False),
            0,
        )
        shown = self.show()
        self.assertEqual(shown["base"], {"branch": "main", "sha": self.base})
        self.assertEqual(
            [(item["step"], item["worktree"], item["outcome"]) for item in shown["hooks"]],
            [("warm-up", f".worktrees/{TASK}", "changed")],
        )
        self.assertEqual(self.git("status", "--porcelain=v1"), "")
        process = self.run_pipeline(
            "task-prep",
            "--checkout",
            str(self.checkout),
            "--branch",
            "issue-1-prep-2",
            "--base-branch",
            "main",
            "--base",
            "main",
            "--base-sha",
            self.base,
            expect=2,
        )
        self.assertIn("already recorded", process.stderr)

    def test_task_prep_refuses_a_mismatched_base_before_creating_worktrees(self):
        self.init_task()
        process = self.run_pipeline(
            "task-prep",
            "--checkout",
            str(self.checkout),
            "--branch",
            "issue-1-bad",
            "--base-branch",
            "main",
            "--base",
            "main",
            "--base-sha",
            "f" * 40,
            expect=2,
        )
        self.assertIn("does not match", process.stderr)
        self.assertFalse((self.checkout / ".worktrees" / TASK).exists())
        self.assertIsNone(self.show()["base"])

    def test_task_prep_refuses_a_task_branch_equal_to_the_base_branch(self):
        self.init_task()
        process = self.run_pipeline(
            "task-prep",
            "--checkout",
            str(self.checkout),
            "--branch",
            "main",
            "--base-branch",
            "main",
            "--base",
            "main",
            "--base-sha",
            self.base,
            expect=2,
        )
        self.assertIn("must differ from --base-branch", process.stderr)
        self.assertFalse((self.checkout / ".worktrees" / TASK).exists())
        self.assertIsNone(self.show()["base"])

    # -- snapshot --------------------------------------------------------------

    def test_snapshot_prints_sha_and_tree_and_creates_no_worktree(self):
        self.init_task()
        self.create_task_worktree()
        worktree = self.checkout / ".worktrees" / TASK
        (worktree / "README.md").write_text("changed\n", encoding="utf-8")
        (worktree / "new.txt").write_text("untracked\n", encoding="utf-8")
        self.git("rm", "-q", "--cached", ".gitignore", cwd=worktree)
        (worktree / ".gitignore").unlink()
        index_before = self.git("ls-files", "--stage", cwd=worktree)
        worktrees_before = self.git("worktree", "list", "--porcelain")
        events_before = (
            self.root / "owner" / "repo" / TASK / "events.jsonl"
        ).read_text(encoding="utf-8")
        result = json.loads(
            self.run_pipeline(
                "snapshot",
                "--worktree",
                f".worktrees/{TASK}",
                with_state=False,
            ).stdout
        )
        snapshot = result["snapshot"]
        self.assertEqual(len(snapshot), 40)
        self.assertEqual(result["worktree"], f".worktrees/{TASK}")
        self.assertEqual(
            result["tree"],
            self.git("rev-parse", f"{snapshot}^{{tree}}").strip(),
        )
        self.assertEqual(
            self.git("rev-parse", f"{snapshot}^").strip(), self.base
        )
        names = self.git("ls-tree", "-r", "--name-only", snapshot).splitlines()
        self.assertEqual(sorted(names), ["README.md", "new.txt"])
        self.assertEqual(self.git("show", f"{snapshot}:README.md"), "changed\n")
        # No ref, index entry, worktree or task state changes.
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=worktree).strip(), self.base)
        self.assertEqual(self.git("ls-files", "--stage", cwd=worktree), index_before)
        self.assertEqual(self.git("worktree", "list", "--porcelain"), worktrees_before)
        self.assertEqual(
            (self.root / "owner" / "repo" / TASK / "events.jsonl").read_text(
                encoding="utf-8"
            ),
            events_before,
        )
        # review-prep --snapshot reviews that same snapshot.
        review = json.loads(
            self.run_pipeline(
                "review-prep",
                "--checkout",
                str(self.checkout),
                "--worktree",
                f".worktrees/{TASK}",
                "--snapshot",
                snapshot,
            ).stdout
        )
        self.assertEqual(review["snapshot"], snapshot)
        self.assertEqual(review["tree"], result["tree"])
        review_path = self.checkout / ".worktrees" / f"{TASK}-review-1"
        self.assertEqual(
            self.git("rev-parse", "HEAD", cwd=review_path).strip(), snapshot
        )

    def test_snapshot_refuses_a_path_that_is_not_a_worktree_root(self):
        self.create_task_worktree()
        (self.checkout / ".worktrees" / TASK / "sub").mkdir()
        process = self.run_pipeline(
            "snapshot",
            "--worktree",
            f".worktrees/{TASK}/sub",
            with_state=False,
            expect=2,
        )
        self.assertIn("root is", process.stderr)
        process = self.run_pipeline(
            "snapshot",
            "--worktree",
            ".worktrees/missing",
            with_state=False,
            expect=2,
        )
        self.assertIn("does not exist", process.stderr)

    # -- review-prep -----------------------------------------------------------

    def test_review_prep_snapshots_work_creates_review_worktree_and_warms_up(self):
        self.init_task()
        self.run_pipeline(
            "task-prep",
            "--checkout",
            str(self.checkout),
            "--branch",
            "issue-1-review",
            "--base-branch",
            "main",
            "--base",
            "main",
            "--base-sha",
            self.base,
        )
        worktree = self.checkout / ".worktrees" / TASK
        (worktree / "README.md").write_text("changed\n", encoding="utf-8")
        (worktree / "new.txt").write_text("untracked\n", encoding="utf-8")
        script = self.prefix_script(
            "add-hook",
            "mkdir -p ../../.git/hooks\n"
            "printf '#!/bin/sh\\n' > ../../.git/hooks/pre-commit\n",
        )
        result = json.loads(
            self.run_pipeline(
                "review-prep",
                "--checkout",
                str(self.checkout),
                "--worktree",
                f".worktrees/{TASK}",
                "--cycle",
                "1",
                "--prefix",
                script,
            ).stdout
        )
        snapshot = result["snapshot"]
        self.assertEqual(len(snapshot), 40)
        self.assertEqual(
            result["tree"],
            self.git("rev-parse", f"{snapshot}^{{tree}}").strip(),
        )
        review = self.checkout / ".worktrees" / f"{TASK}-review-1"
        self.assertEqual(result["worktree"], f".worktrees/{TASK}-review-1")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=review).strip(), snapshot)
        self.assertNotEqual(
            self.git("symbolic-ref", "-q", "HEAD", cwd=review, check=False),
            0,
        )
        self.assertEqual(self.git("status", "--porcelain=v1", cwd=review), "")
        names = self.git("ls-tree", "-r", "--name-only", snapshot).splitlines()
        self.assertIn("new.txt", names)
        self.assertEqual(
            self.git("show", f"{snapshot}:README.md"),
            "changed\n",
        )
        self.assertEqual(result["hooks"]["outcome"], "changed")
        self.assertEqual(
            result["hooks"]["changed"], [".git/hooks/pre-commit"]
        )
        # Snapshotting moves no ref and leaves the task worktree index alone.
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=worktree).strip(), self.base)
        self.assertEqual(self.git("diff", "--cached", "--name-only", cwd=worktree), "")
        status = self.git(
            "status", "--porcelain=v1", "--untracked-files=all", cwd=worktree
        )
        self.assertIn(" M README.md", status)
        self.assertIn("?? new.txt", status)
        shown = self.show()
        self.assertEqual(
            [
                (item["step"], item["worktree"], item["outcome"], item["changed"])
                for item in shown["hooks"]
            ],
            [
                (
                    "warm-up",
                    f".worktrees/{TASK}-review-1",
                    "changed",
                    [".git/hooks/pre-commit"],
                )
            ],
        )
        self.assertEqual(self.git("status", "--porcelain=v1"), "")

    # -- validate-prep ---------------------------------------------------------

    def test_validate_prep_creates_detached_worktree_and_warms_up(self):
        self.init_task()
        script = self.prefix_script(
            "add-hook",
            "mkdir -p ../../.git/hooks\n"
            "printf '#!/bin/sh\\n' > ../../.git/hooks/pre-commit\n",
        )
        result = json.loads(
            self.run_pipeline(
                "validate-prep",
                "--checkout",
                str(self.checkout),
                "--snapshot",
                self.base,
                "--cycle",
                "2",
                "--prefix",
                script,
            ).stdout
        )
        self.assertEqual(result["snapshot"], self.base)
        self.assertEqual(
            result["tree"],
            self.git("rev-parse", f"{self.base}^{{tree}}").strip(),
        )
        validate = self.checkout / ".worktrees" / f"{TASK}-validate-2"
        self.assertEqual(result["worktree"], f".worktrees/{TASK}-validate-2")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=validate).strip(), self.base)
        self.assertNotEqual(
            self.git("symbolic-ref", "-q", "HEAD", cwd=validate, check=False), 0
        )
        self.assertEqual(self.git("status", "--porcelain=v1", cwd=validate), "")
        self.assertEqual(result["hooks"]["outcome"], "changed")
        self.assertEqual(
            result["hooks"]["changed"], [".git/hooks/pre-commit"]
        )
        shown = self.show()
        self.assertEqual(
            [(item["worktree"], item["outcome"]) for item in shown["hooks"]],
            [(f".worktrees/{TASK}-validate-2", "changed")],
        )
        plain = json.loads(
            self.run_pipeline(
                "validate-prep",
                "--checkout",
                str(self.checkout),
                "--snapshot",
                self.base,
                "--cycle",
                "3",
            ).stdout
        )
        self.assertIsNone(plain["hooks"])
        self.assertEqual(len(self.show()["hooks"]), 1)
        process = self.run_pipeline(
            "validate-prep",
            "--checkout",
            str(self.checkout),
            "--snapshot",
            "not-a-commit",
            "--cycle",
            "4",
            expect=2,
        )
        self.assertIn("does not resolve to a commit", process.stderr)


if __name__ == "__main__":
    unittest.main()
