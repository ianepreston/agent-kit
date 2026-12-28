import contextlib
import importlib.util
import io
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).with_name("opencode_variants.py").resolve()


def load_script():
    spec = importlib.util.spec_from_file_location("_test_opencode_variants", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODELS = {
    "location": {"directory": "/repo"},
    "data": [
        {
            "providerID": "opencode-go",
            "id": "model-a",
            "variants": [
                {"id": "low", "settings": {"reasoningEffort": "low"}},
                {"id": "high", "settings": {"reasoningEffort": "high"}},
                {"id": "max", "settings": {"reasoningEffort": "max"}},
            ],
        },
        {
            "providerID": "opencode-go",
            "id": "no-variants",
            "variants": [],
        },
        {
            "providerID": "opencode-go",
            "id": "string-variants",
            "variants": ["low", "low", "high"],
        },
    ],
}


class OpencodeVariantsTests(unittest.TestCase):
    def test_split_model_ref_splits_provider_at_first_slash(self):
        module = load_script()
        self.assertEqual(
            module.split_model_ref("openrouter/acme/model-x"),
            ("openrouter", "acme/model-x"),
        )
        self.assertIsNone(module.split_model_ref("model-x"))
        self.assertIsNone(module.split_model_ref("/model-x"))
        self.assertIsNone(module.split_model_ref("provider/"))

    def test_variants_for_model_returns_variant_ids_or_none(self):
        module = load_script()
        self.assertEqual(
            module.variants_for_model(MODELS, "opencode-go/model-a"),
            ["low", "high", "max"],
        )
        self.assertEqual(
            module.variants_for_model(MODELS, "opencode-go/no-variants"), []
        )
        self.assertEqual(
            module.variants_for_model(MODELS, "opencode-go/string-variants"),
            ["low", "high"],
        )
        self.assertIsNone(
            module.variants_for_model(MODELS, "opencode-go/missing")
        )
        with self.assertRaises(ValueError):
            module.variants_for_model({"data": "not-a-list"}, "opencode-go/x")
        with self.assertRaises(ValueError):
            module.variants_for_model(MODELS, "missing-provider")

    def run_main(self, module, argv, payload=None, error=None):
        stdout = io.StringIO()
        stderr = io.StringIO()
        fetch = (
            mock.Mock(side_effect=error)
            if error is not None
            else mock.Mock(return_value=payload)
        )
        with mock.patch.object(module, "fetch_models", fetch), contextlib.redirect_stdout(
            stdout
        ), contextlib.redirect_stderr(stderr):
            returncode = module.main(argv)
        return returncode, stdout.getvalue(), stderr.getvalue()

    def test_cli_prints_variants_and_reports_lookup_and_errors(self):
        module = load_script()
        returncode, out, err = self.run_main(
            module, ["opencode-go/model-a"], MODELS
        )
        self.assertEqual(returncode, 0)
        self.assertEqual(out, "low\nhigh\nmax\n")
        self.assertEqual(err, "")

        returncode, out, err = self.run_main(module, ["opencode-go/missing"], MODELS)
        self.assertEqual(returncode, 1)
        self.assertEqual(out, "")
        self.assertIn("is not in the OpenCode catalog", err)

        returncode, out, err = self.run_main(
            module, ["opencode-go/model-a"], error=RuntimeError("boom")
        )
        self.assertEqual(returncode, 2)
        self.assertIn("opencode_variants: RuntimeError: boom", err)

        returncode, out, err = self.run_main(module, ["no-slash"], MODELS)
        self.assertEqual(returncode, 2)
        self.assertIn("expected provider/model", err)

        returncode, out, err = self.run_main(module, [], MODELS)
        self.assertEqual(returncode, 2)
        self.assertIn("usage: opencode_variants.py", err)


if __name__ == "__main__":
    unittest.main()
