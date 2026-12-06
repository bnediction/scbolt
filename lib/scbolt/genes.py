"""Shared policy for biological gene-name standardization."""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Any


def gene_name_standardization_enabled(
    standardize: bool, *, source: str = "user"
) -> bool:
    """Preserve user identifiers on request, never built-in resource names."""

    if source not in {"user", "pipeline", "builtin"}:
        raise ValueError(f"unknown gene-name input source: {source!r}")
    return standardize or source != "user"


def get_gene_identifiers(
    organism: str,
    version: str | Path = "bundled",
    *,
    standardize: bool = True,
    source: str = "user",
) -> Any | None:
    """Return the configured NCBI converter, or preserve names verbatim."""

    if not gene_name_standardization_enabled(standardize, source=source):
        return None

    import bonesistools as bt

    return bt.resources.ncbi.identifiers(organism=organism, version=version)


def standardize_anndata_genes(adata: Any, identifiers: Any) -> None:
    """Standardize mixed input identifiers without copying expression matrices."""

    import bonesistools as bt

    adata.var["symbol"] = list(adata.var_names)
    bt.omics.pp.convert_gene_identifiers(
        adata, axis="var", input_type="auto", identifiers=identifiers, copy=False
    )


def match_gene_names(genes: Any, target_names: Any, identifiers: Any) -> dict[str, str]:
    """Match internal annotations to an existing index without renaming it."""

    targets = list(dict.fromkeys(map(str, target_names)))
    sources = list(dict.fromkeys(map(str, genes)))
    exact = set(targets)
    target_ids = identifiers.convert_sequence(
        targets, input_type="auto", output_type="gene_id", keep_if_missing=False
    )
    by_id: dict[str, list[str]] = {}
    for name, gene_id in zip(targets, target_ids):
        if gene_id is not None:
            by_id.setdefault(gene_id, []).append(name)
    source_ids = identifiers.convert_sequence(
        sources, input_type="auto", output_type="gene_id", keep_if_missing=False
    )
    matches = {}
    ambiguous = {}
    for name, gene_id in zip(sources, source_ids):
        if name in exact:
            matches[name] = name
        elif gene_id in by_id:
            candidates = by_id[gene_id]
            matches[name] = candidates[0]
            if len(candidates) > 1:
                ambiguous[name] = candidates
        else:
            matches[name] = name
    if ambiguous:
        details = "; ".join(
            f"{name}: {', '.join(candidates)} (using {candidates[0]})"
            for name, candidates in ambiguous.items()
        )
        warnings.warn(
            f"multiple input names match an annotation gene; {details}",
            UserWarning,
            stacklevel=2,
        )
    return matches
