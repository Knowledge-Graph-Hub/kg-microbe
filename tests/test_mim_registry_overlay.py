"""The explicit paired graph preserves complete ordinary declarations and rejects other mapping epochs."""

import csv
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.mim_registry.overlay import (
    ARCHIVE,
    SUPPORTED,
    UNIFIED,
    ReviewedMediaDiveOverlay,
)
from kg_microbe.utils.graph_schema import canonical_header
from kg_microbe.utils.tsv_io import tsv_dict_writer


def write_graph(path, rows, *, nodes):
    """Write small ordinary fixtures using the production canonical literal field order."""
    path.parent.mkdir(parents=True, exist_ok=True)
    header = canonical_header({key for row in rows for key in row}, nodes)
    with path.open("w", newline="") as stream:
        writer = tsv_dict_writer(stream, header, quoting=csv.QUOTE_NONE, quotechar=None)
        writer.writeheader()
        writer.writerows(rows)


def test_mixed_graph_preserves_colliding_source_label_aliases_and_whole_observation(
    tmp_path, local_source_schema, monkeypatch
):
    """A fixture exercises both process namespace routing and actual native KGX loose/archived bytes."""
    import json
    import tarfile
    from unittest.mock import patch

    from kg_microbe.merge_utils.merge_kg import merge

    schema = Path(__file__).parent / "resources/merge_offline_context/biolink-model.yaml"
    monkeypatch.setenv("KG_MICROBE_BIOLINK_MODEL", str(schema))
    registry = tmp_path / "transformed/mim_registry"
    media = tmp_path / "transformed/mediadive"
    config = yaml.safe_load((Path(__file__).parents[1] / "config/merge.mim-registry-mediadive.yaml").read_text())
    a = {"id": "CHEBI:100", "name": "Original provider label", "category": "biolink:ChemicalEntity", "synonym": "old"}
    b = {"id": "mediadive.ingredient:5", "name": "unmapped", "category": "biolink:NamedThing"}
    c = {"id": "MIM.ingredient:0000001", "name": "Permanent", "category": "biolink:NamedThing"}
    from_mim = dict(a, name="Native external label", synonym="")
    relation = {
        "predicate": "skos:exactMatch",
        "relation": "skos:exactMatch",
        "primary_knowledge_source": "infores:source",
    }
    write_graph(registry / "nodes.tsv", [c, from_mim], nodes=True)
    write_graph(registry / "edges.tsv", [dict(relation, subject=c["id"], object=a["id"])], nodes=False)
    write_graph(media / "nodes.tsv", [a, b], nodes=True)
    write_graph(
        media / "edges.tsv", [dict(relation, subject=b["id"], object=a["id"], source_assertion_id="x:1")], nodes=False
    )
    roles = {"material_scope_supported": {"sha256": SUPPORTED}, "material_scope_unified": {"sha256": UNIFIED}}
    source = {"producer_code": {"directory": "/fixture/mediadive"}, "members": {}, "consumed_inputs": roles}
    (media / "source_finalization.json").write_text(json.dumps(source))
    (media / "source_fingerprint.json").write_text("{}")
    files = [directory / name for directory in (registry, media) for name in ("nodes.tsv", "edges.tsv")]
    build = SimpleNamespace(
        inputs={"registry_release/ingredient_mappings.sssom.tsv": {"sha256": SUPPORTED}}, receipt={}
    )
    output = tmp_path / "merged-registry-mediadive"
    candidate = ReviewedMediaDiveOverlay(config, SourceAdmission(), files, output, registry, build)
    assert candidate.shared == 1 and candidate.nodes[a["id"]]["name"] == a["name"]
    assert {row["id"] for row in candidate.staged_nodes} == {c["id"]}
    config["configuration"]["output_directory"] = str(output)
    for index, value in enumerate(config["merged_graph"]["source"].values()):
        value["input"]["filename"] = list(map(str, files[index * 2 : index * 2 + 2]))
    del config["merged_graph"]["destination"]["registry_mediadive"]["compression"]
    config_path = tmp_path / "staging.yaml"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False))
    candidate.stage(config_path)
    from multiprocessing.pool import ThreadPool

    with patch("kgx.cli.cli_utils.Pool", ThreadPool):
        merge(str(config_path), processes=1)
    candidate.verify_loose(output)
    namespace = candidate.receipt["overlay"]["namespace_readback"]
    assert namespace["checked_owners"] == 1
    assert namespace["biomedical_control"] == {"MIM:0000001": "http://identifiers.org/mim/0000001"}
    (output / "manifest.json").write_text(
        json.dumps(
            {
                "provenance": {
                    "mim_registry": candidate.receipt,
                    "source_finalization": {"required": True, "diagnostic_opt_out": False},
                }
            }
        )
    )
    with tarfile.open(output / (ARCHIVE + ".tar.gz"), "w:gz") as archive:
        for name in (ARCHIVE + "_edges.tsv", ARCHIVE + "_nodes.tsv", "manifest.json"):
            archive.add(output / name, arcname=name)
    candidate.verify_archive(output)
    roles["material_scope_unified"]["sha256"] = "0" * 64
    (media / "source_finalization.json").write_text(json.dumps(source))
    config["merged_graph"]["destination"]["registry_mediadive"]["compression"] = "tar.gz"
    with pytest.raises(ValueError, match="corrected December"):
        ReviewedMediaDiveOverlay(config, SourceAdmission(), files, output, registry, build)
    roles["material_scope_unified"]["sha256"] = UNIFIED
    (media / "source_finalization.json").write_text(json.dumps(source))
    write_graph(media / "edges.tsv", [dict(relation, subject=b["id"], object=c["id"])], nodes=False)
    with pytest.raises(ValueError, match="reaches a reserved MIM"):
        ReviewedMediaDiveOverlay(config, SourceAdmission(), files, output, registry, build)
    write_graph(media / "nodes.tsv", [a, dict(b, same_as=c["id"])], nodes=True)
    with pytest.raises(ValueError, match="reserved ingredient scope"):
        ReviewedMediaDiveOverlay(config, SourceAdmission(), files, output, registry, build)
