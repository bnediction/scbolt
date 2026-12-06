import argparse
from pathlib import Path

import bonesis
import pandas as pd
import yaml
from scbolt import cli, console
from scbolt.genes import get_gene_identifiers
from scbolt.inference import normalize_model_specification
from scbolt.inference._observations import (
    ConflictingObservationsError,
    format_observation_gene_collisions,
    normalize_observation_genes,
    read_observation_table,
)
from utils import (
    get_cfg,
    load_bonesis_code,
    load_prior_network,
    remove_forbidden_nodes,
    restrict_prior_network,
)

bonesis.settings["quiet"] = True
script_name = Path(__file__).name


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="spec",
        description="""Check whether BoNesis properties are well defined and
convert model specifications (format: yml) and binarized macrostates
(format: csv) into five files:
    - model (txt): dynamical Boolean properties
    - metastates (csv): partially binarized metastates
    - important-nodes (txt): nodes prioritized to appear in Boolean network solutions
    - mandatory-nodes (txt): nodes forced to appear in Boolean network solutions
    - forbidden-nodes (txt): nodes excluded from Boolean network solutions

The model specification file (format: yml) recognizes four sections:
    - constraints (required list of dynamical Boolean properties in BoNesis
      syntax)
    - important-nodes (list of nodes prioritized to appear in Boolean network solutions)
    - mandatory-nodes (list of nodes forced to appear in Boolean network solutions)
    - forbidden-nodes (list of nodes excluded from Boolean network solutions)
""",
        usage=(
            f"python {script_name} <FILE> <FILE> --model <FILE> --metastates <FILE> "
            "--mandatory-nodes <FILE> --important-nodes <FILE> "
            "--forbidden-nodes <FILE> [<args>]"
        ),
        formatter_class=cli.HelpFormatter,
    )

    parser.add_argument(
        dest="model_specification",
        type=lambda x: Path(x).resolve(),
        metavar="FILE",
        help="input file storing model specifications for BoNesis (format: yml)",
    )

    parser.add_argument(
        "macrostates",
        type=lambda x: Path(x).resolve(),
        metavar="FILE",
        help="input file storing partially binarized macrostates (format: csv)",
    )

    parser.add_argument(
        "--model",
        type=lambda x: Path(x).resolve(),
        metavar="FILE",
        required=True,
        help="output file storing dynamical Boolean properties (format: txt)",
    )

    parser.add_argument(
        "--metastates",
        dest="metastates",
        type=lambda x: Path(x).resolve(),
        required=True,
        metavar="FILE",
        help="output file storing partially binarized metastates (format: csv)",
    )

    parser.add_argument(
        "--important-nodes",
        dest="important_nodes",
        type=lambda x: Path(x).resolve(),
        required=False,
        metavar="FILE",
        help=(
            "output file storing important nodes prioritized to appear (format: json or "
            "txt)"
        ),
    )

    parser.add_argument(
        "--mandatory-nodes",
        dest="mandatory_nodes",
        type=lambda x: Path(x).resolve(),
        required=False,
        metavar="FILE",
        help="output file storing mandatory nodes forced to appear (format: json or txt)",
    )

    parser.add_argument(
        "--forbidden-nodes",
        dest="forbidden_nodes",
        type=lambda x: Path(x).resolve(),
        required=True,
        metavar="FILE",
        help="output file storing nodes excluded from the inferred networks (format: txt)",
    )

    parser.add_argument(
        "--prior-gene-scope-file",
        dest="prior_gene_scope_file",
        type=lambda x: Path(x).resolve(),
        required=False,
        default=None,
        metavar="FILE",
        help="resolved transcriptomic restriction for the prior network",
    )

    parser.add_argument(
        "--domain",
        dest="domain",
        action=cli.Bonesis_domain,
        required=False,
        default="collectri",
    )

    parser.add_argument(
        "--sep",
        dest="sep",
        type=str,
        required=False,
        default=",",
        metavar="CHAR",
        help="field delimiter for csv format (default: ',')",
    )

    parser.add_argument(
        "--organism",
        dest="organism",
        action=cli.Store_organism,
        default="mouse",
        required=False,
    )

    parser.add_argument(
        "--dorothea-levels",
        dest="dorothea_levels",
        nargs="+",
        choices=["A", "B", "C", "D"],
        default=None,
        metavar="[A | B | C | D]",
        help=(
            "DoRothEA confidence levels used when --domain dorothea "
            "(default: A B C for modern API; A B C D for legacy API)"
        ),
    )

    parser.add_argument(
        "--geneinfo-version",
        dest="geneinfo_version",
        action=cli.Store_version,
        allow_current=False,
        allow_bundled=True,
        allow_date=False,
        allow_path=True,
        required=False,
        default="bundled",
        help="NCBI gene_info source used for gene name standardization (default: bundled)",
    )

    parser.add_argument(
        "--omnipath-version",
        dest="omnipath_version",
        action=cli.Store_version,
        allow_current=False,
        required=False,
        default="latest",
        help=(
            "OmniPath resource version used when --domain is collectri or dorothea "
            "(default: latest)"
        ),
    )

    parser.add_argument(
        "--hcop-version",
        dest="hcop_version",
        type=str,
        required=False,
        default="bundled",
        help=(
            "HCOP orthology version used when --domain is collectri or dorothea (default: "
            "bundled)"
        ),
    )

    parser.add_argument(
        "--dorothea-api",
        dest="dorothea_api",
        choices=["modern", "legacy"],
        required=False,
        default="modern",
        help="DoRothEA API flavor used when --domain dorothea (default: modern)",
    )

    parser.add_argument(
        "--dorothea-compatibility",
        dest="dorothea_compatibility",
        action=cli.Store_boolean,
        required=False,
        default=True,
        help="reproduce decoupler DoRothEA duplicated-pair handling (default: true)",
    )

    cli.add_gene_name_standardization_argument(parser)
    args = parser.parse_args()

    identifiers = get_gene_identifiers(
        args.organism,
        args.geneinfo_version,
        standardize=args.standardize_gene_names,
    )

    model_specification_path = console.format_path(args.model_specification)
    console.print_task(f"loading model specification (file={model_specification_path})")

    with open(args.model_specification) as file:
        raw_specification = yaml.safe_load(file) or {}

    try:
        specification = normalize_model_specification(raw_specification)
    except ValueError as error:
        parser.error(str(error))

    dynamical_constraints = specification["constraints"]
    important_nodes = set(specification["important-nodes"])
    mandatory_nodes = set(specification["mandatory-nodes"])
    forbidden_nodes = set(specification["forbidden-nodes"])

    console.print_task(f"loading CSV table (file={console.format_path(args.macrostates)})")

    try:
        macrostates_df, collisions = normalize_observation_genes(
            read_observation_table(args.macrostates, sep=args.sep),
            identifiers,
        )
    except ConflictingObservationsError as error:
        details = format_observation_gene_collisions(error.conflicts)
        message = str(error)
        advice = "Resolve the conflicting gene names or observation values."
        if args.standardize_gene_names:
            advice += (
                "\nAlternatively, set standardize-gene-names: false to preserve "
                "input identifiers throughout the pipeline."
                "\nNames then need to match exactly between observations, "
                "the prior network, and gene lists."
            )
        else:
            message += " (standardize-gene-names: false)"
            advice += (
                "\nThe duplicates are already present in the input table; "
                "no gene-name normalization was applied."
            )
        console.print_error(f"{message}\n\n{details}\n\n{advice}")
        raise SystemExit(1) from None

    if collisions:
        details = format_observation_gene_collisions(
            collisions,
            merged=macrostates_df,
        )
        console.print_warning(
            (
                "merging compatible observations after gene-name normalization"
                if args.standardize_gene_names
                else "merging compatible observations for duplicate gene names "
                "(standardize-gene-names: false)"
            )
            + f"\n\n{details}"
        )

    console.print_task("getting binarized states")

    if identifiers is not None:
        important_nodes = set(identifiers(important_nodes, input_type="auto"))
        mandatory_nodes = set(identifiers(mandatory_nodes, input_type="auto"))
        forbidden_nodes = set(identifiers(forbidden_nodes, input_type="auto"))

    for section, nodes in (
        ("important-nodes", important_nodes),
        ("mandatory-nodes", mandatory_nodes),
    ):
        conflicts = forbidden_nodes & nodes
        if conflicts:
            parser.error(
                "model specification sections 'forbidden-nodes' and "
                f"'{section}' overlap: {', '.join(sorted(conflicts))}"
            )

    forbidden_in_data = macrostates_df.columns.isin(forbidden_nodes)
    if forbidden_in_data.any():
        removed_count = int(forbidden_in_data.sum())
        total_nodes = len(forbidden_in_data)
        kept_nodes = total_nodes - removed_count
        console.print_info(
            "removing forbidden features "
            f"(kept={kept_nodes}/{total_nodes} "
            f"({100 * kept_nodes / total_nodes:.1f}%), "
            f"removed={removed_count})"
        )
        macrostates_df = macrostates_df.loc[:, ~forbidden_in_data]

    has_defined_state = macrostates_df.apply(
        lambda values: pd.to_numeric(values, errors="coerce").isin([0, 1]).any(),
        axis=0,
    )
    removed_nodes = macrostates_df.columns[~has_defined_state]
    if len(removed_nodes) > 0:
        kept_nodes = int(has_defined_state.sum())
        total_nodes = len(has_defined_state)
        console.print_info(
            "removing undefined features "
            f"(kept={kept_nodes}/{total_nodes} "
            f"({100 * kept_nodes / total_nodes:.1f}%), "
            f"removed={len(removed_nodes)})"
        )
        macrostates_df = macrostates_df.loc[:, has_defined_state]

    macrostates_cfg = get_cfg(macrostates_df, axis="index")

    console.print_info("checking Boolean properties")

    grn = load_prior_network(
        args.domain,
        args.organism,
        identifiers,
        args.dorothea_levels,
        args.omnipath_version,
        args.hcop_version,
        args.dorothea_api,
        args.dorothea_compatibility,
        geneinfo_version=args.geneinfo_version,
    )
    grn = remove_forbidden_nodes(grn, forbidden_nodes)
    if args.prior_gene_scope_file is not None:
        prior_nodes = set(grn.nodes)
        grn = restrict_prior_network(
            grn,
            args.prior_gene_scope_file,
            identifiers,
        )
        excluded_mandatory = mandatory_nodes & (prior_nodes - set(grn.nodes))
        if excluded_mandatory:
            parser.error(
                "mandatory nodes excluded by the configured prior gene scope: "
                + ", ".join(sorted(excluded_mandatory))
            )
    pkn_options = {
        "canonic": True,
        "maxclause": 8,
    }
    pkn = bonesis.domains.InfluenceGraph(grn, **pkn_options)
    bo = bonesis.BoNesis(pkn, macrostates_cfg)

    namespace = {"bo": bo}

    for constraint in dynamical_constraints:
        try:
            load_bonesis_code(
                bo,
                constraint,
                filename=str(args.model_specification),
                namespace=namespace,
            )
        except Exception as error:
            raise RuntimeError(
                f"invalid dynamical Boolean constraint: {constraint}"
            ) from error

    for outfile in [
        args.model,
        args.metastates,
        args.mandatory_nodes,
        args.important_nodes,
        args.forbidden_nodes,
    ]:
        outfile.parent.mkdir(parents=True, exist_ok=True)

    model_path = console.format_path(args.model)
    console.print_task(f"saving Boolean specification (file={model_path})")

    with open(args.model, "w") as file:
        file.writelines(f"{constraint}\n" for constraint in dynamical_constraints)

    console.print_task(f"saving CSV table (file={console.format_path(args.metastates)})")

    macrostates_df.to_csv(args.metastates, sep=",", index=True)

    important_nodes_path = console.format_path(args.important_nodes)
    console.print_task(f"saving node list (file={important_nodes_path})")

    with open(args.important_nodes, "w") as file:
        file.writelines(f"{node}\n" for node in sorted(important_nodes))

    mandatory_nodes_path = console.format_path(args.mandatory_nodes)
    console.print_task(f"saving node list (file={mandatory_nodes_path})")

    with open(args.mandatory_nodes, "w") as file:
        file.writelines(f"{node}\n" for node in sorted(mandatory_nodes))

    forbidden_nodes_path = console.format_path(args.forbidden_nodes)
    console.print_task(f"saving node list (file={forbidden_nodes_path})")

    with open(args.forbidden_nodes, "w") as file:
        file.writelines(f"{node}\n" for node in sorted(forbidden_nodes))


if __name__ == "__main__":
    main()
