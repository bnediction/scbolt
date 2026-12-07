import sys
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

import bonesis
import bonesistools as bt
import networkx as nx
from boolean import BooleanAlgebra
from mpbn import MPBooleanNetwork

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "lib"))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "infer"))

inference = import_module("infer")

network = MPBooleanNetwork(
    {
        "HLA-DOA": "NKX3-1",
        "NKX3-1": "HLA-DOA",
    }
)
adapted = inference.to_bonesistools_boolean_network(network)
graph = adapted.to_influence_graph()

assert adapted.components == {"HLA-DOA", "NKX3-1"}
assert set(graph.edges(data="sign")) == {
    ("HLA-DOA", "NKX3-1", 1),
    ("NKX3-1", "HLA-DOA", 1),
}

native = bt.logic.bn.BooleanNetwork(network.copy())
assert adapted.rules == native.rules

shared_algebra = BooleanAlgebra(allowed_in_token=(".", ":", "_", "-"))
for _ in range(2):
    shared = inference.to_bonesistools_boolean_network(
        network, boolean_algebra=shared_algebra
    )
    assert shared.ba is shared_algebra
    assert shared.rules == native.rules

for view_type in (bonesis.InfluenceGraphView, bonesis.DiverseBooleanNetworksView):
    prior = nx.DiGraph()
    prior.add_edge("HLA-DOA", "NKX3-1", sign=1)
    prior.add_edge("NKX3-1", "HLA-DOA", sign=1)
    prior.add_node("keep_under_score")
    bo = bonesis.BoNesis(
        bonesis.domains.InfluenceGraph(prior, maxclause=1),
        {"terminal": {"HLA-DOA": 0, "NKX3-1": 0, "keep_under_score": 0}},
    )
    bo.fixed(~bo.obs("terminal"))
    bo.custom('clause("HLA-DOA",1,"NKX3-1",1). clause("NKX3-1",1,"HLA-DOA",1).')
    extra = (
        ("boolean-network", "configurations")
        if view_type is bonesis.InfluenceGraphView
        else ("configurations",)
    )
    view = view_type(bo, mode="ignore", extra=extra, limit=1, progress=False)
    with TemporaryDirectory(prefix="scbolt-hyphen-export-") as temporary:
        networks = inference.run_bn_view(
            view,
            temporary,
            config_formats=("csv", "cfg", "json"),
            graph_formats=("dot",),
            normalized_to_original_gene_names={
                "HLA_DOA": "HLA-DOA",
                "NKX3_1": "NKX3-1",
            },
        )
        assert len(networks) == 1
        assert set(networks[0]) == {"HLA-DOA", "NKX3-1", "keep_under_score"}
        output = Path(temporary) / "1"
        assert set((output / "model.bnet").read_text().splitlines()) == {
            "HLA-DOA, NKX3-1",
            "NKX3-1, HLA-DOA",
            "keep_under_score, 0",
        }
        for filename in (
            "model.bnet",
            "configs.csv",
            "configs.cfg",
            "configs.json",
            "ig.dot",
        ):
            content = (output / filename).read_text()
            assert "HLA-DOA" in content and "NKX3-1" in content, filename
            assert "HLA_DOA" not in content and "NKX3_1" not in content, filename
            assert "keep_under_score" in content, filename

print("hyphenated Boolean network export tests passed")
