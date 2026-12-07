"""Shared HVG estimation for binarization and prior-domain restriction."""

from __future__ import annotations

from typing import Any


def highly_variable_features(
    adata: Any,
    *,
    expression: str,
    method: str,
    span: float,
    n_bins: int,
    n_features: int | None,
    batch_key: str | None,
) -> list[str]:
    """Estimate HVGs with the binarization selection settings."""
    import bonesistools as bt

    if n_features is not None and n_features > adata.n_vars:
        raise ValueError(
            f"invalid value for parameter 'hvg': number of hvg ({n_features}) "
            f"is greater than number of genes in adata ({adata.n_vars})"
        )
    for column in (
        "highly_variable",
        "highly_variable_rank",
        "means",
        "variances",
        "variances_norm",
    ):
        if column in adata.var:
            del adata.var[column]
    bt.omics.pp.hvg(
        adata,
        expression=expression,
        method=method,
        span=span,
        n_bins=n_bins,
        n_features=n_features,
        batch_key=batch_key,
        batch_selection="rank",
    )
    return list(adata.var_names[adata.var.highly_variable])
