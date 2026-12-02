from __future__ import annotations

import argparse
from pathlib import Path

import anndata as ad
import numpy as np
import pandas as pd
from scipy import sparse
from scbolt import cli, console
from scbolt.inference._prior import (
    PRIOR_GENE_SCOPES,
    PriorGeneSourceUnavailable,
    resolve_prior_gene_scope,
    write_prior_gene_scope,
)

script_name = Path(__file__).name


def read_binarization_genes(path: Path) -> set[str]:
    """Read every feature column from a binarized macrostate table."""

    return set(map(str, pd.read_csv(path, index_col=0, nrows=0).columns))


def read_input_genes(path: Path) -> set[str]:
    """Read the feature names retained in an AnnData file."""

    adata = ad.read_h5ad(path, backed="r")
    try:
        return set(map(str, adata.var_names))
    finally:
        adata.file.close()


def _detected_from_matrix(matrix, n_obs: int, n_vars: int) -> np.ndarray:
    detected = np.zeros(n_vars, dtype=bool)
    for start in range(0, n_obs, 1024):
        block = matrix[start : start + 1024, :]
        if hasattr(block, "to_memory"):
            block = block.to_memory()
        if sparse.issparse(block):
            detected |= np.asarray(block.getnnz(axis=0)).ravel() > 0
        else:
            detected |= np.any(np.asarray(block) != 0, axis=0)
        if detected.all():
            break
    return detected


def read_detected_genes(path: Path) -> set[str]:
    """Read genes detected in at least one cell from an AnnData file."""

    adata = ad.read_h5ad(path, backed="r")
    try:
        if "n_barcodes" in adata.var:
            detected = np.asarray(adata.var["n_barcodes"] > 0)
        else:
            expression = next(
                (layer for layer in ("counts", "log-norm") if layer in adata.layers),
                None,
            )
            if expression is None:
                raise PriorGeneSourceUnavailable(
                    f"AnnData has no detection metric or expression layer: {path}"
                )
            detected = _detected_from_matrix(
                adata.layers[expression],
                adata.n_obs,
                adata.n_vars,
            )
        return set(map(str, adata.var_names[detected]))
    finally:
        adata.file.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="prior_scope",
        description="Resolve transcriptomic support for a prior regulatory domain.",
        usage=f"python {script_name} --scope <SCOPE> --metadata <FILE> --genes <FILE>",
        formatter_class=cli.HelpFormatter,
    )
    parser.add_argument("--scope", choices=PRIOR_GENE_SCOPES, required=True)
    parser.add_argument("--metadata", type=Path, required=True, metavar="FILE")
    parser.add_argument("--genes", type=Path, required=True, metavar="FILE")
    parser.add_argument("--binarization-file", type=Path, default=None, metavar="FILE")
    parser.add_argument(
        "--undetected-file",
        action="append",
        default=[],
        type=Path,
        metavar="FILE",
    )
    parser.add_argument(
        "--filtered-out-file",
        action="append",
        default=[],
        type=Path,
        metavar="FILE",
    )
    parser.add_argument(
        "--h5ad-file",
        action="append",
        default=[],
        type=Path,
        metavar="FILE",
    )
    args = parser.parse_args()

    descriptor = resolve_prior_gene_scope(
        args.scope,
        genes_file=args.genes,
        binarization_file=args.binarization_file,
        undetected_files=args.undetected_file,
        filtered_out_files=args.filtered_out_file,
        h5ad_files=args.h5ad_file,
        binarization_gene_reader=read_binarization_genes,
        input_gene_reader=read_input_genes,
        detected_gene_reader=read_detected_genes,
    )
    write_prior_gene_scope(
        descriptor,
        metadata_file=args.metadata,
        genes_file=args.genes,
    )

    if descriptor["status"] == "ignored":
        console.print_warning(
            f"prior-gene-scope={descriptor['requested']} ignored: "
            f"{descriptor['reason']}. Effective prior gene scope: all."
        )
    elif descriptor["effective"] != "all":
        console.print_info(
            "prior gene scope resolved "
            f"(scope={descriptor['effective']}, mode={descriptor['mode']}, "
            f"genes={descriptor['gene_count']})"
        )


if __name__ == "__main__":
    main()
