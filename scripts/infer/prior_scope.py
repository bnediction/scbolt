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
from scbolt.omics import highly_variable_features, include_available_features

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


def read_hvg_genes(
    path: Path,
    *,
    method: str,
    expression: str,
    number: int | None,
    span: float,
    bins: int,
    batch: str | None,
    include_features: list[str],
) -> set[str]:
    """Use the binarization HVGs, not a pre-existing omics HVG mask."""

    adata = ad.read_h5ad(path)
    if number is not None and number > adata.n_vars:
        raise ValueError(
            f"bin-hvg-top={number} exceeds the number of input genes ({adata.n_vars})"
        )
    if not adata.n_obs or not adata.n_vars:
        raise PriorGeneSourceUnavailable("AnnData input has no cells or genes")
    if expression not in adata.layers:
        raise PriorGeneSourceUnavailable(
            f"AnnData has no {expression!r} layer for binarization HVG selection"
        )
    if batch is not None and batch not in adata.obs:
        raise PriorGeneSourceUnavailable(f"AnnData has no batch column {batch!r}")
    console.print_task(
        "estimating highly variable genes "
        f"({console.format_hvg_parameters(method=method, number=number)})"
    )
    try:
        features = highly_variable_features(
            adata,
            expression=expression,
            method=method,
            span=span,
            n_bins=bins,
            n_features=number,
            batch_key=batch,
        )
    except (ValueError, RuntimeError) as error:
        raise PriorGeneSourceUnavailable(
            f"binarization HVG estimation failed: {error}"
        ) from error
    if not features:
        raise PriorGeneSourceUnavailable("binarization HVG selection retained no genes")
    features, _, _ = include_available_features(
        features, include_features, adata.var_names
    )
    return set(map(str, features))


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
    parser.add_argument("--hvg-file", type=Path, default=None, metavar="FILE")
    parser.add_argument("--hvg-h5ad-file", type=Path, default=None, metavar="FILE")
    parser.add_argument("--hvg-method", choices=("loess", "binning"), default="binning")
    parser.add_argument("--hvg-expression", default=None)
    parser.add_argument("--hvg-top", type=int, action=cli.Range, min=1, default=None)
    parser.add_argument(
        "--hvg-span", type=float, action=cli.Range, min=0, max=1, default=0.3
    )
    parser.add_argument("--hvg-bins", type=int, action=cli.Range, min=1, default=20)
    parser.add_argument("--batch", default=None)
    parser.add_argument("--include-feature", action="append", default=[])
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
    if args.scope == "hvg" and not 0 < args.hvg_span <= 1:
        parser.error("--hvg-span must be greater than 0 and at most 1")

    expression = args.hvg_expression or (
        "counts" if args.hvg_method == "loess" else "log-norm"
    )
    try:
        descriptor = resolve_prior_gene_scope(
            args.scope,
            genes_file=args.genes,
            binarization_file=args.binarization_file,
            undetected_files=args.undetected_file,
            filtered_out_files=args.filtered_out_file,
            h5ad_files=args.h5ad_file,
            hvg_file=args.hvg_file,
            hvg_source=args.hvg_h5ad_file,
            hvg_gene_reader=lambda path: read_hvg_genes(
                path,
                method=args.hvg_method,
                expression=expression,
                number=args.hvg_top,
                span=args.hvg_span,
                bins=args.hvg_bins,
                batch=args.batch,
                include_features=args.include_feature,
            ),
            binarization_gene_reader=read_binarization_genes,
            input_gene_reader=read_input_genes,
            detected_gene_reader=read_detected_genes,
        )
    except (PriorGeneSourceUnavailable, ValueError) as error:
        console.print_error(str(error))
        raise SystemExit(1) from error
    if args.scope == "hvg":
        descriptor["hvg_parameters"] = {
            "method": args.hvg_method,
            "expression": expression,
            "top": args.hvg_top,
            "span": args.hvg_span,
            "bins": args.hvg_bins,
            "batch": args.batch,
            "include_nodes": args.include_feature,
        }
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
    elif descriptor["status"] == "fallback":
        console.print_warning(
            "prior-gene-scope=hvg unavailable: "
            f"{descriptor['reason']}. Using prior-gene-scope=input."
        )
    if descriptor["effective"] != "all":
        console.print_info(
            "prior gene scope resolved "
            f"(scope={descriptor['effective']}, mode={descriptor['mode']}, "
            f"genes={descriptor['gene_count']})"
        )


if __name__ == "__main__":
    main()
