"""Unit tests for transcriptomic restriction of prior networks."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "lib"))

from scbolt.inference._prior import (  # noqa: E402
    PriorGeneSourceUnavailable,
    load_prior_gene_set,
    resolve_prior_gene_scope,
    write_prior_gene_scope,
)


def touch(path: Path) -> Path:
    path.write_text("", encoding="utf-8")
    return path


def write_genes(path: Path, *genes: str) -> Path:
    path.write_text("".join(f"{gene}\n" for gene in genes), encoding="utf-8")
    return path


class PriorGeneScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary_directory.name)
        self.genes_file = self.directory / "prior-genes.txt"

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_input_prefers_binarization_columns(self) -> None:
        binarization = touch(self.directory / "binarization.csv")
        h5ad = touch(self.directory / "late.h5ad")
        h5ad_reads = []

        descriptor = self._resolve(
            "input",
            binarization_file=binarization,
            h5ad_files=[h5ad],
            binarization_gene_reader=lambda _: {"A", "B"},
            input_gene_reader=lambda path: h5ad_reads.append(path) or {"C"},
        )

        self.assertEqual(descriptor["genes"], {"A", "B"})
        self.assertEqual(descriptor["source_type"], "binarization-columns")
        self.assertEqual(h5ad_reads, [])

    def test_input_unions_multiple_late_h5ads(self) -> None:
        first = touch(self.directory / "first.h5ad")
        second = touch(self.directory / "second.h5ad")
        values = {first: {"A", "B"}, second: {"B", "C"}}

        descriptor = self._resolve(
            "input",
            h5ad_files=[first, second],
            input_gene_reader=values.__getitem__,
        )

        self.assertEqual(descriptor["mode"], "include")
        self.assertEqual(descriptor["genes"], {"A", "B", "C"})

    def test_detected_excludes_genes_undetected_in_every_condition(self) -> None:
        control = write_genes(self.directory / "control.txt", "A", "B")
        treated = write_genes(self.directory / "treated.txt", "B", "C")

        descriptor = self._resolve(
            "detected",
            undetected_files=[control, treated],
        )

        self.assertEqual(descriptor["mode"], "exclude")
        self.assertEqual(descriptor["genes"], {"B"})

    def test_filtered_excludes_genes_filtered_from_every_condition(self) -> None:
        control = write_genes(self.directory / "control.txt", "A", "B")
        treated = write_genes(self.directory / "treated.txt", "B", "C")

        descriptor = self._resolve(
            "filtered",
            filtered_out_files=[control, treated],
        )

        self.assertEqual(descriptor["mode"], "exclude")
        self.assertEqual(descriptor["genes"], {"B"})

    def test_detected_unions_positive_h5ad_fallbacks(self) -> None:
        first = touch(self.directory / "first.h5ad")
        second = touch(self.directory / "second.h5ad")
        values = {first: {"A", "B"}, second: {"B", "C"}}

        descriptor = self._resolve(
            "detected",
            h5ad_files=[first, second],
            detected_gene_reader=values.__getitem__,
        )

        self.assertEqual(descriptor["mode"], "include")
        self.assertEqual(descriptor["genes"], {"A", "B", "C"})

    def test_missing_sources_fall_back_to_all(self) -> None:
        descriptor = self._resolve("filtered")

        self.assertEqual(descriptor["effective"], "all")
        self.assertEqual(descriptor["status"], "ignored")
        self.assertIn("no filtering gene lists", descriptor["reason"])

    def test_all_needs_no_sources(self) -> None:
        descriptor = self._resolve("all")
        self.assertEqual(descriptor["effective"], "all")
        self.assertEqual(descriptor["status"], "applied")

    def test_input_never_falls_back_to_all(self) -> None:
        with self.assertRaisesRegex(PriorGeneSourceUnavailable, "refusing to use all"):
            self._resolve("input")

    def test_hvg_reuses_binarization_selection(self) -> None:
        selection = write_genes(self.directory / "hvg.txt", "A", "B")
        descriptor = self._resolve("hvg", hvg_file=selection)
        self.assertEqual(descriptor["effective"], "hvg")
        self.assertEqual(descriptor["mode"], "include")
        self.assertEqual(descriptor["genes"], {"A", "B"})
        self.assertEqual(descriptor["source_type"], "binarization-hvg-selection")

    def test_hvg_computes_selection_when_not_cached(self) -> None:
        source = touch(self.directory / "late.h5ad")
        reads = []
        descriptor = self._resolve(
            "hvg",
            hvg_file=self.directory / "missing.txt",
            hvg_source=source,
            hvg_gene_reader=lambda path: reads.append(path) or {"B"},
        )
        self.assertEqual(descriptor["genes"], {"B"})
        self.assertEqual(reads, [source])

    def test_hvg_falls_back_to_input_not_all(self) -> None:
        descriptor = self._resolve(
            "hvg",
            binarization_file=touch(self.directory / "bin.csv"),
            binarization_gene_reader=lambda _: {"A", "B"},
        )
        self.assertEqual(descriptor["requested"], "hvg")
        self.assertEqual(descriptor["effective"], "input")
        self.assertEqual(descriptor["status"], "fallback")
        self.assertEqual(descriptor["genes"], {"A", "B"})
        metadata = self.directory / "scope.json"
        write_prior_gene_scope(
            descriptor,
            metadata_file=metadata,
            genes_file=self.genes_file,
        )
        loaded, genes = load_prior_gene_set(metadata)
        self.assertEqual(loaded["status"], "fallback")
        self.assertEqual(genes, {"A", "B"})

    def test_hvg_estimation_unavailable_falls_back_to_h5ad_names(self) -> None:
        source = touch(self.directory / "late.h5ad")

        def unavailable(_):
            raise PriorGeneSourceUnavailable("no counts layer")

        descriptor = self._resolve(
            "hvg",
            h5ad_files=[source],
            hvg_source=source,
            hvg_gene_reader=unavailable,
        )
        self.assertEqual(descriptor["effective"], "input")
        self.assertEqual(descriptor["genes"], {"late"})
        self.assertEqual(descriptor["reason"], "no counts layer")

    def test_hvg_does_not_hide_configuration_errors(self) -> None:
        def invalid(_):
            raise ValueError("invalid bin-hvg-top")

        with self.assertRaisesRegex(ValueError, "invalid bin-hvg-top"):
            self._resolve(
                "hvg",
                hvg_source=touch(self.directory / "late.h5ad"),
                hvg_gene_reader=invalid,
            )

    def test_hvg_without_input_is_an_error(self) -> None:
        with self.assertRaisesRegex(
            PriorGeneSourceUnavailable, "input fallback requires"
        ):
            self._resolve("hvg")

    def test_old_input_fallback_cache_is_rejected(self) -> None:
        metadata = self.directory / "scope.json"
        descriptor = self._resolve("all")
        descriptor.update(requested="input", status="ignored")
        metadata.write_text(json.dumps(descriptor), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "rebuild spec"):
            load_prior_gene_set(metadata)

    def test_descriptor_and_gene_set_round_trip(self) -> None:
        descriptor = self._resolve(
            "input",
            binarization_file=touch(self.directory / "binarization.csv"),
            binarization_gene_reader=lambda _: {"B", "A"},
        )
        metadata = self.directory / "prior-gene-scope.json"
        write_prior_gene_scope(
            descriptor,
            metadata_file=metadata,
            genes_file=self.genes_file,
        )

        loaded, genes = load_prior_gene_set(metadata)

        self.assertEqual(loaded["effective"], "input")
        self.assertEqual(genes, {"A", "B"})
        self.assertEqual(self.genes_file.read_text(), "A\nB\n")

    def _resolve(self, scope: str, **kwargs):
        return resolve_prior_gene_scope(
            scope,
            genes_file=self.genes_file,
            binarization_gene_reader=kwargs.pop(
                "binarization_gene_reader", lambda _: {"bin"}
            ),
            input_gene_reader=kwargs.pop("input_gene_reader", lambda path: {path.stem}),
            detected_gene_reader=kwargs.pop(
                "detected_gene_reader", lambda path: {path.stem}
            ),
            **kwargs,
        )


if __name__ == "__main__":
    unittest.main()
