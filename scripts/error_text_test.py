import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import error_text  # noqa: E402


class ErrorTextTests(unittest.TestCase):
    def test_error_line_has_class_message_and_one_line(self):
        line = error_text.error_line(
            ValueError("first line\nsecond\tline\r\nthird"),
            prefix="task_state",
        )
        self.assertEqual(
            line, "task_state: ValueError: first line second line third"
        )
        self.assertNotIn("\n", line)
        self.assertNotIn("\t", line)

    def test_error_line_is_at_most_200_characters(self):
        line = error_text.error_line(
            RuntimeError("x" * 500), prefix="pipeline"
        )
        self.assertLessEqual(len(line), error_text.MAX_ERROR_CHARS)
        self.assertEqual(len(line), 200)
        self.assertTrue(line.startswith("pipeline: RuntimeError: "))
        self.assertTrue(line.endswith("..."))
        short = error_text.error_line("boom", error_class="Error", max_chars=20)
        self.assertLessEqual(len(short), 20)

    def test_error_class_defaults_to_the_exception_type(self):
        self.assertEqual(
            error_text.error_line(KeyError("missing")),
            "KeyError: 'missing'",
        )
        self.assertTrue(
            error_text.error_line("plain text").startswith("Error: plain text")
        )
        self.assertEqual(error_text.error_line(RuntimeError()), "RuntimeError")

    def test_home_paths_become_tilde(self):
        home = Path.home()
        line = error_text.error_line(
            OSError(f"cannot open {home / 'project' / 'file.py'}: denied")
        )
        self.assertIn("~", line)
        self.assertNotIn(str(home), line)
        self.assertIn("~/project/file.py", line)
        generic = error_text.error_line(
            "failed reading /home/example-user/src/file.txt"
        )
        self.assertIn("~/src/file.txt", generic)
        self.assertNotIn("example-user", generic)
        users = error_text.error_line("missing /Users/example-user/a")
        self.assertIn("~/a", users)
        self.assertNotIn("example-user", users)

    def test_temp_paths_become_tmp(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.md"
            line = error_text.error_line(OSError(f"no such file: {path}"))
        self.assertIn("<tmp>", line)
        self.assertNotIn(directory, line)
        self.assertNotIn("report.md", line)
        literal = error_text.error_line("open /tmp/example/secret.txt failed")
        self.assertIn("<tmp>", literal)
        self.assertNotIn("/tmp/example", literal)
        self.assertNotIn("secret.txt", literal)

    def test_tokens_keys_and_account_ids_are_redacted(self):
        cases = [
            (
                "auth failed for ghp_abcdefghijklmnopqrstuvwxyz0123456789",
                "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
            ),
            ("model failed with sk-ant-abcdefghijklmnop", "sk-ant-abcdefghijklmnop"),
            ("aws AKIAABCDEFGHIJKLMNOP rejected", "AKIAABCDEFGHIJKLMNOP"),
            ("api_key=super-secret-value failed", "super-secret-value"),
            ("token: abc123def456 rejected", "abc123def456"),
            ("password=hunter2 denied", "hunter2"),
            ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9", "eyJhbGciOiJIUzI1NiJ9"),
            ("Bearer opaque-token-value", "opaque-token-value"),
            ("fetch https://user:secretpass@example.invalid/x", "secretpass"),
            ("account_id=123456789 failed", "123456789"),
            ("installation id 987654321 failed", "987654321"),
            ("user_id: 42 missing", "42"),
        ]
        for text, secret in cases:
            with self.subTest(text=text):
                line = error_text.error_line(text)
                self.assertNotIn(secret, line)
                self.assertIn(error_text.REDACTED, line)

    def test_ordinary_error_text_is_kept(self):
        line = error_text.error_line(
            "report file not found: .worktrees/issue-1.inputs/x-report.md",
            prefix="task_state",
            error_class="StateError",
        )
        self.assertEqual(
            line,
            "task_state: StateError: report file not found: "
            ".worktrees/issue-1.inputs/x-report.md",
        )
        notes = error_text.error_line(
            "usage input has no model tokens or cost", error_class="StateError"
        )
        self.assertEqual(
            notes, "StateError: usage input has no model tokens or cost"
        )

    def test_sanitize_text_collapses_control_characters(self):
        self.assertEqual(
            error_text.sanitize_text("a\x00b\tc\n d"), "a b c d"
        )

    def load_script(self, name):
        path = Path(__file__).with_name(name)
        spec = importlib.util.spec_from_file_location(f"_test_{name[:-3]}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_harness_ready_reports_a_sanitized_error_line(self):
        module = self.load_script("harness_ready.py")
        cli = types.ModuleType("omnigent.cli")
        cli._load_existing_host_id = lambda: "host-1"
        routing = types.ModuleType("omnigent.smart_routing_cli")
        routing._get_json = mock.Mock(
            side_effect=RuntimeError("failed at /tmp/example/x token=abc123")
        )
        omnigent = types.ModuleType("omnigent")
        stderr = io.StringIO()
        server = types.SimpleNamespace(stdout="https://example.invalid\n")
        with mock.patch.dict(
            sys.modules,
            {
                "omnigent": omnigent,
                "omnigent.cli": cli,
                "omnigent.smart_routing_cli": routing,
            },
        ), mock.patch.object(module.subprocess, "run", return_value=server), \
                contextlib.redirect_stderr(stderr):
            self.assertEqual(module.main(), 2)
        line = stderr.getvalue().strip()
        self.assertTrue(line.startswith("harness_ready: RuntimeError: "))
        self.assertIn("<tmp>", line)
        self.assertNotIn("/tmp/example", line)
        self.assertNotIn("abc123", line)
        self.assertLessEqual(len(line), 200)

    def test_agent_ids_reports_a_sanitized_error_line(self):
        module = self.load_script("agent_ids.py")
        rows = [
            {"name": "builder", "id": "a", "version": "1"},
            {"name": "builder", "id": "b", "version": "1"},
        ]
        cli = types.ModuleType("omnigent.cli")
        cli._agent_api_client = lambda config: contextlib.nullcontext(None)
        cli._list_agents = lambda client: rows
        omnigent = types.ModuleType("omnigent")
        stderr = io.StringIO()
        with mock.patch.dict(
            sys.modules, {"omnigent": omnigent, "omnigent.cli": cli}
        ), contextlib.redirect_stderr(stderr):
            self.assertEqual(module.main(), 2)
        line = stderr.getvalue().strip()
        self.assertEqual(
            line, "agent_ids: AgentIdsError: two agents are named 'builder'"
        )
        self.assertLessEqual(len(line), 200)

    def test_cli_prints_a_sanitized_line(self):
        import subprocess

        script = Path(__file__).with_name("error_text.py")
        process = subprocess.run(
            [sys.executable, str(script), "failed at /tmp/example/x\nnext"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(process.returncode, 0)
        self.assertEqual(process.stdout.count("\n"), 1)
        self.assertIn("<tmp>", process.stdout)
        self.assertNotIn("/tmp/example", process.stdout)


if __name__ == "__main__":
    unittest.main()
