"""HVG selection and scope resolution without scientific dependencies."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "lib"))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hvg = load_module("scbolt_hvg_test", "lib/scbolt/omics/_hvg.py")
anndata_helpers = load_module("scbolt_anndata_test", "lib/scbolt/omics/_anndata.py")


class FeatureNames(list):
    def __getitem__(self, selection):
        if isinstance(selection, list):
            return [value for value, selected in zip(self, selection) if selected]
        return super().__getitem__(selection)


class FeatureMetadata(dict):
    @property
    def highly_variable(self):
        return self["highly_variable"]


class BinarizationHvgTests(unittest.TestCase):
    def test_shared_selection_clears_omics_mask_and_preserves_settings(self):
        adata = SimpleNamespace(
            n_vars=3,
            var_names=FeatureNames(["A", "B", "C"]),
            var=FeatureMetadata(highly_variable=[True, False, False], means=[1, 2, 3]),
        )

        def estimate(data, **kwargs):
            self.assertNotIn("highly_variable", data.var)
            self.assertNotIn("means", data.var)
            data.var["highly_variable"] = [False, True, False]

        estimate_mock = Mock(side_effect=estimate)
        backend = SimpleNamespace(
            omics=SimpleNamespace(pp=SimpleNamespace(hvg=estimate_mock))
        )
        with patch.dict(sys.modules, {"bonesistools": backend}):
            features = hvg.highly_variable_features(
                adata,
                expression="counts",
                method="loess",
                span=0.4,
                n_bins=12,
                n_features=1,
                batch_key="condition",
            )
        self.assertEqual(features, ["B"])
        estimate_mock.assert_called_once_with(
            adata,
            expression="counts",
            method="loess",
            span=0.4,
            n_bins=12,
            n_features=1,
            batch_key="condition",
            batch_selection="rank",
        )


class PriorHvgReaderTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary_directory.name)
        self.source = self.directory / "input.h5ad"
        self.source.touch()
        self.adata = SimpleNamespace(
            n_obs=10,
            n_vars=3,
            var_names=["A", "B", "C"],
            layers={"log-norm": object()},
            obs={},
        )
        with patch.dict(
            sys.modules,
            {
                "anndata": SimpleNamespace(read_h5ad=Mock(return_value=self.adata)),
                "numpy": SimpleNamespace(),
                "pandas": SimpleNamespace(),
                "scipy": SimpleNamespace(sparse=SimpleNamespace()),
                "scbolt.omics": SimpleNamespace(
                    highly_variable_features=Mock(return_value=["B"]),
                    include_available_features=anndata_helpers.include_available_features,
                ),
            },
        ):
            self.module = load_module(
                "scbolt_prior_hvg_test", "scripts/infer/prior_scope.py"
            )
        self.settings = dict(
            method="binning",
            expression="log-norm",
            number=1,
            span=0.3,
            bins=20,
            batch=None,
            include_features=["C", "C", "missing"],
        )

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_reader_keeps_available_include_nodes(self):
        with patch.object(self.module.console, "print_task"):
            genes = self.module.read_hvg_genes(self.source, **self.settings)
        self.assertEqual(genes, {"B", "C"})
        self.module.highly_variable_features.assert_called_once_with(
            self.adata,
            expression="log-norm",
            method="binning",
            span=0.3,
            n_bins=20,
            n_features=1,
            batch_key=None,
        )

    def test_missing_expression_layer_is_unavailable(self):
        self.adata.layers.clear()
        with self.assertRaisesRegex(
            self.module.PriorGeneSourceUnavailable, "no 'log-norm' layer"
        ):
            self.module.read_hvg_genes(self.source, **self.settings)

    def test_numerical_failure_is_unavailable(self):
        self.module.highly_variable_features.side_effect = ValueError("singular fit")
        with patch.object(self.module.console, "print_task"):
            with self.assertRaisesRegex(
                self.module.PriorGeneSourceUnavailable, "singular fit"
            ):
                self.module.read_hvg_genes(self.source, **self.settings)

    def test_invalid_top_is_not_a_fallback(self):
        self.settings["number"] = 4
        with self.assertRaisesRegex(ValueError, "bin-hvg-top=4 exceeds"):
            self.module.read_hvg_genes(self.source, **self.settings)

    def test_cli_fallback_warns_and_records_effective_input(self):
        import json

        self.adata.layers.clear()
        metadata = self.directory / "scope.json"
        genes = self.directory / "genes.txt"
        binary = self.directory / "bin.csv"
        binary.touch()
        arguments = [
            "prior_scope.py",
            "--scope",
            "hvg",
            "--metadata",
            str(metadata),
            "--genes",
            str(genes),
            "--hvg-h5ad-file",
            str(self.source),
            "--binarization-file",
            str(binary),
        ]
        with (
            patch.object(sys, "argv", arguments),
            patch.object(
                self.module, "read_binarization_genes", return_value={"A", "B", "C"}
            ),
            patch.object(self.module.console, "print_warning") as warning,
            patch.object(self.module.console, "print_info"),
        ):
            self.module.main()
        self.assertIn("Using prior-gene-scope=input", warning.call_args.args[0])
        descriptor = json.loads(metadata.read_text())
        self.assertEqual(descriptor["requested"], "hvg")
        self.assertEqual(descriptor["effective"], "input")
        self.assertEqual(descriptor["status"], "fallback")
        self.assertEqual(descriptor["hvg_parameters"]["method"], "binning")
        self.assertEqual(genes.read_text(), "A\nB\nC\n")


if __name__ == "__main__":
    unittest.main()
