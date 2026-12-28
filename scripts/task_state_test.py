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
USAGE_INPUT = {
    "session_id": "conv_conductor",
    "usage": {
        "total_cost_usd": 0.0,
        "cost_hidden": False,
        "input_tokens": 50,
        "output_tokens": 50,
        "cache_read_input_tokens": 0,
        "total_tokens": 100,
        "by_model": {
            "opencode-go/deepseek": {
                "input_tokens": 50,
                "output_tokens": 50,
                "cache_read_input_tokens": 0,
                "total_tokens": 100,
                "total_cost_usd": 0.0,
            }
        },
    },
}

def session_usage(session, models):
    """Build a sys_session_get_info-shaped payload.

    `models` maps a model to (input, output, cache read, cost); a cost of 0
    is unpriced. With a session the payload is the whole JSON, otherwise
    just its usage object.
    """
    by_model = {}
    for model, (inp, out, cache, cost) in models.items():
        by_model[model] = {
            "input_tokens": inp,
            "output_tokens": out,
            "cache_read_input_tokens": cache,
            "total_tokens": inp + out + cache,
            "total_cost_usd": cost,
        }
    usage = {
        "cost_hidden": False,
        "input_tokens": sum(v[0] for v in models.values()),
        "output_tokens": sum(v[1] for v in models.values()),
        "cache_read_input_tokens": sum(v[2] for v in models.values()),
        "total_tokens": sum(v[0] + v[1] + v[2] for v in models.values()),
        "total_cost_usd": sum(v[3] for v in models.values()),
        "by_model": by_model,
    }
    if session is None:
        return usage
    return {"session_id": session, "usage": usage}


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
closed: yes (final report collected)
END-AGENT-KIT-RUN
```""" % (BASE, BASE)


def factory_report(
    role="implement",
    head="none",
    pr="none",
    checks=("checks: none",),
    verdict="DONE",
    still_running="none",
):
    checks = [checks] if isinstance(checks, str) else list(checks)
    return "\n".join(
        [
            "Report body.",
            "FACTORY-REPORT",
            f"role: {role}",
            f"head: {head}",
            f"pr: {pr}",
            *checks,
            f"verdict: {verdict}",
            f"still-running: {still_running}",
            "END-FACTORY-REPORT",
        ]
    ) + "\n"


class TaskStateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "tasks"

    def run_cli(self, subcommand, *args, stdin=None, expect=0, task=TASK):
        command = [
            sys.executable,
            str(SCRIPT),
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

    def base_sync(
        self,
        updated=False,
        base=BASE,
        previous=BASE,
        head=BASE,
        tree=TREE,
        branch="main",
    ):
        log = self.root / "owner" / "repo" / TASK / "events.jsonl"
        event = {
            "at": "2026-01-01T00:00:00Z",
            "event": "base-sync",
            "branch": branch,
            "task_branch": "issue-1-task",
            "base": base,
            "previous": previous,
            "head": head,
            "tree": tree,
            "updated": updated,
        }
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event) + "\n")
        return event

    def prelude(self, sync=True):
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
        if sync:
            self.base_sync()

    @staticmethod
    def block(
        session,
        agent,
        escalations="none",
        head="none",
        corrections="none",
        usage=None,
        closed="yes (final report collected)",
    ):
        text = (
            RUN_BLOCK.replace("session: conv_1 ", f"session: {session} ")
            .replace("agent: builder id", f"agent: {agent} id")
            .replace("escalations: none", f"escalations: {escalations}")
            .replace("head none", f"head {head}")
            .replace("corrections: none", f"corrections: {corrections}")
            .replace("closed: yes (final report collected)", f"closed: {closed}")
        )
        if usage is not None:
            text = text.replace(
                "usage: opencode-go/deepseek=unpriced "
                "(10 tokens: 5 in, 5 out, 0 cache read)",
                f"usage: {usage}",
            )
        return text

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

    def record_usage(self, data=None, expect=0, task=TASK, session=None):
        extra = [] if session is None else ["--session", session]
        return self.run_cli(
            "usage",
            "--input",
            "-",
            *extra,
            stdin=json.dumps(USAGE_INPUT if data is None else data),
            expect=expect,
            task=task,
        )

    def task_worker(self, task, session, agent, phase, verdict, usage):
        self.run_cli(
            "dispatch",
            "--phase",
            phase,
            "--session",
            session,
            "--agent",
            agent,
            "--title",
            f"{phase}-{session}",
            task=task,
        )
        self.run_cli(
            "run",
            "--verdict",
            verdict,
            "--input",
            "-",
            stdin=self.block(session, agent, usage=usage),
            task=task,
        )

    def finish(self, reviewed_head=SNAP, usage=True):
        self.run_cli("head", "--sha", FINAL, "--tree", TREE)
        process = self.run_cli(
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
        if usage:
            self.record_usage()
        return process

    def full_task(self, validate=True, usage=True):
        """Every session of a task with two fix cycles and one escalation."""
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 0, head=S1)
        self.session("review", "conv_2", "critic", "REQUEST_CHANGES", head=S1)
        # The first fix cycle stays on the same builder session, no escalation.
        self.record("conv_1", "builder", "DONE")
        self.check("implement", 0, head=S2)
        self.session("review", "conv_7", "critic", "REQUEST_CHANGES", head=S2)
        self.escalate("second-fix-cycle")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: second-fix-cycle",
        )
        self.check("implement", 0, head=SNAP)
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        if validate:
            self.check("validate", 0, command="deploy dev-1")
            self.session("validate", "conv_5", "builder", "DONE", head=SNAP)
        self.finish(usage=usage)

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
                ("review", "REQUEST_CHANGES"),
                ("implement", "DONE"),
                ("review", "APPROVE"),
                ("validate", "DONE"),
            ],
        )
        self.assertEqual(len(shown["dispatches"]), 6)
        self.assertEqual(shown["base"], {"branch": "main", "sha": BASE})
        self.assertEqual(shown["issue"]["comments"], ["cmt_1"])
        self.assertEqual(
            shown["issue"]["sha256"],
            hashlib.sha256(b"Issue title\n\nIssue body\n\nComment cmt_1\n").hexdigest(),
        )
        self.assertEqual(shown["procedures"]["publish"]["repo_commit"], BASE)
        self.assertEqual(shown["escalations"][0]["trigger"], "second-fix-cycle")
        self.assertEqual(shown["head"], {"sha": FINAL, "tree": TREE})
        self.assertTrue(shown["publish"]["tree_match"])

    def test_full_task_without_validation_is_complete(self):
        self.full_task(validate=False)
        self.assert_complete()

    # -- base freshness -------------------------------------------------------

    def test_missing_requires_a_base_sync_before_final_evidence(self):
        self.prelude(sync=False)
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 0, head=SNAP)
        self.session("review", "conv_2", "critic", "APPROVE", head=SNAP)
        self.finish()
        joined = self.missing_text()
        self.assertIn("base sync before final review, checks and validation", joined)
        self.base_sync()
        joined = self.missing_text()
        self.assertNotIn("base sync before final review, checks and validation", joined)
        self.assertIn("base sync before the final review", joined)
        self.assertNotIn("review session after the base sync", joined)
        self.assertNotIn("passing check after the base sync", joined)
        self.check("implement", 0, head=SNAP)
        self.session("review", "conv_3", "critic", "APPROVE", head=SNAP)
        self.assert_complete()

    def test_noop_base_syncs_do_not_stale_checks_review_or_validation(self):
        self.prelude(sync=False)
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 0, head=SNAP)
        self.base_sync(updated=False)
        self.session("review", "conv_2", "critic", "APPROVE", head=SNAP)
        self.base_sync(updated=False)
        self.check("validate", 0, command="deploy dev-1")
        self.session("validate", "conv_5", "builder", "DONE", head=SNAP)
        self.finish()
        self.assert_complete()
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual([sync["updated"] for sync in shown["base_syncs"]], [False, False])

    def test_base_sync_after_evidence_invalidates_checks_review_and_validation(self):
        self.full_task()
        self.assert_complete()
        self.base_sync(
            updated=True,
            base=OTHER_TREE,
            previous=SNAP,
            head=OTHER_TREE,
            tree=OTHER_TREE,
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["base_sync"]["updated"], True)
        self.assertEqual(shown["base_sync"]["head"], OTHER_TREE)
        self.assertEqual(len(shown["base_syncs"]), 2)
        joined = self.missing_text()
        self.assertIn("review session after the base sync", joined)
        self.assertIn("passing check after the base sync", joined)
        self.assertIn("validation evidence after the base sync", joined)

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

    def test_missing_flags_a_published_task_without_usage(self):
        self.full_task(usage=False)
        joined = self.missing_text()
        self.assertIn("conductor usage event", joined)
        self.record_usage()
        self.assert_complete()

    # -- conductor usage --------------------------------------------------------

    def test_usage_records_total_and_splits_workers_from_conductor(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        self.record(
            "conv_1", "builder", "DONE", usage="vendor/priced-model=$0.40"
        )
        self.dispatch("conv_2", "critic", "review")
        self.record(
            "conv_2",
            "critic",
            "APPROVE",
            usage="opencode-go/deepseek=unpriced "
            "(10 tokens: 5 in, 5 out, 0 cache read)",
        )
        payload = {
            "session_id": "conv_conductor",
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
        result = json.loads(self.record_usage(payload).stdout)
        self.assertEqual(result["total"]["cost_usd"], 1.0)
        self.assertEqual(result["total"]["tokens"], 160)
        opus = result["by_model"]["vendor/priced-model"]
        self.assertEqual(opus["workers"]["sessions"], 1)
        self.assertEqual(opus["workers"]["cost_usd"], 0.4)
        self.assertIsNone(opus["workers"]["tokens"])
        self.assertEqual(opus["conductor"]["cost_usd"], 0.6)
        self.assertIsNone(opus["conductor"]["tokens"])
        deepseek = result["by_model"]["opencode-go/deepseek"]
        self.assertEqual(deepseek["workers"]["tokens"], 10)
        self.assertIsNone(deepseek["workers"]["cost_usd"])
        self.assertEqual(deepseek["conductor"]["tokens"], 10)
        self.assertEqual(deepseek["conductor"]["in"], 5)
        self.assertEqual(deepseek["conductor"]["out"], 5)
        self.assertIsNone(deepseek["conductor"]["cost_usd"])
        self.assertTrue(any("unpriced" in note for note in result["notes"]))
        self.assertTrue(
            any("token breakdown" in note for note in result["notes"])
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["usage"]["session"], "conv_conductor")
        self.assertEqual(shown["usage"]["by_model"], result["by_model"])
        self.assertEqual(shown["usage"]["notes"], result["notes"])
        self.assertEqual(shown["events"].count("usage"), 1)

    def test_usage_accepts_usage_object_and_show_keeps_the_latest(self):
        self.init_task()
        self.record_usage()
        direct = session_usage(
            None,
            {
                "opencode-go/deepseek": (50, 50, 0, 0.0),
                "vendor/priced-model": (20, 10, 0, 2.0),
            },
        )
        result = json.loads(
            self.record_usage(direct, session="conv_conductor").stdout
        )
        self.assertEqual(result["baseline"]["task"], TASK)
        self.assertEqual(result["baseline"]["tokens"], 100)
        opus = result["by_model"]["vendor/priced-model"]
        self.assertEqual(opus["workers"]["sessions"], 0)
        self.assertEqual(opus["conductor"]["tokens"], 30)
        self.assertEqual(opus["conductor"]["cost_usd"], 2.0)
        deepseek = result["by_model"]["opencode-go/deepseek"]
        self.assertEqual(deepseek["conductor"]["tokens"], 100)
        self.assertEqual(result["total"]["tokens"], 130)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"].count("usage"), 2)
        self.assertEqual(shown["usage"]["session"], "conv_conductor")
        self.assertEqual(shown["usage"]["total"]["tokens"], 130)
        self.assertEqual(shown["usage"]["cumulative"]["total"]["tokens"], 130)

    def test_usage_in_one_session_is_a_per_task_delta(self):
        """Factory drives tasks serially in one supervisor session."""
        priced = "vendor/priced-model"
        free = "opencode-go/deepseek"
        builder_usage = (
            f"{free}=unpriced (1000 tokens: 500 in, 500 out, 0 cache read)"
        )
        for task, prefix in (("issue-1", "conv_a"), ("issue-2", "conv_b")):
            self.run_cli(
                "init", "--base-branch", "main", "--base-sha", BASE, task=task
            )
            self.task_worker(
                task, f"{prefix}1", "builder", "implement", "DONE", builder_usage
            )
            self.task_worker(
                task, f"{prefix}2", "critic", "review", "APPROVE", f"{priced}=$0.50"
            )
        first = json.loads(
            self.record_usage(
                session_usage(
                    "conv_super",
                    {priced: (200, 100, 0, 1.5), free: (500, 500, 0, 0.0)},
                ),
                task="issue-1",
            ).stdout
        )
        self.assertIsNone(first["baseline"])
        self.assertEqual(first["by_model"][priced]["conductor"]["cost_usd"], 1.0)
        self.assertEqual(first["by_model"][free]["conductor"]["tokens"], 0)

        second = json.loads(
            self.record_usage(
                session_usage(
                    "conv_super",
                    {priced: (400, 200, 0, 3.0), free: (1000, 1000, 0, 0.0)},
                ),
                task="issue-2",
            ).stdout
        )
        self.assertEqual(second["baseline"]["task"], "issue-1")
        row = second["by_model"][priced]
        self.assertEqual(row["cost_usd"], 1.5)
        self.assertEqual(row["tokens"], 300)
        self.assertEqual(row["workers"]["cost_usd"], 0.5)
        self.assertEqual(row["conductor"]["cost_usd"], 1.0)
        row = second["by_model"][free]
        self.assertEqual(row["tokens"], 1000)
        self.assertEqual(row["workers"]["tokens"], 1000)
        self.assertEqual(row["conductor"]["tokens"], 0)
        self.assertEqual(second["total"]["tokens"], 1300)
        self.assertEqual(second["total"]["cost_usd"], 1.5)
        self.assertFalse(
            any("exceed" in note for note in second["notes"]), second["notes"]
        )
        shown = json.loads(self.run_cli("show", task="issue-2").stdout)
        self.assertEqual(shown["usage"]["cumulative"]["total"]["tokens"], 2600)
        self.assertEqual(shown["usage"]["total"]["tokens"], 1300)

        again = json.loads(
            self.record_usage(
                session_usage(
                    "conv_super",
                    {priced: (450, 250, 0, 3.25), free: (1000, 1000, 0, 0.0)},
                ),
                task="issue-2",
            ).stdout
        )
        self.assertEqual(again["baseline"]["task"], "issue-2")
        self.assertEqual(again["by_model"][priced]["cost_usd"], 1.75)
        self.assertEqual(again["by_model"][priced]["conductor"]["cost_usd"], 1.25)
        self.assertEqual(again["total"]["tokens"], 1400)

        self.run_cli(
            "init", "--base-branch", "main", "--base-sha", BASE, task="issue-3"
        )
        other = json.loads(
            self.record_usage(
                session_usage("conv_alone", {priced: (10, 10, 0, 0.2)}),
                task="issue-3",
            ).stdout
        )
        self.assertIsNone(other["baseline"])
        self.assertEqual(other["total"]["tokens"], 20)
        self.assertEqual(other["by_model"][priced]["conductor"]["cost_usd"], 0.2)

    def test_usage_ignores_a_snapshot_that_is_not_contained(self):
        priced = "vendor/priced-model"
        for task in ("issue-1", "issue-2"):
            self.run_cli(
                "init", "--base-branch", "main", "--base-sha", BASE, task=task
            )
        self.record_usage(
            session_usage("conv_super", {priced: (500, 500, 0, 5.0)}),
            task="issue-1",
        )
        result = json.loads(
            self.record_usage(
                session_usage("conv_super", {priced: (10, 10, 0, 0.2)}),
                task="issue-2",
            ).stdout
        )
        self.assertIsNone(result["baseline"])
        self.assertEqual(result["total"]["tokens"], 20)
        self.assertTrue(
            any("not contained" in note for note in result["notes"]), result["notes"]
        )

    def test_usage_refuses_bad_input(self):
        self.run_cli(
            "usage", "--input", "-", stdin=json.dumps(USAGE_INPUT), expect=2
        )
        self.init_task()
        bad_inputs = [
            "not json",
            "[]",
            "{}",
            json.dumps({"usage": None}),
            json.dumps({"by_model": {}}),
            json.dumps(
                {
                    "by_model": {
                        "m": {
                            "input_tokens": -1,
                            "total_tokens": 1,
                            "total_cost_usd": 0,
                        }
                    }
                }
            ),
            json.dumps(
                {
                    "by_model": {
                        "m": {
                            "input_tokens": 1,
                            "total_tokens": 1,
                            "total_cost_usd": "cheap",
                        }
                    }
                }
            ),
            json.dumps(
                {
                    "by_model": {
                        "m": {
                            "input_tokens": 1,
                            "total_tokens": 1,
                            "total_cost_usd": -1,
                        }
                    }
                }
            ),
            json.dumps(
                {
                    "by_model": {
                        "m": {
                            "total_tokens": 1,
                            "total_cost_usd": 0,
                        },
                        "empty": {"total_cost_usd": 0},
                    }
                }
            ),
        ]
        for text in bad_inputs:
            with self.subTest(text=text):
                self.run_cli("usage", "--input", "-", stdin=text, expect=2)
        process = self.run_cli(
            "usage",
            "--input",
            "-",
            stdin=json.dumps(USAGE_INPUT["usage"]),
            expect=2,
        )
        self.assertIn("session id", process.stderr)
        self.run_cli(
            "usage",
            "--input",
            "-",
            "--session",
            "two words",
            stdin=json.dumps(USAGE_INPUT),
            expect=2,
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertIsNone(shown["usage"])
        self.assertNotIn("usage", shown["events"])

    def test_usage_is_empty_and_does_not_change_missing_before_publish(self):
        self.init_task()
        process = self.run_cli("usage", "--input", "-", stdin="   ", expect=2)
        self.assertIn("usage input is empty", process.stderr)

    def test_usage_with_no_workers_leaves_total_to_the_conductor(self):
        self.init_task()
        payload = {
            "session_id": "conv_conductor",
            "total_cost_usd": 0.0,
            "input_tokens": 5,
            "output_tokens": 5,
            "cache_read_input_tokens": 0,
            "total_tokens": 10,
            "by_model": {
                "opencode-go/deepseek": {
                    "input_tokens": 5,
                    "output_tokens": 5,
                    "cache_read_input_tokens": 0,
                    "total_tokens": 10,
                    "total_cost_usd": 0.0,
                }
            },
        }
        result = json.loads(self.record_usage(payload).stdout)
        row = result["by_model"]["opencode-go/deepseek"]
        self.assertEqual(row["workers"]["sessions"], 0)
        self.assertEqual(row["conductor"]["tokens"], 10)
        self.assertIsNone(row["conductor"]["cost_usd"])
        self.assertTrue(any("unpriced" in note for note in result["notes"]))

    # -- dispatch and run records ---------------------------------------------

    def test_critics_exact_sequence_is_incomplete(self):
        """builder, premature second-fix-cycle escalation, builder-strong, critic."""
        self.prelude()
        self.check("implement", 0)
        self.session("implement", "conv_1", "builder", "DONE")
        self.escalate("second-fix-cycle")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: second-fix-cycle",
        )
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        self.finish()
        self.assertIn(
            "second-fix-cycle needs two fix-cycle triggers",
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

    def test_run_records_boot_failure_cause_and_show_exposes_it(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        self.run_cli(
            "run",
            "--verdict",
            "BLOCKED",
            "--cause",
            "boot-failure",
            "--input",
            "-",
            stdin=self.block("conv_1", "builder"),
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"][0]["verdict"], "BLOCKED")
        self.assertEqual(shown["runs"][0]["cause"], "boot-failure")
        events = [
            json.loads(line)
            for line in (
                self.root / "owner" / "repo" / TASK / "events.jsonl"
            ).read_text(encoding="utf-8").splitlines()
        ]
        runs = [event for event in events if event["event"] == "run"]
        self.assertEqual(runs[-1]["cause"], "boot-failure")
        process = self.run_cli(
            "run",
            "--verdict",
            "DONE",
            "--cause",
            "boot-failure",
            "--input",
            "-",
            stdin=self.block("conv_1", "builder"),
            expect=2,
        )
        self.assertIn("--cause requires a BLOCKED verdict", process.stderr)
        self.run_cli(
            "run",
            "--verdict",
            "BLOCKED",
            "--cause",
            "unknown",
            "--input",
            "-",
            stdin=self.block("conv_1", "builder"),
            expect=2,
        )
        self.assertEqual(
            json.loads(self.run_cli("show").stdout)["runs"][0]["cause"],
            "boot-failure",
        )

    def test_record_turn_records_a_boot_failure_cause(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        report = Path(self.temp.name) / "conv_1-report.md"
        report.write_text(
            factory_report(verdict="BLOCKED"), encoding="utf-8"
        )
        self.run_cli(
            "record-turn",
            "--report",
            str(report),
            "--cause",
            "boot-failure",
            "--input",
            "-",
            stdin=self.block("conv_1", "builder"),
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"][0]["verdict"], "BLOCKED")
        self.assertEqual(shown["runs"][0]["cause"], "boot-failure")

    def test_missing_flags_a_cause_without_a_blocked_verdict(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        self.run_cli(
            "run",
            "--verdict",
            "BLOCKED",
            "--cause",
            "boot-failure",
            "--input",
            "-",
            stdin=self.block("conv_1", "builder"),
        )
        log = self.root / "owner" / "repo" / TASK / "events.jsonl"
        events = [
            json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
        ]
        for event in events:
            if event["event"] == "run":
                event["verdict"] = "DONE"
        log.write_text(
            "".join(json.dumps(event) + "\n" for event in events),
            encoding="utf-8",
        )
        self.assertIn(
            "run 1 cause boot-failure needs verdict BLOCKED", self.missing_text()
        )

    def test_reported_errors_are_one_sanitized_line(self):
        self.init_task()
        missing = Path(self.temp.name) / "missing-report.md"
        process = self.run_cli(
            "run",
            "--verdict",
            "DONE",
            "--from-report",
            str(missing),
            "--input",
            "-",
            stdin=self.block("conv_1", "builder"),
            expect=2,
        )
        line = process.stderr.strip()
        self.assertTrue(line.startswith("task_state: StateError: "))
        self.assertIn("report file not found: <tmp>", line)
        self.assertNotIn(str(self.temp.name), line)
        self.assertLessEqual(len(line), 200)
        self.assertNotIn("\n", line)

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

    def test_second_fix_cycle_with_only_one_failed_check_is_incomplete(self):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 1, head=S1)
        self.escalate("second-fix-cycle")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: second-fix-cycle",
        )
        self.check("implement", 0, head=SNAP)
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        self.finish()
        self.assertIn(
            "second-fix-cycle needs two fix-cycle triggers",
            self.missing_text(),
        )

    def test_first_cycle_triggers_are_not_escalation_triggers(self):
        self.init_task()
        for trigger in ("blocking-finding", "check-failing", "unknown"):
            with self.subTest(trigger=trigger):
                process = self.run_cli(
                    "escalation",
                    "--from",
                    "builder",
                    "--to",
                    "builder-strong",
                    "--trigger",
                    trigger,
                    expect=2,
                )
                self.assertIn("invalid choice", process.stderr)
                process = self.run_cli(
                    "dispatch",
                    "--session",
                    "conv_1",
                    "--agent",
                    "builder-strong",
                    "--phase",
                    "implement",
                    "--title",
                    "fix",
                    "--escalate-from",
                    "builder",
                    "--escalate-to",
                    "builder-strong",
                    "--trigger",
                    trigger,
                    expect=2,
                )
                self.assertIn("invalid choice", process.stderr)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["escalations"], [])
        self.assertEqual(shown["dispatches"], [])

    def record_from_report(
        self, session, agent, report, verdict=None, extra_args=(), expect=0, **block
    ):
        if isinstance(report, Path):
            path = report
        else:
            path = Path(self.temp.name) / f"{session}-report.md"
            path.write_text(report, encoding="utf-8")
        args = ["run", "--from-report", str(path), "--input", "-"]
        if verdict is not None:
            args += ["--verdict", verdict]
        args += list(extra_args)
        return self.run_cli(
            *args, stdin=self.block(session, agent, **block), expect=expect
        )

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
        self.escalate("quota-fallback", target="builder-fallback")
        joined = self.missing_text()
        self.assertIn(
            "no implement session for builder-fallback dispatched after it", joined
        )
        self.assertIn(
            "is not in a builder-fallback run record's escalations", joined
        )

    def escalated_dispatch(self, session, source, target, trigger):
        """Record an escalation and its target's dispatch in one call."""
        self.run_cli(
            "dispatch",
            "--session",
            session,
            "--agent",
            target,
            "--phase",
            "implement",
            "--title",
            f"implement-{session}",
            "--escalate-from",
            source,
            "--escalate-to",
            target,
            "--trigger",
            trigger,
        )

    def quota_failed_run(self, session, agent, escalations="none", cause="quota-exhausted"):
        args = ["run", "--verdict", "BLOCKED", "--input", "-"]
        if cause is not None:
            args += ["--cause", cause]
        self.run_cli(*args, stdin=self.block(session, agent, escalations=escalations))

    def quota_fallback_task(self, failed_cause="quota-exhausted", source="builder-strong"):
        """Second fix cycle escalates to builder-strong, whose first send fails
        on the Claude usage window, and builder-fallback takes the cycle."""
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 0, head=S1)
        self.session("review", "conv_2", "critic", "REQUEST_CHANGES", head=S1)
        # The first fix cycle stays on the same builder session.
        self.record("conv_1", "builder", "DONE")
        self.check("implement", 0, head=S2)
        self.session("review", "conv_7", "critic", "REQUEST_CHANGES", head=S2)
        self.escalated_dispatch(
            "conv_3", "builder", "builder-strong", "second-fix-cycle"
        )
        self.quota_failed_run(
            "conv_3",
            "builder-strong",
            escalations="builder -> builder-strong: second-fix-cycle",
            cause=failed_cause,
        )
        self.escalated_dispatch("conv_5", source, "builder-fallback", "quota-fallback")
        self.record(
            "conv_5",
            "builder-fallback",
            "DONE",
            escalations=f"{source} -> builder-fallback: quota-fallback",
        )
        self.check("implement", 0, head=SNAP)
        # builder-strong made no change, so its vendor is not in the implementer
        # set and the default critic still differs from DeepSeek and Moonshot.
        self.session("review", "conv_4", "critic", "APPROVE", head=SNAP)
        self.finish()

    def test_quota_fallback_after_second_fix_cycle_is_complete(self):
        self.quota_fallback_task()
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(
            [
                (item["from"], item["to"], item["trigger"])
                for item in shown["escalations"]
            ],
            [
                ("builder", "builder-strong", "second-fix-cycle"),
                ("builder-strong", "builder-fallback", "quota-fallback"),
            ],
        )
        failed = [run for run in shown["runs"] if run.get("cause")]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["verdict"], "BLOCKED")
        self.assertEqual(failed[0]["cause"], "quota-exhausted")
        self.assert_complete()

    def test_quota_fallback_needs_a_quota_exhausted_run_of_its_source(self):
        for failed_cause, source in ((None, "builder-strong"), ("quota-exhausted", "builder")):
            with self.subTest(cause=failed_cause, source=source):
                self.root = Path(self.temp.name) / f"tasks-{failed_cause}-{source}"
                self.quota_fallback_task(failed_cause=failed_cause, source=source)
                self.assertIn(
                    f"quota-fallback needs an implement session of {source} "
                    "dispatched before it with a BLOCKED run record of cause "
                    "quota-exhausted",
                    self.missing_text(),
                )

    def test_quota_fallback_without_the_failed_run_record_is_incomplete(self):
        self.prelude()
        self.escalated_dispatch("conv_3", "builder", "builder-strong", "hard-at-intake")
        self.escalated_dispatch(
            "conv_5", "builder-strong", "builder-fallback", "quota-fallback"
        )
        self.record(
            "conv_5",
            "builder-fallback",
            "DONE",
            escalations="builder-strong -> builder-fallback: quota-fallback",
        )
        joined = self.missing_text()
        self.assertIn(
            "run record for dispatched implement session conv_3 (builder-strong)",
            joined,
        )
        self.assertIn("is not in a builder-strong run record's escalations", joined)
        self.assertIn("quota-fallback needs an implement session", joined)

    def test_quota_fallback_after_hard_at_intake_is_complete(self):
        self.prelude()
        self.escalated_dispatch("conv_1", "builder", "builder-strong", "hard-at-intake")
        self.quota_failed_run(
            "conv_1",
            "builder-strong",
            escalations="builder -> builder-strong: hard-at-intake",
        )
        self.escalated_dispatch(
            "conv_3", "builder-strong", "builder-fallback", "quota-fallback"
        )
        self.record(
            "conv_3",
            "builder-fallback",
            "DONE",
            escalations="builder-strong -> builder-fallback: quota-fallback",
        )
        self.check("implement", 0, head=SNAP)
        self.session("review", "conv_4", "critic", "APPROVE", head=SNAP)
        self.finish()
        self.assert_complete()

    def test_record_turn_records_a_quota_exhausted_cause(self):
        self.init_task()
        self.dispatch("conv_1", "builder-strong", "implement")
        report = Path(self.temp.name) / "conv_1-report.md"
        report.write_text(factory_report(verdict="BLOCKED"), encoding="utf-8")
        self.run_cli(
            "record-turn",
            "--report",
            str(report),
            "--cause",
            "quota-exhausted",
            "--input",
            "-",
            stdin=self.block("conv_1", "builder-strong"),
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"][0]["cause"], "quota-exhausted")

    def test_missing_requires_a_trigger_on_every_escalation(self):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.escalate("quota-fallback", target="builder-fallback")
        self.session(
            "implement",
            "conv_3",
            "builder-fallback",
            "DONE",
            escalations="builder -> builder-fallback: quota-fallback",
        )
        log = self.root / "owner" / "repo" / TASK / "events.jsonl"
        events = [
            json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
        ]
        for event in events:
            if event["event"] == "escalation":
                event.pop("trigger", None)
        log.write_text(
            "".join(json.dumps(event) + "\n" for event in events),
            encoding="utf-8",
        )
        self.assertIn("escalation 1 trigger", self.missing_text())

    def test_missing_rejects_an_unknown_escalation_trigger(self):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.escalate("quota-fallback", target="builder-fallback")
        self.session(
            "implement",
            "conv_3",
            "builder-fallback",
            "DONE",
            escalations="builder -> builder-fallback: quota-fallback",
        )
        log = self.root / "owner" / "repo" / TASK / "events.jsonl"
        events = [
            json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
        ]
        for event in events:
            if event["event"] == "escalation":
                event["trigger"] = "blocking-finding"
        log.write_text(
            "".join(json.dumps(event) + "\n" for event in events),
            encoding="utf-8",
        )
        joined = self.missing_text()
        self.assertIn("trigger 'blocking-finding' is not one of", joined)
        self.assertIn("second-fix-cycle, hard-at-intake, quota-fallback", joined)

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
            escalations="builder -> builder-strong: quota-fallback",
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

    def test_escalation_triggers_agree_with_skill_docs(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import task_state

        triggers = ("second-fix-cycle", "hard-at-intake", "quota-fallback")
        self.assertEqual(tuple(task_state.ESCALATION_TRIGGERS), triggers)
        kit = SCRIPT.parent.parent
        for relative in (
            "skills/issue-pipeline/SKILL.md",
            "skills/issue-pipeline/references/review.md",
            "skills/issue-pipeline/references/state.md",
        ):
            text = (kit / relative).read_text(encoding="utf-8")
            for trigger in triggers:
                self.assertIn(trigger, text, f"{trigger} missing from {relative}")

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
        missing_closed = RUN_BLOCK.replace(
            "closed: yes (final report collected)\n", ""
        )
        bad_closed = RUN_BLOCK.replace(
            "closed: yes (final report collected)", "closed: maybe"
        )
        empty_closed_reason = RUN_BLOCK.replace(
            "closed: yes (final report collected)", "closed: no ()"
        )
        for text in (
            missing_usage,
            unknown,
            bad_resolved,
            bad_escalations,
            missing_closed,
            bad_closed,
            empty_closed_reason,
        ):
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
            "closed": "no (fix cycle may continue)",
        }
        args = []
        for key, value in fields.items():
            args.extend(["--field", f"{key}={value}"])
        self.run_cli("run", "--verdict", "DONE", *args)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"][0]["resolved"], fields["resolved"])
        self.assertEqual(shown["runs"][0]["closed"], fields["closed"])
        self.assertEqual(shown["runs"][0]["phase"], "implement")
        self.run_cli(
            "close",
            "--session",
            "conv_1",
            "--closed",
            "no (close failed: TimeoutError)",
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"][0]["closed"], "no (close failed: TimeoutError)")
        self.assertNotIn("updates", shown["runs"][0])

    def test_close_after_approving_review_keeps_review_ordering(self):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 0, head=SNAP)
        self.session("review", "conv_2", "critic", "APPROVE", head=SNAP)
        self.run_cli(
            "close",
            "--session",
            "conv_1",
            "--closed",
            "yes (final report collected)",
        )
        self.finish()
        self.assert_complete()
        runs = json.loads(self.run_cli("show").stdout)["runs"]
        self.assertEqual(runs[0]["closed"], "yes (final report collected)")
        self.assertNotIn("updates", runs[0])

    def test_close_preserves_a_run_records_verdict_cause_and_fields(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        self.run_cli(
            "run",
            "--verdict",
            "BLOCKED",
            "--cause",
            "quota-exhausted",
            "--input",
            "-",
            stdin=self.block(
                "conv_1", "builder", closed="no (closing after quota failure)"
            ),
        )
        before = json.loads(self.run_cli("show").stdout)["runs"][0]
        self.run_cli(
            "close",
            "--session",
            "conv_1",
            "--closed",
            "yes (quota failure recorded)",
        )
        after = json.loads(self.run_cli("show").stdout)["runs"][0]
        self.assertEqual(after["closed"], "yes (quota failure recorded)")
        for key in ("verdict", "cause", "agent", "repo", "first_seq", "last_seq"):
            self.assertEqual(after[key], before[key])

    def test_close_validates_the_session_and_closed_value(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        process = self.run_cli(
            "close", "--session", "conv_1", "--closed", "yes (closed)", expect=2
        )
        self.assertIn("has no run record to close", process.stderr)
        self.record("conv_1", "builder", "DONE")
        self.run_cli(
            "close", "--session", "conv_9", "--closed", "yes (closed)", expect=2
        )
        for bad in ("maybe", "yes", "no ()", "yes (   )"):
            process = self.run_cli(
                "close", "--session", "conv_1", "--closed", bad, expect=2
            )
            self.assertIn("--closed must be", process.stderr)
        self.run_cli(
            "close", "--session", "conv_1", "--closed", "yes (final report)"
        )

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

    def test_second_fix_cycle_ignores_passing_check_when_exit_matches_expected(self):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 1, expected=1)
        self.session("review", "conv_2", "critic", "REQUEST_CHANGES", head=S1)
        self.escalate("second-fix-cycle")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: second-fix-cycle",
        )
        self.check("implement", 0, head=SNAP)
        self.session("review", "conv_4", "critic-alt", "APPROVE", head=SNAP)
        self.finish()
        self.assertIn(
            "second-fix-cycle needs two fix-cycle triggers",
            self.missing_text(),
        )

    def test_second_fix_cycle_counts_failed_check_when_exit_differs_from_expected(self):
        self.prelude()
        self.session("implement", "conv_1", "builder", "DONE")
        self.check("implement", 1, expected=2, head=S1)
        self.session("review", "conv_2", "critic", "REQUEST_CHANGES", head=S2)
        self.escalate("second-fix-cycle")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: second-fix-cycle",
        )
        self.check("implement", 0, head=SNAP)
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
        self.session("review", "conv_2", "critic", "REQUEST_CHANGES", head=S1)
        self.escalate("second-fix-cycle")
        self.session(
            "implement",
            "conv_3",
            "builder-strong",
            "DONE",
            escalations="builder -> builder-strong: second-fix-cycle",
        )
        self.check("implement", 0, head=SNAP)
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

    # -- report files ---------------------------------------------------------

    def test_run_from_report_takes_verdict_and_imports_checks(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        report = factory_report(
            head="none",
            checks=[
                "checks: scripts/check => exit 0",
                "checks: git diff --quiet => exit 1 (expected 1)",
                "checks: make deploy => deferred: no host",
            ],
            verdict="DONE",
        )
        self.record_from_report(
            "conv_1",
            "builder",
            report,
            extra_args=["--import-checks", "--head", SNAP],
            head=SNAP,
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(len(shown["runs"]), 1)
        self.assertEqual(shown["runs"][0]["verdict"], "DONE")
        checks = shown["checks"]
        self.assertEqual(
            [
                (
                    check["command"],
                    check.get("exit"),
                    check.get("expected"),
                    check.get("deferred"),
                    check["passed"],
                    check["session"],
                    check["agent"],
                    check["phase"],
                    check.get("head"),
                )
                for check in checks
            ],
            [
                (
                    "scripts/check",
                    0,
                    0,
                    None,
                    True,
                    "conv_1",
                    "builder",
                    "implement",
                    SNAP,
                ),
                (
                    "git diff --quiet",
                    1,
                    1,
                    None,
                    True,
                    "conv_1",
                    "builder",
                    "implement",
                    SNAP,
                ),
                (
                    "make deploy",
                    None,
                    None,
                    "no host",
                    False,
                    "conv_1",
                    "builder",
                    "implement",
                    SNAP,
                ),
            ],
        )

    def test_run_from_report_record_without_checks_imports_nothing(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        self.record_from_report(
            "conv_1",
            "builder",
            factory_report(),
            extra_args=["--import-checks"],
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(len(shown["runs"]), 1)
        self.assertEqual(shown["checks"], [])

    def test_run_from_report_verdict_option_must_agree(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        report = factory_report(verdict="DONE")
        process = self.record_from_report(
            "conv_1", "builder", report, verdict="BLOCKED", expect=2
        )
        self.assertIn("does not match the report's verdict", process.stderr)
        self.record_from_report("conv_1", "builder", report, verdict="DONE")
        self.record_from_report(
            "conv_1",
            "builder",
            factory_report(verdict="BLOCKED"),
            verdict="BLOCKED",
            head="none",
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"][0]["verdict"], "BLOCKED")

    def test_run_from_report_rejects_malformed_and_missing_fields(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        base = factory_report()
        cases = [
            ("no block", "Report body only\n", "no FACTORY-REPORT block"),
            (
                "missing end",
                base.replace("END-FACTORY-REPORT\n", ""),
                "no END-FACTORY-REPORT",
            ),
            (
                "content after end",
                base + "trailing text\n",
                "must be the last lines",
            ),
            (
                "missing role",
                base.replace("role: implement\n", ""),
                "missing report field(s): role",
            ),
            (
                "missing head",
                base.replace("head: none\n", ""),
                "missing report field(s): head",
            ),
            (
                "missing pr",
                base.replace("pr: none\n", ""),
                "missing report field(s): pr",
            ),
            (
                "missing checks",
                base.replace("checks: none\n", ""),
                "missing report field(s): checks",
            ),
            (
                "missing verdict",
                base.replace("verdict: DONE\n", ""),
                "missing report field(s): verdict",
            ),
            (
                "missing still-running",
                base.replace("still-running: none\n", ""),
                "missing report field(s): still-running",
            ),
            (
                "unknown field",
                base.replace("END-FACTORY-REPORT", "extra: value\nEND-FACTORY-REPORT"),
                "unknown report field 'extra'",
            ),
            (
                "duplicate field",
                base.replace("END-FACTORY-REPORT", "verdict: DONE\nEND-FACTORY-REPORT"),
                "duplicate report field 'verdict'",
            ),
            (
                "malformed line",
                base.replace("END-FACTORY-REPORT", "not a field\nEND-FACTORY-REPORT"),
                "not a `key: value` report line",
            ),
            (
                "missing arrow",
                base.replace("checks: none", "checks: scripts/check exit 0"),
                "malformed report `checks:` line",
            ),
            (
                "bad exit",
                base.replace("checks: none", "checks: scripts/check => exit nope"),
                "malformed report `checks:` result",
            ),
            (
                "empty command",
                base.replace("checks: none", "checks: => exit 0"),
                "malformed report `checks:` line",
            ),
            (
                "none with command",
                base.replace(
                    "checks: none", "checks: none\nchecks: scripts/check => exit 0"
                ),
                "`checks: none` must be the only checks line",
            ),
            (
                "empty deferral",
                base.replace("checks: none", "checks: make deploy => deferred:"),
                "empty deferral reason",
            ),
            (
                "bad verdict for role",
                base.replace("verdict: DONE", "verdict: APPROVE"),
                "not valid for a implement report",
            ),
            (
                "unknown role",
                base.replace("role: implement", "role: deployer"),
                "unknown report role 'deployer'",
            ),
            (
                "bad head",
                base.replace("head: none", "head: abc"),
                "report `head` must be a commit SHA or none",
            ),
            (
                "review head none",
                factory_report(
                    role="review", head="none", verdict="APPROVE"
                ),
                "review report's `head` must be the reviewed commit SHA",
            ),
            (
                "spec head none",
                factory_report(role="spec"),
                "spec report's `head` must be the researched commit SHA",
            ),
            (
                "spec report for an implement session",
                factory_report(role="spec", head=S1),
                "report role 'spec' does not match the dispatched implement",
            ),
            (
                "pr with spaces",
                base.replace("pr: none", "pr: https://example.invalid/pr 1"),
                "report `pr` must be one URL or none",
            ),
        ]
        for label, text, fragment in cases:
            with self.subTest(label=label):
                process = self.record_from_report(
                    "conv_1",
                    "builder",
                    text,
                    extra_args=["--import-checks"],
                    expect=2,
                )
                self.assertIn(fragment, process.stderr)
        missing = Path(self.temp.name) / "missing-report.md"
        process = self.record_from_report("conv_1", "builder", missing, expect=2)
        self.assertIn("report file not found", process.stderr)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"], [])
        self.assertEqual(shown["checks"], [])

    def test_run_from_report_cross_checks_role_head_and_phase(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        self.dispatch("conv_2", "critic", "review")
        role_process = self.record_from_report(
            "conv_1",
            "builder",
            factory_report(role="review", head=S1, verdict="APPROVE"),
            head=S1,
            expect=2,
        )
        self.assertIn(
            "report role 'review' does not match the dispatched implement",
            role_process.stderr,
        )
        head_process = self.record_from_report(
            "conv_1",
            "builder",
            factory_report(head=S1),
            head="none",
            expect=2,
        )
        self.assertIn(
            "report head '%s' does not match the run record's" % S1,
            head_process.stderr,
        )
        sha_process = self.record_from_report(
            "conv_1",
            "builder",
            factory_report(head=S1),
            head=SNAP,
            expect=2,
        )
        self.assertIn(
            "report head '%s' does not match the run record's `repo:` head '%s'"
            % (S1, SNAP),
            sha_process.stderr,
        )
        review_process = self.record_from_report(
            "conv_2",
            "critic",
            factory_report(role="review", head=S1, verdict="APPROVE"),
            head=SNAP,
            expect=2,
        )
        self.assertIn(
            "report head '%s' does not match the run record's" % S1,
            review_process.stderr,
        )
        review_none_process = self.record_from_report(
            "conv_2",
            "critic",
            factory_report(role="review", head=SNAP, verdict="APPROVE"),
            head="none",
            expect=2,
        )
        self.assertIn(
            "report head '%s' does not match the run record's" % SNAP,
            review_none_process.stderr,
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"], [])
        self.record_from_report(
            "conv_1", "builder", factory_report(head=S1), head=S1
        )
        self.record_from_report(
            "conv_2",
            "critic",
            factory_report(
                role="review", head=SNAP, verdict="APPROVE"
            ),
            head=SNAP,
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(
            [(run["phase"], run["verdict"]) for run in shown["runs"]],
            [("implement", "DONE"), ("review", "APPROVE")],
        )

    def test_run_from_report_implement_head_none_accepts_snapshot_run_head(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        self.record_from_report(
            "conv_1",
            "builder",
            factory_report(
                head="none", checks="checks: scripts/check => exit 0"
            ),
            extra_args=["--import-checks", "--head", SNAP],
            head=SNAP,
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(
            [(run["phase"], run["verdict"]) for run in shown["runs"]],
            [("implement", "DONE")],
        )
        self.assertEqual(
            [(check["command"], check["passed"], check["head"]) for check in shown["checks"]],
            [("scripts/check", True, SNAP)],
        )

    def test_run_from_report_flag_requirements(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        block = self.block("conv_1", "builder")
        process = self.run_cli(
            "run", "--verdict", "DONE", "--import-checks", "--input", "-",
            stdin=block, expect=2,
        )
        self.assertIn("--import-checks requires --from-report", process.stderr)
        report = Path(self.temp.name) / "conv_1-report.md"
        report.write_text(factory_report(), encoding="utf-8")
        process = self.run_cli(
            "run", "--from-report", str(report), "--input", "-", "--head", S1,
            stdin=block, expect=2,
        )
        self.assertIn("--head goes with --import-checks and --from-report", process.stderr)
        process = self.run_cli("run", "--input", "-", stdin=block, expect=2)
        self.assertIn("--verdict is required unless --from-report", process.stderr)
        process = self.run_cli(
            "run", "--from-report", str(report), "--import-checks", "--head", "bad",
            "--input", "-", stdin=block, expect=2,
        )
        self.assertIn("--head is not a valid commit", process.stderr)
        self.run_cli(
            "run", "--from-report", str(report), "--import-checks", "--head", "",
            "--input", "-", stdin=block, expect=2,
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"], [])
        self.assertEqual(shown["checks"], [])

    def test_missing_still_requires_a_run_record_for_every_session(self):
        self.prelude()
        self.dispatch("conv_1", "builder", "implement")
        self.record_from_report(
            "conv_1",
            "builder",
            factory_report(),
            extra_args=["--import-checks"],
        )
        self.dispatch("conv_2", "critic", "review")
        joined = self.missing_text()
        self.assertIn(
            "run record for dispatched review session conv_2 (critic)", joined
        )
        self.assertNotIn(
            "run record for dispatched implement session conv_1", joined
        )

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



    # -- composite state helpers -----------------------------------------------

    def test_intake_initializes_freezes_and_copies_for_workers(self):
        inputs = Path(self.temp.name) / "checkout" / ".worktrees" / "issue-1.inputs"
        process = self.run_cli(
            "intake",
            "--input",
            "-",
            "--source",
            "https://example.invalid/issues/1",
            "--comment",
            "cmt_2",
            "--comment",
            "cmt_1",
            "--comment",
            "cmt_2",
            "--dir",
            str(inputs),
            stdin="Issue title\n\nIssue body\n",
        )
        result = json.loads(process.stdout)
        content = b"Issue title\n\nIssue body\n"
        digest = hashlib.sha256(content).hexdigest()
        self.assertEqual(result["sha256"], digest)
        self.assertEqual(result["comments"], ["cmt_2", "cmt_1"])
        self.assertEqual((inputs / "issue.md").read_bytes(), content)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"], ["init", "issue", "inputs"])
        self.assertEqual(shown["issue"]["sha256"], digest)
        self.assertEqual(shown["issue"]["comments"], ["cmt_2", "cmt_1"])
        self.assertEqual(shown["inputs"]["file"], str((inputs / "issue.md").resolve()))
        self.run_cli(
            "intake",
            "--input",
            "-",
            "--dir",
            str(inputs),
            stdin="Issue title\n\nIssue body\n",
            expect=2,
        )
        self.assertEqual(json.loads(self.run_cli("show").stdout)["events"], shown["events"])

    def test_intake_refuses_bad_input_and_differing_existing_copy(self):
        inputs = Path(self.temp.name) / "inputs"
        self.run_cli(
            "intake", "--input", "-", "--dir", str(inputs), stdin="", expect=2
        )
        inputs.mkdir(parents=True)
        (inputs / "issue.md").write_text("different text", encoding="utf-8")
        process = self.run_cli(
            "intake",
            "--input",
            "-",
            "--dir",
            str(inputs),
            stdin="new text",
            expect=2,
        )
        self.assertIn("exists with different content", process.stderr)
        self.run_cli("show", expect=2)

    def test_procedures_records_every_phase_in_one_call(self):
        self.init_task()
        pairs = (
            ("implement", "skills/implement/SKILL.md"),
            ("review", "skills/review/SKILL.md"),
            ("validate", "skills/validate/SKILL.md"),
            ("publish", "skills/publish/SKILL.md"),
        )
        args = []
        for phase, path in pairs:
            args += ["--procedure", f"{phase}={path}"]
        args += ["--repo-commit", BASE]
        result = json.loads(self.run_cli("procedures", *args).stdout)
        self.assertEqual(set(result), {phase for phase, _ in pairs})
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"].count("procedure"), 4)
        self.assertEqual(
            [(phase, shown["procedures"][phase]["path"]) for phase, _ in pairs],
            list(pairs),
        )
        for bad in (
            (),
            ("--procedure", "implement", "--repo-commit", BASE),
            ("--procedure", "deploy=skills/x.md", "--repo-commit", BASE),
            ("--procedure", "implement=", "--repo-commit", BASE),
            (
                "--procedure",
                "implement=a",
                "--procedure",
                "implement=b",
                "--repo-commit",
                BASE,
            ),
            ("--procedure", "implement=a", "--repo-commit", "main"),
        ):
            with self.subTest(bad=bad):
                self.run_cli("procedures", *bad, expect=2)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"].count("procedure"), 4)

    def test_dispatch_can_record_its_escalation_before_it(self):
        self.init_task()
        args = (
            "--session",
            "conv_3",
            "--agent",
            "builder-fallback",
            "--phase",
            "implement",
            "--title",
            "quota fallback fix",
            "--escalate-from",
            "builder",
            "--escalate-to",
            "builder-fallback",
            "--trigger",
            "quota-fallback",
        )
        self.run_cli("dispatch", *args)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"], ["init", "base", "escalation", "dispatch"])
        self.assertEqual(
            shown["escalations"][0]["trigger"], "quota-fallback"
        )
        self.assertEqual(shown["dispatches"][0]["session"], "conv_3")
        self.run_cli("dispatch", *args)
        self.assertEqual(json.loads(self.run_cli("show").stdout)["events"].count("escalation"), 1)
        process = self.run_cli(
            "dispatch",
            "--session",
            "conv_4",
            "--agent",
            "builder",
            "--phase",
            "implement",
            "--title",
            "partial",
            "--escalate-from",
            "builder",
            expect=2,
        )
        self.assertIn("go together", process.stderr)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(len(shown["dispatches"]), 1)
        process = self.run_cli(
            "dispatch",
            "--session",
            "conv_3",
            "--agent",
            "builder-strong",
            "--phase",
            "implement",
            "--title",
            "escalated fix",
            "--escalate-from",
            "builder",
            "--escalate-to",
            "builder-strong",
            "--trigger",
            "hard-at-intake",
            expect=2,
        )
        self.assertIn("already dispatched", process.stderr)

    def test_record_turn_records_dispatch_run_and_checks_in_one_call(self):
        self.init_task()
        report = Path(self.temp.name) / "conv_1-report.md"
        report.write_text(
            factory_report(
                head="none",
                checks=[
                    "checks: scripts/check => exit 0",
                    "checks: make deploy => deferred: no host",
                ],
            ),
            encoding="utf-8",
        )
        self.run_cli(
            "record-turn",
            "--session",
            "conv_1",
            "--agent",
            "builder",
            "--phase",
            "implement",
            "--title",
            "implement-1",
            "--report",
            str(report),
            "--head",
            SNAP,
            "--input",
            "-",
            stdin=self.block("conv_1", "builder", head=SNAP),
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(
            shown["events"], ["init", "base", "dispatch", "run", "check", "check"]
        )
        self.assertEqual(shown["dispatches"][0]["session"], "conv_1")
        self.assertEqual(shown["runs"][0]["phase"], "implement")
        self.assertEqual(shown["runs"][0]["verdict"], "DONE")
        self.assertEqual(
            [
                (
                    check["command"],
                    check.get("exit"),
                    check.get("deferred"),
                    check["session"],
                    check["agent"],
                    check["phase"],
                    check.get("head"),
                )
                for check in shown["checks"]
            ],
            [
                ("scripts/check", 0, None, "conv_1", "builder", "implement", SNAP),
                ("make deploy", None, "no host", "conv_1", "builder", "implement", SNAP),
            ],
        )

    def test_record_turn_uses_an_existing_dispatch_without_dispatch_flags(self):
        self.init_task()
        self.dispatch("conv_1", "builder", "implement")
        report = Path(self.temp.name) / "conv_1-report.md"
        report.write_text(factory_report(), encoding="utf-8")
        self.run_cli(
            "record-turn",
            "--report",
            str(report),
            "--input",
            "-",
            stdin=self.block("conv_1", "builder"),
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"], ["init", "base", "dispatch", "run"])
        self.assertEqual(shown["runs"][0]["verdict"], "DONE")
        self.assertEqual(shown["checks"], [])

    def test_record_turn_validates_before_appending_dispatch_or_run(self):
        self.init_task()
        report = Path(self.temp.name) / "conv_2-report.md"
        report.write_text("no report block\n", encoding="utf-8")
        process = self.run_cli(
            "record-turn",
            "--session",
            "conv_2",
            "--agent",
            "builder",
            "--phase",
            "implement",
            "--title",
            "implement-2",
            "--report",
            str(report),
            "--input",
            "-",
            stdin=self.block("conv_2", "builder"),
            expect=2,
        )
        self.assertIn("no FACTORY-REPORT block", process.stderr)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["dispatches"], [])
        self.assertEqual(shown["runs"], [])
        self.assertEqual(shown["checks"], [])
        good_report = Path(self.temp.name) / "conv_3-report.md"
        good_report.write_text(factory_report(), encoding="utf-8")
        process = self.run_cli(
            "record-turn",
            "--session",
            "conv_3",
            "--agent",
            "builder",
            "--phase",
            "implement",
            "--title",
            "implement-3",
            "--report",
            str(good_report),
            "--input",
            "-",
            stdin=self.block("conv_4", "builder"),
            expect=2,
        )
        self.assertIn("does not match --session", process.stderr)
        self.dispatch("conv_3", "builder", "implement")
        process = self.run_cli(
            "record-turn",
            "--session",
            "conv_3",
            "--agent",
            "critic",
            "--phase",
            "review",
            "--title",
            "implement-3",
            "--report",
            str(good_report),
            "--input",
            "-",
            stdin=self.block("conv_3", "builder"),
            expect=2,
        )
        self.assertIn("does not match the dispatched agent", process.stderr)
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["runs"], [])
        self.assertEqual(shown["checks"], [])

    # -- risk routing ------------------------------------------------------

    def test_risk_records_the_latest_route_result(self):
        self.init_task()
        standard = {
            "level": "standard",
            "backup": False,
            "rules": [],
            "matched": [],
        }
        process = self.run_cli(
            "risk",
            "--base",
            BASE,
            "--snapshot",
            SNAP,
            "--input",
            "-",
            stdin=json.dumps(standard),
        )
        printed = json.loads(process.stdout)
        self.assertEqual(printed["level"], "standard")
        self.assertFalse(printed["backup"])
        self.assertEqual(printed["base"], BASE)
        self.assertEqual(printed["snapshot"], SNAP)
        high = {
            "level": "high",
            "backup": True,
            "rules": ["backup"],
            "matched": [
                {
                    "rule": "backup",
                    "kind": "keyword",
                    "pattern": "prune",
                    "path": "backup.nix",
                    "side": "removed",
                    "change": "M",
                }
            ],
        }
        self.run_cli(
            "risk",
            "--base",
            BASE,
            "--snapshot",
            FINAL,
            "--input",
            "-",
            stdin=json.dumps(high),
        )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertEqual(shown["events"].count("risk"), 2)
        self.assertEqual(
            shown["risk"],
            {
                "base": BASE,
                "snapshot": FINAL,
                "level": "high",
                "backup": True,
                "rules": ["backup"],
                "matched": high["matched"],
            },
        )

    def test_risk_refuses_bad_input_and_appends_nothing(self):
        self.init_task()
        self.run_cli(
            "risk",
            "--base",
            BASE,
            "--snapshot",
            SNAP,
            "--input",
            "-",
            stdin="  ",
            expect=2,
        )
        bad_values = [
            "not json",
            "[]",
            json.dumps({"level": "other", "backup": False}),
            json.dumps({"level": "standard", "backup": "no"}),
            json.dumps({"level": "standard", "backup": False, "rules": "security"}),
            json.dumps(
                {"level": "standard", "backup": False, "matched": ["security"]}
            ),
        ]
        for value in bad_values:
            with self.subTest(value=value):
                self.run_cli(
                    "risk",
                    "--base",
                    BASE,
                    "--snapshot",
                    SNAP,
                    "--input",
                    "-",
                    stdin=value,
                    expect=2,
                )
        shown = json.loads(self.run_cli("show").stdout)
        self.assertIsNone(shown["risk"])
        self.assertNotIn("risk", shown["events"])


if __name__ == "__main__":
    unittest.main()
