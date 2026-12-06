"""Regression tests for aliases in partially binarized observations."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pandas as pd
from pandas.testing import assert_frame_equal

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "lib"))

from scbolt.inference._observations import (  # noqa: E402
    ConflictingObservationsError,
    format_observation_gene_collisions,
    normalize_observation_genes,
    read_observation_table,
)

ALIASES = {
    "C15": "Plac8",
    "PLAC8": "Plac8",
    "Cbf1": "Rbpj",
    "Nuc-1": "Ppard",
}


def identifiers(values, *, axis="columns", input_type="auto"):
    if isinstance(values, pd.DataFrame):
        return values.rename(columns=ALIASES)
    return [ALIASES.get(value, value) for value in values]


class ObservationGeneNameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary_directory.name)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_unique_genes_are_only_renamed(self) -> None:
        observations = pd.DataFrame(
            {"C15": [0, 1], "A": [1, 0]},
            index=pd.Index(["HSC", "MPP3"], name="state"),
        )
        original = observations.copy(deep=True)

        merged, collisions = normalize_observation_genes(observations, identifiers)

        assert_frame_equal(merged, observations.rename(columns=ALIASES))
        assert_frame_equal(observations, original)
        self.assertEqual(collisions, {})

    def test_disabled_standardization_preserves_distinct_alias_names(self) -> None:
        observations = pd.DataFrame({"C15": [1], "Plac8": [0], "PLAC8": [1]})

        merged, collisions = normalize_observation_genes(observations, None)

        assert_frame_equal(merged, observations)
        self.assertEqual(collisions, {})

    def test_duplicate_csv_headers_are_validated_without_standardization(self):
        path = self.directory / "duplicates.csv"
        path.write_text("state,Plac8,Plac8\nHSC,0,1\n", encoding="utf-8")

        observations = read_observation_table(path)

        self.assertEqual(list(observations), ["Plac8", "Plac8"])
        with self.assertRaises(ConflictingObservationsError) as caught:
            normalize_observation_genes(observations, None)
        self.assertEqual(
            str(caught.exception), "conflicting observations for duplicate gene names"
        )

    def test_compatible_duplicate_csv_headers_are_merged(self) -> None:
        path = self.directory / "duplicates.csv"
        path.write_text("state,Plac8,Plac8\nHSC,,0\n", encoding="utf-8")

        merged, collisions = normalize_observation_genes(
            read_observation_table(path), None
        )

        self.assertEqual(list(merged), ["Plac8"])
        self.assertEqual(merged.loc["HSC", "Plac8"], 0)
        self.assertEqual(list(collisions), ["Plac8"])

    def test_three_aliases_merge_all_known_values_and_preserve_missing_values(self):
        observations = pd.DataFrame(
            {
                "A": [1, 0, 1, 0],
                "C15": [0, None, None, None],
                "Plac8": [0, 1, None, None],
                "PLAC8": [None, 1, 0, None],
                "B": [0, 1, 0, 1],
            },
            index=["HSC", "MPP3", "MPP4", "unknown"],
        )
        original = observations.copy(deep=True)

        merged, collisions = normalize_observation_genes(observations, identifiers)

        expected = observations[["A", "B"]].copy()
        expected.insert(1, "Plac8", [0.0, 1.0, 0.0, float("nan")])
        assert_frame_equal(merged, expected)
        assert_frame_equal(observations, original)
        self.assertEqual(list(collisions), ["Plac8"])
        self.assertEqual(list(collisions["Plac8"]), ["C15", "Plac8", "PLAC8"])
        report = format_observation_gene_collisions(collisions, merged=merged)
        self.assertIn("\u26a0 Plac8 (C15, Plac8, PLAC8)", report)
        self.assertIn("HSC: C15=0, Plac8=0, PLAC8=NaN; retained=0", report)
        self.assertIn("MPP3: C15=NaN, Plac8=1, PLAC8=1; retained=1", report)
        self.assertIn("MPP4: C15=NaN, Plac8=NaN, PLAC8=0; retained=0", report)
        self.assertIn("unknown: C15=NaN, Plac8=NaN, PLAC8=NaN; retained=NaN", report)

        path = self.directory / "mstates.csv"
        merged.to_csv(path)
        reloaded = pd.read_csv(path, index_col=0)
        assert_frame_equal(reloaded, expected)
        self.assertTrue(reloaded.columns.is_unique)
        self.assertNotIn("Plac8.1", reloaded)

    def test_identical_and_nullable_values_merge_without_voting(self) -> None:
        observations = pd.DataFrame(
            {"C15": [0, 1, pd.NA], "Plac8": [0, pd.NA, pd.NA]},
            dtype="Int8",
        )

        merged, collisions = normalize_observation_genes(observations, identifiers)

        expected = pd.DataFrame({"Plac8": [0, 1, pd.NA]}, dtype="Int8")
        assert_frame_equal(merged, expected)
        self.assertEqual(list(collisions), ["Plac8"])

    def test_all_conflicting_genes_and_observations_are_reported(self) -> None:
        observations = pd.DataFrame(
            {
                "C15": [1, 0, 0],
                "Plac8": [0, 1, 0],
                "Cbf1": [None, 1, 0],
                "Rbpj": [0, 0, 0],
            },
            index=["HSC", "MPP3", "MPP4"],
        )
        original = observations.copy(deep=True)

        with self.assertRaises(ConflictingObservationsError) as caught:
            normalize_observation_genes(observations, identifiers)

        self.assertEqual(list(caught.exception.conflicts), ["Plac8", "Rbpj"])
        report = format_observation_gene_collisions(caught.exception.conflicts)
        self.assertIn("\u2717 Plac8 (C15, Plac8)", report)
        self.assertIn("HSC: C15=1, Plac8=0", report)
        self.assertIn("MPP3: C15=0, Plac8=1", report)
        self.assertIn("\u2717 Rbpj (Cbf1, Rbpj)", report)
        self.assertIn("MPP3: Cbf1=1, Rbpj=0", report)
        self.assertNotIn("MPP4:", report)
        assert_frame_equal(observations, original)

    def test_three_aliases_cannot_outvote_a_conflicting_value(self) -> None:
        observations = pd.DataFrame({"C15": [0], "Plac8": [0], "PLAC8": [1]})

        with self.assertRaises(ConflictingObservationsError) as caught:
            normalize_observation_genes(observations, identifiers)

        report = format_observation_gene_collisions(caught.exception.conflicts)
        self.assertIn("C15=0, Plac8=0, PLAC8=1", report)

    def test_first_and_last_alias_do_not_hide_a_conflict(self) -> None:
        observations = pd.DataFrame({"C15": [None], "Plac8": [0], "PLAC8": [1]})

        with self.assertRaises(ConflictingObservationsError):
            normalize_observation_genes(observations, identifiers)

    def test_all_three_alias_binary_and_missing_combinations(self) -> None:
        for values in product((0, 1, None), repeat=3):
            with self.subTest(values=values):
                observations = pd.DataFrame([values], columns=["C15", "Plac8", "PLAC8"])
                known = {value for value in values if value is not None}
                if len(known) > 1:
                    with self.assertRaises(ConflictingObservationsError):
                        normalize_observation_genes(observations, identifiers)
                    continue

                merged, _ = normalize_observation_genes(observations, identifiers)
                retained = merged["Plac8"].iloc[0]
                if known:
                    self.assertEqual(retained, next(iter(known)))
                else:
                    self.assertTrue(pd.isna(retained))

    def test_spec_rejects_conflicts_before_loading_prior_or_creating_outputs(self):
        self._assert_spec_conflicts(preserve_outputs=False)

    def test_spec_preserves_existing_outputs_when_aliases_conflict(self) -> None:
        self._assert_spec_conflicts(preserve_outputs=True)

    def test_spec_exports_compatible_merges_with_warning(self) -> None:
        observations = pd.DataFrame(
            {"C15": [None, 1], "Plac8": [0, 1], "PLAC8": [0, None]},
            index=["HSC", "MPP3"],
        )
        module, helpers, argv, outputs = self._spec(observations)
        stdout = io.StringIO()
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(stdout):
            module.main()

        self.assertIn(" - WARNING - merging compatible observations", stdout.getvalue())
        self.assertIn("\u26a0 Plac8 (C15, Plac8, PLAC8)", stdout.getvalue())
        self.assertIn("HSC: C15=NaN, Plac8=0, PLAC8=0; retained=0", stdout.getvalue())
        self.assertNotIn(" - ERROR - ", stdout.getvalue())
        self.assertTrue(all(path.is_file() for path in outputs.values()))
        reloaded = pd.read_csv(outputs["metastates"], index_col=0)
        self.assertEqual(list(reloaded), ["Plac8"])
        self.assertEqual(reloaded["Plac8"].tolist(), [0.0, 1.0])
        helpers.get_cfg.assert_called_once()
        self.assertNotIn("identifiers", helpers.get_cfg.call_args.kwargs)

    def test_spec_preserves_data_and_node_contracts_when_disabled(self) -> None:
        observations = pd.DataFrame({"C15": [1], "Plac8": [0]}, index=["HSC"])
        module, helpers, argv, outputs = self._spec(observations)
        specification = self.directory / "spec.yml"
        specification.write_text(
            "constraints: []\nimportant-nodes: [C15]\n"
            "mandatory-nodes: [Nuc-1]\nforbidden-nodes: [Cbf1]\n",
            encoding="utf-8",
        )
        stdout = io.StringIO()
        with (
            mock.patch.object(
                sys,
                "argv",
                [*argv, "--standardize-gene-names=false", "--geneinfo-version=latest"],
            ),
            contextlib.redirect_stdout(stdout),
        ):
            module.main()

        reloaded = pd.read_csv(outputs["metastates"], index_col=0)
        assert_frame_equal(reloaded, observations)
        self.assertEqual(outputs["important-nodes"].read_text(), "C15\n")
        self.assertEqual(outputs["mandatory-nodes"].read_text(), "Nuc-1\n")
        self.assertEqual(outputs["forbidden-nodes"].read_text(), "Cbf1\n")
        self.assertNotIn(" - WARNING - ", stdout.getvalue())
        self.assertEqual(
            helpers.load_prior_network.call_args.kwargs["geneinfo_version"],
            "latest",
        )

    def test_spec_duplicate_conflicts_do_not_suggest_disabling_an_inactive_policy(self):
        observations = pd.DataFrame([[0, 1]], columns=["Plac8", "Plac8"], index=["HSC"])
        module, helpers, argv, outputs = self._spec(observations)
        stdout = io.StringIO()
        with (
            mock.patch.object(sys, "argv", [*argv, "--standardize-gene-names=false"]),
            contextlib.redirect_stdout(stdout),
            self.assertRaises(SystemExit),
        ):
            module.main()

        self.assertIn(
            " - ERROR - conflicting observations for duplicate gene names "
            "(standardize-gene-names: false)",
            stdout.getvalue(),
        )
        self.assertIn("duplicates are already present in the input table", stdout.getvalue())
        self.assertIn("no gene-name normalization was applied", stdout.getvalue())
        self.assertIn("Resolve the conflicting gene names", stdout.getvalue())
        self.assertNotIn("Alternatively", stdout.getvalue())
        helpers.load_prior_network.assert_not_called()
        self.assertFalse(any(path.exists() for path in outputs.values()))

    def test_spec_compatible_duplicates_warn_when_standardization_is_disabled(self):
        observations = pd.DataFrame(
            [[0, None, 0], [None, 1, None]],
            columns=["Plac8", "Plac8", "Plac8"],
            index=["HSC", "MPP3"],
        )
        module, _, argv, outputs = self._spec(observations)
        stdout = io.StringIO()
        with (
            mock.patch.object(sys, "argv", [*argv, "--standardize-gene-names=false"]),
            contextlib.redirect_stdout(stdout),
        ):
            module.main()

        self.assertIn(
            " - WARNING - merging compatible observations for duplicate gene names "
            "(standardize-gene-names: false)",
            stdout.getvalue(),
        )
        self.assertNotIn(" - ERROR - ", stdout.getvalue())
        self.assertNotIn("after gene-name normalization", stdout.getvalue())
        reloaded = pd.read_csv(outputs["metastates"], index_col=0)
        self.assertEqual(list(reloaded), ["Plac8"])
        self.assertEqual(reloaded["Plac8"].tolist(), [0.0, 1.0])

    def _assert_spec_conflicts(self, *, preserve_outputs: bool) -> None:
        observations = pd.DataFrame(
            {"C15": [1, 0], "Plac8": [0, 1], "Cbf1": [0, 1], "Rbpj": [0, 0]},
            index=["HSC", "MPP3"],
        )
        module, helpers, argv, outputs = self._spec(observations)
        if preserve_outputs:
            for path in outputs.values():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("previous output\n", encoding="utf-8")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.object(sys, "argv", argv),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
            self.assertRaises(SystemExit) as caught,
        ):
            module.main()

        self.assertEqual(caught.exception.code, 1)
        self.assertIn(" - ERROR - conflicting observations", stdout.getvalue())
        self.assertIn("\u2717 Plac8 (C15, Plac8)", stdout.getvalue())
        self.assertIn("\u2717 Rbpj (Cbf1, Rbpj)", stdout.getvalue())
        self.assertIn("standardize-gene-names: false", stdout.getvalue())
        self.assertIn("Names then need to match exactly", stdout.getvalue())
        self.assertNotIn("Traceback", stdout.getvalue() + stderr.getvalue())
        self.assertNotIn("\033[", stdout.getvalue() + stderr.getvalue())
        helpers.load_prior_network.assert_not_called()
        helpers.get_cfg.assert_not_called()
        if preserve_outputs:
            for path in outputs.values():
                self.assertEqual(path.read_text(), "previous output\n")
        else:
            self.assertFalse((self.directory / "output").exists())

    def _spec(self, observations: pd.DataFrame):
        specification = self.directory / "spec.yml"
        specification.write_text("constraints: []\n", encoding="utf-8")
        binarization = self.directory / "bin.csv"
        observations.to_csv(binarization)
        outputs = {
            "model": self.directory / "output" / "model.bo",
            "metastates": self.directory / "output" / "matrices" / "mstates.csv",
            "mandatory-nodes": self.directory / "output" / "mandatory.txt",
            "important-nodes": self.directory / "output" / "important.txt",
            "forbidden-nodes": self.directory / "output" / "forbidden.txt",
        }
        argv = ["spec.py", str(specification), str(binarization)]
        for option, path in outputs.items():
            argv.extend([f"--{option}", str(path)])

        bonesis = SimpleNamespace(
            settings={},
            domains=SimpleNamespace(InfluenceGraph=mock.Mock()),
            BoNesis=mock.Mock(),
        )
        bonesistools = SimpleNamespace(
            resources=SimpleNamespace(
                ncbi=SimpleNamespace(identifiers=lambda **_: identifiers)
            )
        )
        helpers = SimpleNamespace(
            get_cfg=mock.Mock(side_effect=lambda frame, **_: frame.T.to_dict()),
            load_bonesis_code=mock.Mock(),
            load_prior_network=mock.Mock(),
            remove_forbidden_nodes=mock.Mock(side_effect=lambda grn, _: grn),
            restrict_prior_network=mock.Mock(),
        )
        spec = importlib.util.spec_from_file_location(
            "scbolt_test_spec", REPO / "scripts/infer/spec.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with mock.patch.dict(
            sys.modules,
            {"bonesis": bonesis, "bonesistools": bonesistools, "utils": helpers},
        ):
            spec.loader.exec_module(module)
        module.get_gene_identifiers = mock.Mock(
            side_effect=lambda *_, standardize: identifiers if standardize else None
        )
        return module, helpers, argv, outputs


if __name__ == "__main__":
    unittest.main()
