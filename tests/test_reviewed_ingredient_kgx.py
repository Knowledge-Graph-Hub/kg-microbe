"""Exercise the portable identifier KGX publisher through the real, local KGM reader."""

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from kg_microbe import reviewed_ingredient_kgx as kgx
from kg_microbe.merge_utils.source_admission import SourceAdmission


def projection():
    """Represent one external relation, one provider claim and a separately registered, externally unmapped owner."""
    owners = {"MIM.ingredient:0000001", "MIM.ingredient:0000002"}
    triple = ("MIM.ingredient:0000001", "skos:broadMatch", "CHEBI:12345")
    fields = dict(
        subject=triple[0],
        predicate=triple[1],
        object=triple[2],
        relation=triple[1],
        primary_knowledge_source="infores:mediaingredientmech",
        knowledge_level="knowledge_assertion",
        agent_type="not_provided",
    )
    fields[kgx.ASSERTION_JSON] = json.dumps(
        {"decision": {"row_sha256": "d" * 64}, "free_text": "unprojected source annotation"}
    )
    native = SimpleNamespace(
        nodes={}, edges={triple: fields, ("MIM.assertion:placeholder", "biolink:related_to", triple[0]): {}}
    )
    external = {triple: "d" * 64}
    provider = {("mediadive.ingredient:12345", "skos:exactMatch", "MIM.ingredient:0000002")}
    return native, owners, external, provider


def test_identifier_kgx_loose_and_archived_readback(tmp_path, monkeypatch):
    """The true KGX parser restores every endpoint, including an owner with no external assertion."""
    schema = Path(__file__).parent / "resources/biolink_4_4_6"
    monkeypatch.setenv("KG_MICROBE_BIOLINK_MODEL", str(schema / "biolink-model.yaml"))
    monkeypatch.setenv("KG_MICROBE_BIOLINK_PREDICATE_MAP", str(schema / "predicate_mapping.yaml"))
    members, ids, edges = kgx.graph_tables(*projection())
    assert (
        len(ids) == 4
        and len(edges) == 2
        and b"unprojected" not in members["edges.tsv"]
        and b"MIM.assertion" not in members["nodes.tsv"]
    )
    archive = tmp_path / "ingredient-ids.zip"
    kgx.archive_graph(archive, members, ids, edges, SourceAdmission())
    kgx.archive_graph(archive, members, ids, edges, SourceAdmission(), verify=True)
    with pytest.raises(FileExistsError):
        kgx.archive_graph(archive, members, ids, edges, SourceAdmission())
    with zipfile.ZipFile(archive, "a") as z:
        z.writestr("unreviewed.tsv", b"unexpected")
    with pytest.raises(ValueError, match="inventory"):
        kgx.archive_graph(archive, members, ids, edges, SourceAdmission(), verify=True)


def test_identifier_kgx_refuses_changed_inputs_and_unreviewed_owners(tmp_path):
    """A digest mismatch, missing native edge or unregistered provider target prevents publication."""
    native, owners, external, provider = projection()
    with pytest.raises(ValueError, match="active graph"):
        kgx.graph_tables(native, owners, {}, provider)
    with pytest.raises(ValueError, match="assertion"):
        kgx.graph_tables(native, owners, dict.fromkeys(external, "bad"), provider)
    with pytest.raises(ValueError, match="unregistered"):
        kgx.graph_tables(
            native, owners, external, {("mediadive.ingredient:12345", "skos:exactMatch", "MIM.ingredient:0000999")}
        )
    members, ids, edges = kgx.graph_tables(native, owners, external, provider)
    with pytest.raises(ValueError, match="membership"):
        kgx.archive_graph(tmp_path / "invalid.zip", members, set(), edges, SourceAdmission())
    assert not (tmp_path / "invalid.zip").exists()
