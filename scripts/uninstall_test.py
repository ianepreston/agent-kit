import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).with_name("uninstall.py").resolve()
REPO = SCRIPT.parent.parent
INSTALL = REPO / "install"


class UninstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tiers = self.root / "tiers.env"
        self.write_tiers(["builder", "critic", "critic_strong"])

    def write_tiers(self, agents):
        lines = ["# test tiers\n"]
        for agent in agents:
            lines.append(f"AGENT_{agent.replace('-', '_')}=role:tier\n")
        self.tiers.write_text("".join(lines), encoding="utf-8")

    def load_script(self):
        spec = importlib.util.spec_from_file_location("_test_uninstall", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def suffix_headings(self, out):
        headings = []
        for line in out.splitlines():
            if line == "installed agents not declared in tiers.env:":
                break
            if line.startswith("  ") and not line.startswith("    "):
                headings.append(line.strip())
        return headings

    def run_uninstall(self, argv, installed, remove_codes=None, tiers=None):
        module = self.load_script()
        calls = []
        remove_codes = list(remove_codes or [])
        tiers = tiers or self.tiers

        def fake_run(command, **kwargs):
            if command[:3] == ["omnigent", "agent", "remove"]:
                calls.append((list(command), kwargs))
                returncode = remove_codes.pop(0) if remove_codes else 0
                return subprocess.CompletedProcess(command, returncode)
            if len(command) == 3 and command[1] == "-I":
                return subprocess.CompletedProcess(
                    command,
                    0,
                    stdout=json.dumps(installed),
                    stderr="",
                )
            raise AssertionError(f"unexpected command {command!r}")

        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.object(
            module, "cli_python", return_value=Path("/fake/python")
        ), mock.patch.object(
            module.subprocess, "run", side_effect=fake_run
        ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            returncode = module.main([*argv, "--tiers", str(tiers)])
        return returncode, stdout.getvalue(), stderr.getvalue(), calls

    def test_dry_run_prints_names_and_ids_and_removes_nothing(self):
        installed = {
            "builder": {"id": "live-builder", "version": 1},
            "critic": {"id": "live-critic", "version": 1},
            "critic-strong": {"id": "live-critic-strong", "version": 1},
            "builder-cand": {"id": "id-b", "version": 1},
            "critic-cand": {"id": "id-c", "version": 2},
            "critic-strong-cand": {"id": "id-cs", "version": 3},
            "builder-other": {"id": "id-other", "version": 1},
            "oldrole-cand": {"id": "id-old", "version": 1},
        }
        returncode, out, err, calls = self.run_uninstall(
            ["--remove", "--suffix", "cand", "--dry-run"], installed
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("dry-run: would remove builder-cand id id-b", out)
        self.assertIn("dry-run: would remove critic-cand id id-c", out)
        self.assertIn("dry-run: would remove critic-strong-cand id id-cs", out)
        self.assertNotIn("builder-other", out)
        self.assertNotIn("live-builder", out)
        self.assertIn("oldrole-cand id id-old", err)
        self.assertIn("not declared in tiers.env", err)
        self.assertIn("not removed", err)

    def test_remove_keeps_cli_confirmation_unless_yes(self):
        installed = {
            "builder-cand": {"id": "id-b", "version": 1},
            "critic-cand": {"id": "id-c", "version": 1},
        }
        returncode, out, err, calls = self.run_uninstall(
            ["--remove", "--suffix", "cand"], installed
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(
            [command for command, _ in calls],
            [
                ["omnigent", "agent", "remove", "builder-cand"],
                ["omnigent", "agent", "remove", "critic-cand"],
            ],
        )
        self.assertIn("removing builder-cand id id-b", out)
        self.assertEqual(err, "")

        returncode, out, err, calls = self.run_uninstall(
            ["--remove", "--suffix", "cand", "--yes"], installed
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(
            [command for command, _ in calls],
            [
                ["omnigent", "agent", "remove", "--yes", "builder-cand"],
                ["omnigent", "agent", "remove", "--yes", "critic-cand"],
            ],
        )

    def test_overlapping_agent_names_match_exact_full_suffix_names(self):
        installed = {"critic-strong-x": {"id": "id-csx", "version": 1}}
        for suffix in ("strong-x", "x"):
            with self.subTest(suffix=suffix):
                returncode, out, err, calls = self.run_uninstall(
                    ["--remove", "--suffix", suffix, "--dry-run"], installed
                )
                self.assertEqual(returncode, 0)
                self.assertEqual(calls, [])
                self.assertIn(
                    "dry-run: would remove critic-strong-x id id-csx", out
                )
                self.assertNotIn("warning", err)

    def test_names_are_matched_exactly_not_as_substrings(self):
        installed = {
            "builder-cand-extra": {"id": "id-extra", "version": 1},
            "builder-candidate": {"id": "id-candidate", "version": 1},
        }
        returncode, out, err, calls = self.run_uninstall(
            ["--remove", "--suffix", "cand"], installed
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("no installed agents for suffix 'cand'", out)
        self.assertEqual(err, "")

    def test_live_agent_is_never_removed_even_when_name_collides(self):
        installed = {
            "critic-strong": {"id": "live-cs", "version": 1},
        }
        returncode, out, err, calls = self.run_uninstall(
            ["--remove", "--suffix", "strong"], installed
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("no installed agents for suffix 'strong'", out)
        self.assertEqual(err, "")

    def test_suffix_with_no_installed_agents_is_reported(self):
        installed = {"builder": {"id": "live-b", "version": 1}}
        returncode, out, err, calls = self.run_uninstall(
            ["--remove", "--suffix", "missing"], installed
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(calls, [])
        self.assertEqual(
            out.strip(),
            "uninstall: no installed agents for suffix 'missing' declared in tiers.env",
        )
        self.assertEqual(err, "")

    def test_stale_agent_of_suffix_is_reported_and_not_removed(self):
        self.write_tiers(["builder"])
        installed = {"old-role-cand": {"id": "id-old", "version": 1}}
        returncode, out, err, calls = self.run_uninstall(
            ["--remove", "--suffix", "cand"], installed
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("no installed agents for suffix 'cand'", out)
        self.assertIn("old-role-cand id id-old", err)
        self.assertIn("not declared in tiers.env", err)
        self.assertIn("not removed", err)

    def test_remove_stops_when_cli_remove_fails(self):
        installed = {
            "builder-cand": {"id": "id-b", "version": 1},
            "critic-cand": {"id": "id-c", "version": 1},
        }
        returncode, out, err, calls = self.run_uninstall(
            ["--remove", "--suffix", "cand"], installed, remove_codes=[1]
        )
        self.assertEqual(returncode, 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("exited 1", err)

    def test_list_suffixes_shows_suffixes_ids_and_leftovers(self):
        installed = {
            "builder": {"id": "live-b", "version": 1},
            "critic": {"id": "live-c", "version": 1},
            "builder-cand": {"id": "id-b", "version": 1},
            "critic-strong-x": {"id": "id-csx", "version": 1},
            "oldrole-old": {"id": "id-old", "version": 1},
        }
        returncode, out, err, calls = self.run_uninstall(
            ["--list-suffixes"], installed
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(calls, [])
        self.assertEqual(err, "")
        self.assertIn("installed suffixes:", out)
        self.assertEqual(self.suffix_headings(out), ["cand", "x"])
        self.assertIn("builder-cand id id-b (agent builder)", out)
        self.assertIn("critic-strong-x id id-csx (agent critic-strong)", out)
        self.assertIn(
            "alternate reading: agent critic with suffix strong-x", out
        )
        self.assertIn("installed agents not declared in tiers.env:", out)
        self.assertIn("oldrole-old id id-old", out)
        self.assertNotIn("  builder\n", out)

    def test_list_suffixes_full_install_has_only_the_installed_suffix(self):
        module = self.load_script()
        declared = module.declared_agents(REPO / "tiers.env")
        installed = {
            f"{agent}-cand": {"id": f"id-{index}", "version": 1}
            for index, agent in enumerate(declared)
        }
        returncode, out, err, calls = self.run_uninstall(
            ["--list-suffixes"], installed, tiers=REPO / "tiers.env"
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(err, "")
        self.assertEqual(calls, [])
        self.assertEqual(self.suffix_headings(out), ["cand"])
        strong_index = declared.index("builder-strong")
        self.assertIn(
            f"builder-strong-cand id id-{strong_index} (agent builder-strong)",
            out,
        )
        self.assertIn(
            "alternate reading: agent builder with suffix strong-cand", out
        )
        self.assertIn(
            "alternate reading: agent critic with suffix strong-cand", out
        )
        self.assertIn(
            "alternate reading: agent builder with suffix fallback-cand", out
        )
        self.assertIn(
            "alternate reading: agent critic with suffix alt-cand", out
        )
        self.assertNotIn("  strong-cand\n", out)
        self.assertNotIn("  fallback-cand\n", out)
        self.assertNotIn("  alt-cand\n", out)

    def test_script_is_directly_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        process = subprocess.run(
            [str(SCRIPT), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("--list-suffixes", process.stdout)

    def test_list_suffixes_reports_no_suffixes_or_no_agents(self):
        returncode, out, err, calls = self.run_uninstall(
            ["--list-suffixes"],
            {"builder": {"id": "live-b", "version": 1}},
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(out.strip(), "uninstall: no installed suffixes")
        self.assertEqual(calls, [])

        returncode, out, err, calls = self.run_uninstall(
            ["--list-suffixes"], {}
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(out.strip(), "uninstall: no installed agents")
        self.assertEqual(calls, [])

    def test_cli_rejects_missing_or_empty_suffix(self):
        cases = [
            ["--remove"],
            ["--remove", "--suffix", ""],
            ["--suffix", ""],
            ["--list-suffixes", "--remove"],
            ["--list-suffixes", "--suffix", "cand"],
            [],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                process = subprocess.run(
                    [sys.executable, str(SCRIPT), *argv],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(process.returncode, 0)
                self.assertIn("uninstall.py:", process.stderr)

    def test_cli_python_reads_the_omnigent_shebang(self):
        module = self.load_script()
        bindir = self.root / "bin"
        bindir.mkdir()
        cli = bindir / "omnigent"
        cli.write_text(f"#!{sys.executable}\n", encoding="utf-8")
        cli.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": str(bindir)}):
            python = module.cli_python()
        self.assertEqual(python.resolve(), Path(sys.executable).resolve())

    def test_install_delegates_remove_and_list_to_uninstall_script(self):
        kit = self.root / "kit"
        (kit / "scripts").mkdir(parents=True)
        shutil.copy2(INSTALL, kit / "install")
        (kit / "tiers.env").write_text(
            "AGENT_builder=builder:build\n", encoding="utf-8"
        )
        (kit / "scripts" / "uninstall.py").write_text(
            "import json, sys\nprint(json.dumps(sys.argv[1:]))\n",
            encoding="utf-8",
        )
        bindir = self.root / "bin"
        bindir.mkdir()
        omnigent = bindir / "omnigent"
        omnigent.write_text(f"#!{sys.executable}\n", encoding="utf-8")
        omnigent.chmod(0o755)
        env = dict(os.environ)
        env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")

        cases = [
            (
                ["--remove", "--suffix", "cand", "--dry-run", "--yes"],
                ["--remove", "--suffix", "cand", "--dry-run", "--yes"],
            ),
            (
                ["--list-suffixes"],
                ["--list-suffixes"],
            ),
        ]
        for argv, expected in cases:
            with self.subTest(argv=argv):
                process = subprocess.run(
                    [str(kit / "install"), *argv],
                    capture_output=True,
                    text=True,
                    env=env,
                    check=False,
                )
                self.assertEqual(
                    process.returncode,
                    0,
                    f"stdout: {process.stdout}\nstderr: {process.stderr}",
                )
                self.assertEqual(json.loads(process.stdout), expected)

        process = subprocess.run(
            [
                str(kit / "install"),
                "--remove",
                "--suffix",
                "cand",
                "--tiers",
                str(self.tiers),
            ],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(
            json.loads(process.stdout),
            ["--remove", "--suffix", "cand", "--tiers", str(self.tiers)],
        )

        process = subprocess.run(
            [
                str(kit / "install"),
                "--remove",
                "--suffix",
                "cand",
                "--yes",
                "builder",
            ],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("--remove does not take AGENT arguments", process.stderr)
        self.assertEqual(process.stdout, "")


if __name__ == "__main__":
    unittest.main()
