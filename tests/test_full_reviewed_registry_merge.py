"""Compare complete ordinary observations with actual native KGX output for the full-registry merge."""

import json
import tarfile
from multiprocessing.pool import ThreadPool
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from kg_microbe.merge_utils.full_source_supplement import FullSourceSupplement, selected_source_reviews
from kg_microbe.merge_utils.merge_kg import merge
from kg_microbe.merge_utils.registry_default import ARCHIVE, DefaultRegistryOverlay
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.mim_registry.overlay import read_graph
from tests.test_mim_registry_overlay import write_graph
from tests.test_reviewed_mim_source_supplement import native_row

ROOT = Path(__file__).parents[1]


def test_real_full_configuration_refuses_missing_native_selection():
    """An available generated recipe alone cannot admit an ordinary partial or a fabricated registry."""
    full = yaml.safe_load((ROOT / "merge.reviewed-registry.yaml").read_bytes())
    with pytest.raises(ValueError, match="strict native admission"):
        DefaultRegistryOverlay(full, SourceAdmission(), [], ROOT / "data/merged-reviewed-registry")
    full["merged_graph"]["source"].pop("gold")
    with pytest.raises(ValueError, match="complete generated"):
        DefaultRegistryOverlay(full, SourceAdmission(), [], ROOT / "data/merged-reviewed-registry")


@pytest.mark.parametrize("supplement", [0, 2, 4])
def test_native_full_registry_before_image_and_compressed_readback(
    tmp_path, local_source_schema, monkeypatch, supplement
):
    """Two fixture sources share one native node and carry distinguishable observations of the same endpoints."""
    monkeypatch.setenv(
        "KG_MICROBE_BIOLINK_MODEL", str(ROOT / "tests/resources/merge_offline_context/biolink-model.yaml")
    )
    first, second, registry = [tmp_path / item for item in ("first", "second", "mim_registry")]
    x = {"id": "CHEBI:100", "name": "Original ordinary", "category": "biolink:ChemicalEntity", "synonym": "original"}
    y = {"id": "mediadive.ingredient:1977", "name": "Ordinary source", "category": "biolink:NamedThing"}
    owner = dict(y, id="MIM.ingredient:0000001", name="Registered")
    providers = [y, *(dict(y, id=f"mediadive.ingredient:{i}") for i in (2024, 1315, 2364))]
    owners = [owner, *(dict(owner, id=f"MIM.ingredient:{i:07d}") for i in (2, 2290, 2870))]
    expected_claims = {p["id"]: t["id"] for p, t in zip(providers[:supplement], owners[:supplement], strict=True)}
    observation = {
        "subject": y["id"],
        "object": x["id"],
        "predicate": "skos:exactMatch",
        "relation": "skos:exactMatch",
        "primary_knowledge_source": "infores:kg-microbe",
        "knowledge_level": "knowledge_assertion",
        "agent_type": "manual_agent",
    }
    for folder, nodes, edges in (
        (first, [x, y], [dict(observation, source_record="first")]),
        (second, [dict(x, synonym="second"), *providers[1:]], [dict(observation, source_record="second")]),
        (
            registry,
            [*owners, dict(x, name="External authority", synonym="")],
            [dict(observation, subject=owner["id"])],
        ),
    ):
        write_graph(folder / "nodes.tsv", nodes, nodes=True)
        write_graph(folder / "edges.tsv", edges, nodes=False)
    sources = {
        folder.name: {
            "name": folder.name,
            "input": {"format": "tsv", "filename": [str(folder / name) for name in ("nodes.tsv", "edges.tsv")]},
        }
        for folder in (first, second, registry)
    }
    output = tmp_path / "graph"
    archive_name = FullSourceSupplement.archive_name if supplement else ARCHIVE
    config = {
        "configuration": {"output_directory": str(output)},
        "merged_graph": {
            "source": sources,
            "destination": {"target": {"format": "tsv", "filename": archive_name}},
        },
    }
    path = tmp_path / "private.yaml"
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    # Exercise the native serializations independently of the real source admission fixture above.
    kind = FullSourceSupplement if supplement else DefaultRegistryOverlay
    layer = kind.__new__(kind)
    if supplement:
        layer.reviews = {}
        layer.source_claims = tuple(
            native_row(
                "source_identity",
                {},
                subject=provider,
                predicate="skos:exactMatch",
                relation="skos:exactMatch",
                object=target,
            )
            for provider, target in expected_claims.items()
        )
    layer.directory = registry
    layer.receipt = {"full_default": {}}
    layer.generation = 0
    from kg_microbe.utils.biolink_model import prepare_kgx

    prepare_kgx()
    with patch("kgx.cli.cli_utils.Pool", ThreadPool):
        staged = layer.stage_full(path, 2)
        merge(str(staged), processes=2)
    layer.verify_loose(output)
    assert layer.receipt["full_default"]["all_nodes"] == 9
    assert layer.receipt["full_default"]["all_edges"] == 3 + supplement
    provenance = {"mim_registry": layer.receipt, "source_finalization": {"required": True, "diagnostic_opt_out": False}}
    (output / "manifest.json").write_text(json.dumps({"provenance": provenance}))
    with tarfile.open(output / (archive_name + ".tar.gz"), "w:gz") as archive:
        for name in ("manifest.json", archive_name + "_nodes.tsv", archive_name + "_edges.tsv"):
            archive.add(output / name, arcname=name)
    layer.verify_archive(output)
    nodes = list(read_graph(output / (archive_name + "_nodes.tsv"), nodes=True))
    edges = list(read_graph(output / (archive_name + "_edges.tsv"), nodes=False))
    actual = {(row["subject"], row["object"]) for row in edges if row["object"].startswith("MIM.ingredient:")}
    assert actual == set(expected_claims.items())
    with pytest.raises(ValueError, match="Missing ordinary"):
        layer.verify_graph(nodes, edges[1:])
    with pytest.raises(ValueError, match="duplicated complete"):
        layer.verify_graph(nodes, [*edges, edges[0]])
    with pytest.raises(ValueError, match="Changed, added"):
        layer.verify_graph(nodes, [dict(edges[0], source_record="changed"), *edges[1:]])
    with pytest.raises(ValueError, match="reserved"):
        layer._member(dict(x, xref="MIM:0000001"), True, ordinary=True)
    assert layer._member(dict(x, xref="MIM:123456"), True, ordinary=True)


@pytest.mark.parametrize("packages", [{}, {"native-proposal": {}}, {"mediadive-1977-2024": {}, "unreviewed": {}}])
def test_unadmitted_source_scopes_do_not_gain_graph_authority(packages):
    """Only separately implemented native policies can supplement the full source graph."""
    with pytest.raises(ValueError, match="separately admitted"):
        selected_source_reviews({"profile": "kg-microbe-reviewed-source-supplements/v1", "packages": packages})
