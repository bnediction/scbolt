"""Make routing tests for prior gene scopes."""

from __future__ import annotations

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MAKEFILE = REPO / "Makefile"
PARAMS = REPO / "tests" / "fixtures" / "params.mk"


def run_make(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["make", "-s", "-f", str(MAKEFILE), f"PARAMS={PARAMS}", *arguments],
        cwd=REPO,
        check=False,
        capture_output=True,
        text=True,
    )


def preflight(scope: str, *, direct_binarization: bool = False) -> dict[str, str]:
    arguments = [f"PRIOR_GENE_SCOPE={scope}"]
    if direct_binarization:
        arguments.extend(
            [
                "SRA_CTRL=",
                "SRA_TREATED=",
                "BINARIZATION_FILE=/tmp/scbolt-mstates.csv",
            ]
        )
    result = run_make(*arguments, "__prior-gene-scope-preflight")
    assert result.returncode == 0, result.stderr
    return dict(line.split("\t", 1) for line in result.stdout.splitlines())


for scope in ("all", "input", "detected", "filtered"):
    resolved = preflight(scope)
    assert resolved["requested"] == scope
    assert resolved["valid"] == "true"
    assert resolved["effective"] == scope
    assert resolved["status"] == "applied"

input_scope = preflight("input", direct_binarization=True)
assert input_scope["effective"] == "input"
assert input_scope["status"] == "applied"

for scope in ("detected", "filtered"):
    resolved = preflight(scope, direct_binarization=True)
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

invalid = preflight("expressed")
assert invalid["valid"] == "false"
