"""Built-in priors stay standardized independently of user-provided names."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "lib"))


class PriorGeneNameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.converter = mock.Mock()
        self.ncbi_identifiers = mock.Mock(return_value=self.converter)
        self.omnipath = SimpleNamespace(collectri=mock.Mock(), dorothea=mock.Mock())
        self.read_prior = mock.Mock()
        self.bonesis = SimpleNamespace(
            settings={},
            BoNesis=mock.Mock(),
            domains=SimpleNamespace(InfluenceGraph=mock.Mock()),
        )
        dependencies = mock.patch.dict(
            sys.modules,
            {
                "bonesis": self.bonesis,
                "bonesistools": SimpleNamespace(
                    resources=SimpleNamespace(
                        ncbi=SimpleNamespace(identifiers=self.ncbi_identifiers),
                        omnipath=self.omnipath,
                    ),
                    logic=SimpleNamespace(
                        io=SimpleNamespace(read_influence_graph=self.read_prior)
                    ),
                ),
            },
        )
        dependencies.start()
        self.addCleanup(dependencies.stop)
        spec = importlib.util.spec_from_file_location(
            "scbolt_test_prior_utils", REPO / "scripts/infer/utils.py"
        )
        assert spec is not None and spec.loader is not None
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_builtin_priors_get_the_configured_converter_when_user_names_are_preserved(
        self,
    ):
        geneinfo = Path("/configured/gene_info.gz")
        for domain, flavor in (
            ("collectri", "modern"),
            ("dorothea", "modern"),
            ("dorothea", "legacy"),
        ):
            with self.subTest(domain=domain, flavor=flavor):
                self.ncbi_identifiers.reset_mock()
                loader = getattr(self.omnipath, domain)
                with contextlib.redirect_stdout(io.StringIO()):
                    graph = self.module.load_prior_network(
                        domain,
                        "mouse",
                        None,
                        dorothea_api=flavor,
                        geneinfo_version=geneinfo,
                    )

                self.assertIs(graph, loader.return_value)
                self.ncbi_identifiers.assert_called_once_with(
                    organism="mouse", version=geneinfo
                )
                self.assertIs(loader.call_args.kwargs["identifiers"], self.converter)
                self.read_prior.assert_not_called()

    def test_builtin_priors_reuse_an_enabled_user_converter(self) -> None:
        for domain in ("collectri", "dorothea"):
            with self.subTest(domain=domain), contextlib.redirect_stdout(io.StringIO()):
                self.module.load_prior_network(domain, "human", self.converter)
                self.assertIs(
                    getattr(self.omnipath, domain).call_args.kwargs["identifiers"],
                    self.converter,
                )

        self.ncbi_identifiers.assert_not_called()

    def test_custom_priors_follow_the_user_converter_policy(self) -> None:
        for converter in (None, self.converter):
            with (
                self.subTest(converter=converter),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                graph = self.module.load_prior_network("prior.csv", "mouse", converter)

                self.assertIs(graph, self.read_prior.return_value)
                self.read_prior.assert_called_with(
                    file="prior.csv", identifiers=converter, input_type="auto"
                )
                self.ncbi_identifiers.assert_not_called()
                self.omnipath.collectri.assert_not_called()
                self.omnipath.dorothea.assert_not_called()

    def test_solver_keeps_observations_and_standardizes_builtin_prior(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            specification = directory / "model.bo"
            specification.write_text("", encoding="utf-8")
            observations = directory / "mstates.csv"
            pd.DataFrame({"C15": [1], "Plac8": [0]}, index=["HSC"]).to_csv(observations)
            parser = argparse.ArgumentParser()
            self.module.add_bonesis_arguments(parser)
            args = parser.parse_args(
                [
                    str(specification),
                    str(observations),
                    "--asp",
                    str(directory / "solver.sh"),
                    "--solution",
                    str(directory / "comps.txt"),
                    "--bonesis-mode",
                    "hard",
                    "--domain",
                    "dorothea",
                    "--standardize-gene-names",
                    "false",
                    "--geneinfo-version",
                    "latest",
                ]
            )
            with (
                mock.patch.object(self.module, "load_bonesis_code"),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.module.initialize_bonesis(
                    args, allow_skipping_nodes=True, default_canonical=False
                )

        self.ncbi_identifiers.assert_called_once_with(
            organism="mouse", version="latest"
        )
        self.assertIs(
            self.omnipath.dorothea.call_args.kwargs["identifiers"], self.converter
        )
        self.assertEqual(
            self.bonesis.BoNesis.call_args.args[1], {"HSC": {"C15": 1, "Plac8": 0}}
        )
        self.converter.assert_not_called()


if __name__ == "__main__":
    unittest.main()
