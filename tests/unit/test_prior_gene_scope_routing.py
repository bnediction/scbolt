"""Make routing tests for prior gene scopes."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MAKEFILE = REPO / "Makefile"
PARAMS = REPO / "tests" / "fixtures" / "params.mk"

SCOPE_QUERY = """\
.PHONY: __test-prior-gene-scope
__test-prior-gene-scope:
\t@printf '%s\\t%s\\n' \\
\t\t'requested' '$(PRIOR_GENE_SCOPE)' \\
\t\t'valid' '$(if $(filter $(PRIOR_GENE_SCOPE),$(prior_gene_scopes)),true,false)' \\
\t\t'effective' '$(prior_gene_scope_effective)' \\
\t\t'status' '$(prior_gene_scope_status)' \\
\t\t'reason' '$(prior_gene_scope_reason)'
"""


def run_make(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["make", "-s", "-f", str(MAKEFILE), f"PARAMS={PARAMS}", *arguments],
        cwd=REPO,
        check=False,
        capture_output=True,
        text=True,
    )


def scope_route(scope: str, *, direct_binarization: bool = False) -> dict[str, str]:
    arguments = [f"PRIOR_GENE_SCOPE={scope}"]
    if direct_binarization:
        arguments.extend(
            [
                "SRA_CTRL=",
                "SRA_TREATED=",
                "PROJECT_DIR=/missing-scbolt-project",
                "BINARIZATION_FILE=/tmp/scbolt-mstates.csv",
            ]
        )
    result = run_make(*arguments, f"--eval={SCOPE_QUERY}", "__test-prior-gene-scope")
    assert result.returncode == 0, result.stderr
    return dict(line.split("\t", 1) for line in result.stdout.splitlines())


for scope in ("all", "input", "detected", "filtered", "hvg"):
    resolved = scope_route(scope)
    assert resolved["requested"] == scope
    assert resolved["valid"] == "true"
    assert resolved["effective"] == scope
    assert resolved["status"] == "applied"

input_scope = scope_route("input", direct_binarization=True)
assert input_scope["effective"] == "input"
assert input_scope["status"] == "applied"

hvg_scope = scope_route("hvg", direct_binarization=True)
assert hvg_scope["effective"] == "input"
assert hvg_scope["status"] == "fallback"

missing_input = run_make(
    "SRA_CTRL=",
    "SRA_TREATED=",
    "PROJECT_DIR=/missing-scbolt-project",
    "PRIOR_GENE_SCOPE=input",
    f"--eval={SCOPE_QUERY}",
    "__test-prior-gene-scope",
)
assert missing_input.returncode == 0, missing_input.stderr
assert "effective\tinput" in missing_input.stdout
assert "status\tunavailable" in missing_input.stdout

for scope in ("detected", "filtered"):
    resolved = scope_route(scope, direct_binarization=True)
    assert resolved["effective"] == "all"
    assert resolved["status"] == "ignored"

dry_run = run_make(
    "--always-make",
    "--dry-run",
    "LOGGING=false",
    "__max-nodes-soft",
)
assert dry_run.returncode == 0, dry_run.stderr
assert "scripts/infer/prior_scope.py" in dry_run.stdout
assert "--scope input" in dry_run.stdout
assert "--binarization-file" in dry_run.stdout
assert dry_run.stdout.count("--prior-gene-scope-file") == 2
assert 'mstates_bin.csv"' in dry_run.stdout

hvg_dry_run = run_make(
    "--always-make",
    "--dry-run",
    "LOGGING=false",
    "PRIOR_GENE_SCOPE=hvg",
    "BIN_HVG_METHOD=loess",
    "BIN_HVG_TOP=321",
    "BIN_INCLUDE_NODES=A B",
    "__max-nodes-soft",
)
assert hvg_dry_run.returncode == 0, hvg_dry_run.stderr
assert "--hvg-method loess" in hvg_dry_run.stdout
assert "--hvg-top 321" in hvg_dry_run.stdout
assert '--include-feature "A" --include-feature "B"' in hvg_dry_run.stdout
assert "--hvg-h5ad-file" in hvg_dry_run.stdout
assert "--batch condition" in hvg_dry_run.stdout
assert "'BIN_HVG_TOP=321'" in hvg_dry_run.stdout

binary_hvg = run_make(
    "--always-make",
    "--dry-run",
    "LOGGING=false",
    "PRIOR_GENE_SCOPE=hvg",
    "SRA_CTRL=",
    "SRA_TREATED=",
    "PROJECT_DIR=/missing-scbolt-project",
    f"BINARIZATION_FILE={PARAMS}",
    "__spec",
)
assert binary_hvg.returncode == 0, binary_hvg.stderr
assert "scripts/infer/prior_scope.py" in binary_hvg.stdout
assert "scripts/prep/hvg.py" not in binary_hvg.stdout
assert "scripts/omics/" not in binary_hvg.stdout
assert "--hvg-h5ad-file" not in binary_hvg.stdout
assert binary_hvg.stdout.count('"RULE" "spec"') == 1
assert (
    binary_hvg.stdout.index('"RULE" "spec"')
    < binary_hvg.stdout.index("scripts/infer/prior_scope.py")
    < binary_hvg.stdout.index("scripts/infer/spec.py")
)
assert "reference: prior-gene-scope" not in binary_hvg.stdout

with tempfile.TemporaryDirectory(prefix="scbolt-spec-logging-") as temporary:
    project = Path(temporary)
    spec_directory = project / "infer/spec"
    spec_directory.mkdir(parents=True)
    for filename in ("prior-gene-scope.json", "prior-genes.txt"):
        (spec_directory / filename).touch()
    arguments = (
        "--dry-run",
        "LOGGING=false",
        "PRIOR_GENE_SCOPE=input",
        "SRA_CTRL=",
        "SRA_TREATED=",
        f"PROJECT_DIR={project}",
        f"BINARIZATION_FILE={PARAMS}",
        "__spec",
    )
    cached_scope = run_make(*arguments)
    assert cached_scope.returncode == 0, cached_scope.stderr
    assert "scripts/infer/prior_scope.py" not in cached_scope.stdout
    assert cached_scope.stdout.count('"RULE" "spec"') == 1
    assert cached_scope.stdout.index('"RULE" "spec"') < cached_scope.stdout.index(
        "scripts/infer/spec.py"
    )

    for filename in (
        "model.bo",
        "mstates.csv",
        "important.txt",
        "mandatory.txt",
        "forbidden.txt",
    ):
        (spec_directory / filename).touch()
    cached_spec = run_make(*arguments)
    assert cached_spec.returncode == 0, cached_spec.stderr
    assert '"RULE" "spec"' not in cached_spec.stdout

unrestricted = run_make(
    "--always-make",
    "--dry-run",
    "LOGGING=false",
    "PRIOR_GENE_SCOPE=all",
    "SRA_CTRL=",
    "SRA_TREATED=",
    f"BINARIZATION_FILE={PARAMS}",
    "__spec",
)
assert unrestricted.returncode == 0, unrestricted.stderr
assert "scripts/infer/prior_scope.py" not in unrestricted.stdout
assert unrestricted.stdout.count('"RULE" "spec"') == 1

invalid = scope_route("expressed")
assert invalid["valid"] == "false"
