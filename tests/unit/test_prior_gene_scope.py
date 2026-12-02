"""Unit tests for transcriptomic restriction of prior networks."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "lib"))

from scbolt.inference._prior import (  # noqa: E402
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
            input_gene_reader=kwargs.pop(
                "input_gene_reader", lambda path: {path.stem}
            ),
            detected_gene_reader=kwargs.pop(
                "detected_gene_reader", lambda path: {path.stem}
            ),
            **kwargs,
        )


if __name__ == "__main__":
    unittest.main()
