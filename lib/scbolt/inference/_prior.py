"""Transcriptomic restrictions for prior regulatory domains."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

PRIOR_GENE_SCOPES = ("all", "input", "detected", "filtered", "hvg")


class PriorGeneSourceUnavailable(RuntimeError):
    """Raised when an AnnData file cannot provide the requested gene set."""


def read_gene_list(path: str | Path) -> set[str]:
    """Read non-empty gene names from a text file."""

    with Path(path).open(encoding="utf-8") as stream:
        return {line.strip() for line in stream if line.strip()}


def _complete_sources(paths: Sequence[Path]) -> bool:
    return bool(paths) and all(path.is_file() for path in paths)


def _intersection_gene_lists(paths: Sequence[Path]) -> set[str]:
    gene_sets = [read_gene_list(path) for path in paths]
    return set.intersection(*gene_sets) if gene_sets else set()


def _union_h5ad_genes(
    paths: Sequence[Path],
    reader: Callable[[Path], set[str]],
) -> set[str]:
    genes = set()
    for path in paths:
        genes.update(reader(path))
    return genes


def _fallback_descriptor(requested: str, reason: str) -> dict[str, Any]:
    return {
        "requested": requested,
        "effective": "all",
        "status": "ignored",
        "reason": reason,
        "mode": "all",
        "genes_file": None,
        "gene_count": 0,
        "source_type": None,
        "sources": [],
    }


def resolve_prior_gene_scope(
    requested: str,
    *,
    genes_file: str | Path,
    binarization_file: str | Path | None = None,
    undetected_files: Iterable[str | Path] = (),
    filtered_out_files: Iterable[str | Path] = (),
    h5ad_files: Iterable[str | Path] = (),
    hvg_file: str | Path | None = None,
    hvg_source: str | Path | None = None,
    hvg_gene_reader: Callable[[Path], set[str]] | None = None,
    binarization_gene_reader: Callable[[Path], set[str]],
    input_gene_reader: Callable[[Path], set[str]],
    detected_gene_reader: Callable[[Path], set[str]],
) -> dict[str, Any]:
    """Resolve a requested scope into one include or exclude gene set."""

    if requested not in PRIOR_GENE_SCOPES:
        choices = ", ".join(PRIOR_GENE_SCOPES)
        raise ValueError(
            f"unsupported prior gene scope {requested!r} (supported values: {choices})"
        )

    genes_path = Path(genes_file)
    binarization_path = (
        Path(binarization_file) if binarization_file is not None else None
    )
    undetected_paths = tuple(Path(path) for path in undetected_files)
    filtered_out_paths = tuple(Path(path) for path in filtered_out_files)
    h5ad_paths = tuple(Path(path) for path in h5ad_files)
    hvg_path = Path(hvg_file) if hvg_file is not None else None
    hvg_source_path = Path(hvg_source) if hvg_source is not None else None

    if requested == "all":
        return {
            "requested": requested,
            "effective": requested,
            "status": "applied",
            "reason": None,
            "mode": "all",
            "genes_file": None,
            "gene_count": 0,
            "source_type": None,
            "sources": [],
        }

    genes: set[str]
    mode: str
    sources: Sequence[Path]
    source_type: str

    if requested == "hvg":
        reason = "no AnnData input is available for binarization HVG selection"
        try:
            if hvg_path is not None and hvg_path.is_file():
                genes = read_gene_list(hvg_path)
                sources = (hvg_path,)
            elif (
                hvg_source_path is not None
                and hvg_source_path.is_file()
                and hvg_gene_reader is not None
            ):
                genes = hvg_gene_reader(hvg_source_path)
                sources = (hvg_source_path,)
            else:
                raise PriorGeneSourceUnavailable(reason)
            if not genes:
                raise PriorGeneSourceUnavailable(
                    "binarization HVG selection retained no genes"
                )
        except PriorGeneSourceUnavailable as error:
            reason = str(error)
            try:
                descriptor = resolve_prior_gene_scope(
                    "input",
                    genes_file=genes_path,
                    binarization_file=binarization_path,
                    h5ad_files=h5ad_paths,
                    binarization_gene_reader=binarization_gene_reader,
                    input_gene_reader=input_gene_reader,
                    detected_gene_reader=detected_gene_reader,
                )
            except PriorGeneSourceUnavailable as fallback_error:
                raise PriorGeneSourceUnavailable(
                    f"prior-gene-scope=hvg unavailable ({reason}); "
                    "input fallback requires a binarization table or late AnnData input"
                ) from fallback_error
            descriptor.update(requested="hvg", status="fallback", reason=reason)
            return descriptor
        mode = "include"
        source_type = "binarization-hvg-selection"
    elif requested == "input":
        if binarization_path is not None and binarization_path.is_file():
            genes = binarization_gene_reader(binarization_path)
            mode = "include"
            sources = (binarization_path,)
            source_type = "binarization-columns"
        elif _complete_sources(h5ad_paths):
            genes = _union_h5ad_genes(h5ad_paths, input_gene_reader)
            mode = "include"
            sources = h5ad_paths
            source_type = "h5ad-var-names"
        else:
            raise PriorGeneSourceUnavailable(
                "prior-gene-scope=input requires a binarization table "
                "or late AnnData input; refusing to use all prior genes"
            )
    elif requested == "detected":
        if _complete_sources(undetected_paths):
            genes = _intersection_gene_lists(undetected_paths)
            mode = "exclude"
            sources = undetected_paths
            source_type = "undetected-gene-lists"
        elif _complete_sources(h5ad_paths):
            try:
                genes = _union_h5ad_genes(h5ad_paths, detected_gene_reader)
            except PriorGeneSourceUnavailable:
                return _fallback_descriptor(
                    requested,
                    "no filtering gene lists or count-bearing H5AD inputs are available",
                )
            mode = "include"
            sources = h5ad_paths
            source_type = "h5ad-detected-genes"
        else:
            return _fallback_descriptor(
                requested,
                "no filtering gene lists or count-bearing H5AD inputs are available",
            )
    else:
        if _complete_sources(filtered_out_paths):
            genes = _intersection_gene_lists(filtered_out_paths)
            mode = "exclude"
            sources = filtered_out_paths
            source_type = "filtered-out-gene-lists"
        elif _complete_sources(h5ad_paths):
            genes = _union_h5ad_genes(h5ad_paths, input_gene_reader)
            mode = "include"
            sources = h5ad_paths
            source_type = "h5ad-var-names"
        else:
            return _fallback_descriptor(
                requested,
                "no filtering gene lists or late H5AD inputs are available",
            )

    return {
        "requested": requested,
        "effective": requested,
        "status": "applied",
        "reason": None,
        "mode": mode,
        "genes_file": genes_path.name,
        "gene_count": len(genes),
        "source_type": source_type,
        "sources": [os.fspath(path) for path in sources],
        "genes": genes,
    }


def _atomic_write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(value)
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def write_prior_gene_scope(
    descriptor: dict[str, Any],
    *,
    metadata_file: str | Path,
    genes_file: str | Path,
) -> None:
    """Persist one resolved scope descriptor and its associated gene set."""

    persisted = dict(descriptor)
    genes = set(persisted.pop("genes", set()))
    genes_path = Path(genes_file)
    metadata_path = Path(metadata_file)
    if persisted["mode"] != "all":
        persisted["genes_file"] = os.path.relpath(
            genes_path,
            start=metadata_path.parent,
        )

    _atomic_write_text(
        genes_path,
        "".join(f"{gene}\n" for gene in sorted(genes)),
    )
    _atomic_write_text(
        metadata_path,
        json.dumps(persisted, indent=2, sort_keys=True) + "\n",
    )


def load_prior_gene_scope(path: str | Path) -> dict[str, Any]:
    """Load and minimally validate a persisted scope descriptor."""

    descriptor_path = Path(path)
    with descriptor_path.open(encoding="utf-8") as stream:
        descriptor = json.load(stream)

    required = {"requested", "effective", "status", "mode", "genes_file"}
    missing = sorted(required - set(descriptor))
    if missing:
        raise ValueError(
            "invalid prior gene scope descriptor: missing " + ", ".join(missing)
        )
    if descriptor["requested"] not in PRIOR_GENE_SCOPES:
        raise ValueError(
            "invalid prior gene scope descriptor: unsupported requested scope "
            f"{descriptor['requested']!r}"
        )
    if descriptor["effective"] not in PRIOR_GENE_SCOPES:
        raise ValueError(
            "invalid prior gene scope descriptor: unsupported effective scope "
            f"{descriptor['effective']!r}"
        )
    if descriptor["status"] not in {"applied", "ignored", "fallback"}:
        raise ValueError(
            "invalid prior gene scope descriptor: unsupported status "
            f"{descriptor['status']!r}"
        )
    if descriptor["mode"] not in {"all", "include", "exclude"}:
        raise ValueError(
            "invalid prior gene scope descriptor: unsupported mode "
            f"{descriptor['mode']!r}"
        )
    if descriptor["requested"] in {"input", "hvg"} and (
        descriptor["effective"] == "all" or descriptor["mode"] == "all"
    ):
        raise ValueError(
            "invalid prior gene scope descriptor: input and hvg cannot use "
            "the unrestricted prior; rebuild spec to refresh the cached scope"
        )
    return descriptor


def load_prior_gene_set(
    path: str | Path,
) -> tuple[dict[str, Any], set[str]]:
    """Load a scope descriptor and its include or exclude gene set."""

    descriptor_path = Path(path)
    descriptor = load_prior_gene_scope(descriptor_path)
    genes_file = descriptor["genes_file"]
    if descriptor["mode"] == "all":
        return descriptor, set()
    if not genes_file:
        raise ValueError("invalid prior gene scope descriptor: missing genes file")

    genes_path = Path(genes_file)
    if not genes_path.is_absolute():
        genes_path = descriptor_path.parent / genes_path
    if not genes_path.is_file():
        raise FileNotFoundError(f"prior gene scope list not found: {genes_path}")
    return descriptor, read_gene_list(genes_path)
