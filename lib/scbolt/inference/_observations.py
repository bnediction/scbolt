"""Normalize observation gene names without losing Boolean constraints."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

import pandas as pd


class ConflictingObservationsError(ValueError):
    """Several names for a gene carry contradictory known observations."""

    def __init__(
        self,
        conflicts: dict[str, pd.DataFrame],
        *,
        standardized: bool = True,
    ) -> None:
        super().__init__(
            "conflicting observations after gene-name normalization"
            if standardized
            else "conflicting observations for duplicate gene names"
        )
        self.conflicts = conflicts


def read_observation_table(path: str | Path, *, sep: str = ",") -> pd.DataFrame:
    """Read binary observations without silently suffixing duplicate headers."""

    names = pd.read_csv(
        path, sep=sep, header=None, nrows=1, dtype=str, keep_default_na=False
    ).iloc[0, 1:]
    observations = pd.read_csv(path, index_col=0, sep=sep)
    observations.columns = names.tolist()
    return observations


def normalize_observation_genes(
    observations: pd.DataFrame,
    identifiers: Callable[..., pd.DataFrame] | None,
) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """Merge compatible aliases and reject all conflicting binary values."""

    normalized = (
        identifiers(observations, axis="columns", input_type="auto")
        if identifiers is not None
        else observations.copy()
    )
    duplicated = normalized.columns.duplicated(keep=False)
    if not duplicated.any():
        return normalized, {}

    merged = normalized.loc[:, ~normalized.columns.duplicated()].copy()
    conflicts = {}
    collisions = {}
    for gene in normalized.columns[duplicated].unique():
        positions = normalized.columns.get_indexer_for([gene])
        values = normalized.iloc[:, positions]
        values = values.where(values.isin([0, 1]))
        values.columns = observations.columns[positions]
        contradictory = values.eq(0).any(axis=1) & values.eq(1).any(axis=1)
        if contradictory.any():
            conflicts[gene] = values.loc[contradictory]
            continue

        retained = values.iloc[:, 0]
        for position in range(1, values.shape[1]):
            retained = retained.where(retained.notna(), values.iloc[:, position])
        merged[gene] = retained
        collisions[gene] = values

    if conflicts:
        raise ConflictingObservationsError(
            conflicts, standardized=identifiers is not None
        )

    return merged, collisions


def format_observation_gene_collisions(
    collisions: Mapping[str, pd.DataFrame],
    *,
    merged: pd.DataFrame | None = None,
) -> str:
    """Describe source values, and retained values for compatible aliases."""

    symbol = "\u2717" if merged is None else "\u26a0"
    groups = []
    for gene, values in collisions.items():
        sources = ", ".join(map(str, values.columns))
        lines = [f"  {symbol} {gene} ({sources})"]
        for position, (observation, row) in enumerate(values.iterrows()):
            assignments = ", ".join(
                f"{source}={int(value) if pd.notna(value) else 'NaN'}"
                for source, value in row.items()
            )
            if merged is not None:
                value = merged[gene].iloc[position]
                retained = str(int(value)) if pd.notna(value) else "NaN"
                assignments += f"; retained={retained}"
            lines.append(f"    {observation}: {assignments}")
        groups.append("\n".join(lines))
    return "\n\n".join(groups)
