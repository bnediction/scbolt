"""Shared policy for biological gene-name standardization."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def get_gene_identifiers(
    organism: str,
    version: str | Path = "bundled",
    *,
    standardize: bool = True,
) -> Any | None:
    """Return the configured NCBI converter, or preserve names verbatim."""

    if not standardize:
        return None

    import bonesistools as bt

    return bt.resources.ncbi.identifiers(organism=organism, version=version)
