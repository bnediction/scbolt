"""Run with scbolt-core to exercise the real NCBI identifier converter."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

import anndata as ad
import bonesistools as bt
import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "lib"))

from scbolt.genes import (  # noqa: E402
    gene_name_standardization_enabled,
    match_gene_names,
    standardize_anndata_genes,
)


def load_script(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GeneIdentifierPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.identifiers = bt.resources.ncbi.identifiers(
            organism="mouse", version="bundled"
        )
        cls.filtering = load_script("scbolt_filter_policy", "scripts/prep/filter.py")
        cls.goea = load_script("scbolt_goea_policy", "scripts/clust/goea.py")

    def test_auto_standardization_handles_mixed_and_unknown_identifiers(self) -> None:
        names = ["Trp53", "14013", "ENSMUSG00000060036", "ENSMUSG99999999999"]
        adata = ad.AnnData(np.array([[1, 2, 3, 4]]), var=pd.DataFrame(index=names))
        counts = adata.X

        standardize_anndata_genes(adata, self.identifiers)

        self.assertEqual(
            list(adata.var_names), ["Trp53", "Mecom", "Rpl3", "ENSMUSG99999999999"]
        )
        self.assertEqual(list(adata.var["symbol"]), names)
        self.assertIs(adata.X, counts)

    def test_false_preserves_user_names_but_not_pipeline_names(self) -> None:
        for source in ("user", "pipeline"):
            with self.subTest(source=source):
                names = ["22059", "ENSMUSG00000060036"]
                adata = ad.AnnData(np.ones((2, 2)), var=pd.DataFrame(index=names))
                if gene_name_standardization_enabled(False, source=source):
                    standardize_anndata_genes(adata, self.identifiers)
                self.assertEqual(
                    list(adata.var_names),
                    names if source == "user" else ["Trp53", "Rpl3"],
                )

    def test_annotation_mapping_does_not_change_expression_or_names(self) -> None:
        names = ["22059", "ENSMUSG00000027684", "Rpl3", "unknown"]
        adata = ad.AnnData(np.arange(8).reshape((2, 4)), var=pd.DataFrame(index=names))
        counts = adata.X.copy()

        matches = match_gene_names(
            ["Trp53", "Mecom", "Rpl3", "unknown"], adata.var_names, self.identifiers
        )

        self.assertEqual(list(matches.values()), names)
        self.assertEqual(list(adata.var_names), names)
        np.testing.assert_array_equal(adata.X, counts)

    def test_mitochondrial_and_ribosomal_annotations_accept_mixed_names(self) -> None:
        names = ["17708", "ENSMUSG00000060036", "Trp53", "unknown"]
        adata = ad.AnnData(np.ones((2, 4)), var=pd.DataFrame(index=names))

        bt.omics.pp.mitochondrial_genes(
            adata, index_type="auto", identifiers=self.identifiers, key="mt"
        )
        bt.omics.pp.ribosomal_genes(
            adata, index_type="auto", identifiers=self.identifiers, key="rps"
        )

        self.assertEqual(list(adata.var["mt"]), [True, False, False, False])
        self.assertEqual(list(adata.var["rps"]), [False, True, False, False])
        self.assertEqual(list(adata.var_names), names)

    def test_cell_cycle_pairs_follow_the_preserved_input_namespace(self) -> None:
        pairs = {"G1": pd.DataFrame([["ENSMUSG00000059552", "ENSMUSG00000027684"]])}
        converted = self.filtering.marker_pairs_converter(
            pairs, self.identifiers, target_names=["22059", "Mecom"]
        )

        self.assertEqual(converted, {"G1": [["22059", "Mecom"]]})
        self.assertEqual(pairs["G1"].iat[0, 0], "ENSMUSG00000059552")

    def test_duplicate_count_merging_is_independent_of_standardization(self) -> None:
        for standardize in (False, True):
            with self.subTest(standardize=standardize):
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    adata = ad.AnnData(
                        np.array([[1, 2, 4]]),
                        var=pd.DataFrame(index=["Trp53", "Trp53", "22059"]),
                    )
                    if standardize:
                        standardize_anndata_genes(adata, self.identifiers)
                    bt.omics.pp.merge_duplicate_vars(adata, copy=False)
                self.assertEqual(
                    list(adata.var_names),
                    ["Trp53"] if standardize else ["Trp53", "22059"],
                )
                np.testing.assert_array_equal(
                    adata.X, [[7]] if standardize else [[3, 4]]
                )

    def test_go_annotations_resolve_each_gene_without_mutating_sources(self) -> None:
        names = ["Trp53", "14013", "ENSMUSG00000060036", "unknown"]
        original = names.copy()

        self.assertEqual(
            self.goea.annotation_gene_ids(names, self.identifiers),
            {22059, 14013, 27367},
        )
        self.assertEqual(names, original)

    def test_geo_duplicate_counts_are_merged_even_with_policy_false(self) -> None:
        geo = load_script("scbolt_geo_policy", "scripts/download/load_geo.py")
        adata = ad.AnnData(
            np.array([[1, 2, 4]]),
            var=pd.DataFrame(
                {"symbol": ["Trp53", "Trp53", "Rpl3"]}, index=["a", "b", "c"]
            ),
        )
        with tempfile.TemporaryDirectory() as directory:
            argv = [
                "load_geo.py",
                "GSM123",
                str(Path(directory) / "counts.h5ad"),
                "--standardize-gene-names",
                "false",
            ]
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(geo.bt.omics.io, "from_geo", return_value=adata),
                mock.patch.object(geo.omics, "write_h5ad") as write,
            ):
                geo.main()
        result = write.call_args.args[0]
        self.assertEqual(set(result.var_names), {"Trp53", "Rpl3"})
        self.assertEqual(result.to_df(layer="counts")["Trp53"].iloc[0], 3)


if __name__ == "__main__":
    unittest.main()
