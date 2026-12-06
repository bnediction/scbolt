"""Public configuration and routing for the global gene-name policy."""

from __future__ import annotations

import argparse
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "lib"))

from scbolt import cli  # noqa: E402
from scbolt.genes import (  # noqa: E402
    gene_name_standardization_enabled,
    get_gene_identifiers,
    match_gene_names,
)


class GeneNameStandardizationTests(unittest.TestCase):
    def test_only_user_inputs_can_disable_standardization(self) -> None:
        for source in ("user", "pipeline", "builtin"):
            with self.subTest(source=source):
                self.assertTrue(gene_name_standardization_enabled(True, source=source))
                self.assertEqual(
                    gene_name_standardization_enabled(False, source=source),
                    source != "user",
                )
        with self.assertRaises(ValueError):
            gene_name_standardization_enabled(False, source="unknown")

    def test_disabled_policy_does_not_load_ncbi_resources(self) -> None:
        with mock.patch.dict(sys.modules, {"bonesistools": None}):
            self.assertIsNone(get_gene_identifiers("mouse", standardize=False))

    def test_enabled_policy_uses_the_configured_resource(self) -> None:
        identifiers = mock.Mock()
        bonesistools = SimpleNamespace(
            resources=SimpleNamespace(ncbi=SimpleNamespace(identifiers=identifiers))
        )
        with mock.patch.dict(sys.modules, {"bonesistools": bonesistools}):
            result = get_gene_identifiers("mouse", "bundled")

        self.assertIs(result, identifiers.return_value)
        identifiers.assert_called_once_with(organism="mouse", version="bundled")

    def test_builtin_resources_are_loaded_even_when_user_names_are_preserved(
        self,
    ) -> None:
        converter = mock.Mock()
        factory = mock.Mock(return_value=converter)
        module = SimpleNamespace(
            resources=SimpleNamespace(ncbi=SimpleNamespace(identifiers=factory))
        )
        with mock.patch.dict(sys.modules, {"bonesistools": module}):
            self.assertIs(
                get_gene_identifiers("mouse", standardize=False, source="builtin"),
                converter,
            )

    def test_annotation_mapping_preserves_a_mixed_target_index(self) -> None:
        gene_ids = {"TP53": "7157", "HGNC:11998": "7157", "MYC": "4609", "4609": "4609"}
        converter = SimpleNamespace(
            convert_sequence=lambda values, **kwargs: [
                gene_ids.get(value) for value in values
            ]
        )
        targets = ["HGNC:11998", "4609", "unknown"]
        original = targets.copy()
        matches = match_gene_names(
            ["TP53", "MYC", "unknown", "absent"], targets, converter
        )
        self.assertEqual(
            matches,
            {
                "TP53": "HGNC:11998",
                "MYC": "4609",
                "unknown": "unknown",
                "absent": "absent",
            },
        )
        self.assertEqual(targets, original)

    def test_exact_annotation_names_take_priority_over_equivalent_aliases(self) -> None:
        converter = SimpleNamespace(
            convert_sequence=lambda values, **kwargs: ["1"] * len(values)
        )
        self.assertEqual(match_gene_names(["A"], ["alias", "A"], converter), {"A": "A"})
        with self.assertWarns(UserWarning):
            self.assertEqual(
                match_gene_names(["A"], ["alias", "other"], converter), {"A": "alias"}
            )

    def test_script_argument_defaults_to_true_and_accepts_false(self) -> None:
        parser = argparse.ArgumentParser()
        cli.add_gene_name_standardization_argument(parser)

        self.assertIs(parser.parse_args([]).standardize_gene_names, True)
        self.assertIs(
            parser.parse_args(
                ["--standardize-gene-names=false"]
            ).standardize_gene_names,
            False,
        )
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["--standardize-gene-names=sometimes"])

    def test_dry_run_routes_policy_to_preprocessing_and_all_inference_stages(self):
        result = self._make(
            "--always-make", "--dry-run", "__bn-submin", "STANDARDIZE_GENE_NAMES=false"
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("--standardize-gene-names true", result.stdout)
        self.assertIn("--input-origin pipeline", result.stdout)
        self.assertGreaterEqual(
            result.stdout.count("--standardize-gene-names false"), 8
        )
        for script in (
            "prep/filter.py",
            "infer/spec.py",
            "infer/selection.py",
            "infer/infer.py",
        ):
            self.assertIn(f"scripts/{script}", result.stdout)

    def test_external_count_files_are_explicit_user_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            files = [
                Path(temporary_directory) / f"{condition}.h5ad"
                for condition in ("ctrl", "treated")
            ]
            for file in files:
                file.touch()
            result = self._make(
                "--always-make",
                "--dry-run",
                "__filtering",
                "COUNT_FILES=" + " ".join(map(str, files)),
                "SRA_CTRL=",
                "SRA_TREATED=",
                "STANDARDIZE_GENE_NAMES=false",
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--input-origin user", result.stdout)

    def test_gene_name_policy_is_recorded_for_every_direct_consumer(self) -> None:
        modules = (
            "load-matrix",
            "load-signatures",
            "filtering",
            "spec",
            "max-nodes-soft",
            "max-consts",
            "max-nodes-relaxed",
            "max-nodes-seed",
            "max-nodes-lock",
            "bn-min",
            "bn-submin",
            "bn-diverse",
        )
        recipe = "gene-policy-test: ; @" + "; ".join(
            f"printf '%s\\n' '{module}: $(sensitive_params_{module})'"
            for module in modules
        )
        result = self._make("--eval", recipe, "gene-policy-test")

        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), len(modules))
        for line in lines:
            self.assertIn("STANDARDIZE_GENE_NAMES", line)

    def test_invalid_core_policy_is_rejected_before_execution(self) -> None:
        result = self._make("--dry-run", "__spec", "STANDARDIZE_GENE_NAMES=sometimes")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("standardize-gene-names", result.stderr)
        self.assertIn("supported values: true, false", result.stderr)

    def test_module_help_exposes_the_global_policy(self) -> None:
        result = subprocess.run(
            [
                str(REPO / "bin/scbolt"),
                "max-nodes-relaxed",
                "--help",
                f"--config={REPO / 'tests/fixtures/scbolt.yml'}",
            ],
            cwd=REPO,
            check=False,
            capture_output=True,
            text=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("standardize-gene-names", result.stdout)
        self.assertIn("true (true | false)", result.stdout)
        self.assertIn("match exactly", result.stdout)
        self.assertIn(
            "Built-in resources and GEO/aligner outputs are always standardized.",
            result.stdout,
        )

    def test_completion_offers_boolean_values(self) -> None:
        result = subprocess.run(
            [
                "bash",
                "-c",
                'source "$1"; _scbolt_option_values --standardize-gene-names=',
                "bash",
                str(REPO / "bin/completion.bash"),
            ],
            check=False,
            capture_output=True,
            text=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "true false")

    def _make(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "make",
                "--no-print-directory",
                "-f",
                str(REPO / "Makefile"),
                "PARAMS=tests/fixtures/params.mk",
                "LOGGING=false",
                *args,
            ],
            cwd=REPO,
            check=False,
            capture_output=True,
            text=True,
        )


if __name__ == "__main__":
    unittest.main()
