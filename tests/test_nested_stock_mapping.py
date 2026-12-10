"""Verify external row ownership and the independent whole-stock role for KG #2144."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from kg_microbe.transform_utils.mediadive import input_manifest, nested_material
from kg_microbe.transform_utils.mediadive import nested_stock_mapping as mapping
from kg_microbe.utils.ingredient_bundle_contract import canonical_json as encode
from kg_microbe.utils.ingredient_bundle_contract import content_sha256 as sha
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from tests.test_nested_material_identity import nested_fixture

V6 = "336cfed81544dc31795fbe56bb7fa0f03b40a341fb67322fab899312373a58a6"
V7 = "b0e97e45accb33ba6e5f332cedda5e362fe446a580274db435a2bcb11d59eb48"


def test_v7_retains_the_complete_preceding_roster():
    """The two mapping commitments and added stock are confined to the new registered version."""
    before, after = input_manifest.registered(V6), input_manifest.registered(V7)
    stock = after["nested_stocks"].pop()
    artifact = after["artifacts"].pop(stock["role"])
    assert after == before
    assert stock["source_id"] == mapping.SOURCE
    assert stock["native_owner"] == mapping.OWNER and stock["owner_sha256"] == mapping.OWNER_SHA
    assert stock["positions"] == 21 and tuple(stock["same_name_source_ids"]) == mapping.SAME_NAME
    assert artifact["sha256"] == "c296287fd98694ff2c1b63ee36ef71e98791d4e58b6be057084c69d33c4bb1ec"
    assert [r["row_sha256"] for r in stock["external_mapping_commitments"]] == [
        "017b1b545de5f9520de357d2d0a51138395a95d2bf874b41c58fc4744c136a42",
        "472f18436b319321c8d0e73ccf4a294e7610d86725e19cf8f5d41b3566784fac",
    ]


def stock_fixture():
    """Make small distinguishable full rows and one typed, coordinate-specific stock record."""
    spec, bodies, originals = nested_fixture()
    packet = json.loads(bodies[nested_material.ROLE])
    stock = spec["nested_stock"]
    stock.update(
        source_id=mapping.SOURCE,
        native_owner=mapping.OWNER,
        owner_sha256=mapping.OWNER_SHA,
        generic_label_disposition="SOURCE_ID_ONLY",
        same_name_source_ids=list(mapping.SAME_NAME),
    )
    commitments, ledger, physical = [], [], {}
    for position, predicate, obj, disposition in mapping.DECISIONS:
        row = {"subject_id": mapping.OWNER, "predicate_id": predicate, "object_id": obj, "comment": "fixture"}
        physical[disposition] = [row]
        commitment = {
            "source_position": position,
            "row_sha256": sha(encode(row)),
            "predicate_id": predicate,
            "object_id": obj,
            "disposition": disposition,
        }
        commitments.append(commitment)
        ledger.append(
            {
                **commitment,
                "subject_id": mapping.OWNER,
                "source_position": str(position),
                "owner_record": mapping.OWNER_PATH,
                "owner_record_sha256": mapping.OWNER_SHA,
            }
        )
    stock["external_mapping_commitments"] = commitments
    packet.update({key: stock[key] for key in ("source_id", "generic_label_disposition", "same_name_source_ids")})
    packet["owner"].update(
        mim_id=mapping.OWNER,
        path=mapping.OWNER_PATH,
        owner_sha256=mapping.OWNER_SHA,
        external_assertions=2,
        external_mapping_commitments=commitments,
    )
    for review in packet["reviews"].values():
        review["target_id"] = "stock-4178"
    [(locator, original)] = originals.items()
    original["solution_id"] = 4178
    packet["coordinates"][0]["source_record_sha256"] = sha(encode(original))
    packet["coordinates_sha256"] = stock["coordinate_set_sha256"] = sha(encode(packet["coordinates"]))
    body = encode(packet)
    spec["artifacts"][stock["role"]]["sha256"] = sha(body)
    tables = physical["SUPPORTED"], physical["WITHHOLD"], ledger
    return spec, body, locator, original, tables


@pytest.mark.parametrize("change", ["swap", "extra", "comment", "owner", "withdrawn", "relocated"])
def test_census_rejects_an_altered_physical_partition_or_ledger(change):
    """A complete hash-bound row in its original partition is required for each commitment."""
    spec, _, _, _, (supported, held, ledger) = stock_fixture()
    evidence = spec["nested_stock"]["external_mapping_commitments"]
    mapping.verify_rows(evidence, supported, held, ledger)
    if change == "swap":
        supported, held = held, supported
    elif change == "extra":
        held.append(deepcopy(held[0]))
    elif change == "comment":
        supported[0]["comment"] += "!"
    elif change == "owner":
        ledger[0]["owner_record_sha256"] = "0" * 64
    elif change == "withdrawn":
        ledger[1]["disposition"] = "WITHHOLD"
    else:
        ledger[1]["source_position"] = "2828"
    with pytest.raises(SourceFinalizationRequired):
        mapping.verify_rows(evidence, supported, held, ledger)


def test_external_rows_confer_no_graph_occurrence_endpoint(monkeypatch):
    """Only the original child and independently reviewed permanent material may appear at their roles."""
    spec, body, locator, original, tables = stock_fixture()
    monkeypatch.setattr(mapping, "release_tables", lambda raw, release: tables)
    with pytest.raises(SourceFinalizationRequired, match="missing original"):
        nested_material.Positions(spec, body)
    positions = nested_material.Positions(spec, body, release_body=b"fixture")
    edge = positions.edge(locator, encode(original).decode())
    assert edge["object"] == positions.owner
    assert positions.observe_material(edge, set())
    for _, _, endpoint, _ in mapping.DECISIONS:
        with pytest.raises(SourceFinalizationRequired):
            positions.observe_material({**edge, "object": endpoint}, set())
    for target in (
        "NCIT:C896",
        "https://mediadive.dsmz.de/download/solution/595/pdf",
        "https://mediadive.dsmz.de/download/solution/595",
        "https://mediadive.dsmz.de/solution/595/",
    ):
        with pytest.raises(SourceFinalizationRequired):
            positions.observe_material(
                {"subject": positions.owner, "object": target, "predicate": "skos:closeMatch"}, set()
            )
        with pytest.raises(SourceFinalizationRequired):
            positions.observe_node({"id": target, "xref": positions.owner})
    from scripts.adhoc.rehearse_nested_material_2074 import check_provider_urls

    assert check_provider_urls(positions) == 60
    for text in (
        "https://mediadive.dsmz.de/download/solution/595?scope=full",
        "https://mediadive.dsmz.de/download/solution/5\t95",
        "https://mediadive.dsmz.de/ingredients/595",
    ):
        assert nested_material.graph_identity(text) not in mapping.SAME_NAME
    spec, bodies, _ = nested_fixture()
    old = json.loads(bodies[nested_material.ROLE])
    old["owner"]["external_assertions"] = 2
    body = encode(old)
    spec["artifacts"][nested_material.ROLE]["sha256"] = sha(body)
    with pytest.raises(SourceFinalizationRequired, match="unexpected external"):
        nested_material.Positions(spec, body, release_body=b"fixture")


def test_sparse_package_binds_verified_registry_and_graph(tmp_path, monkeypatch):
    """Reopening a pinned census also requires the same physical registry, graph, manifest and source marker."""
    from kg_microbe.merge_utils.source_admission import SourceAdmission
    from scripts.adhoc import archive_nested_material_source_2074 as package

    marker = b"source marker"
    graph, registry, census = (tmp_path / name for name in ("edges.tsv", "selection.json", "census.json"))
    graph.write_bytes(b"finite graph")
    registry.write_bytes(b"original selection")
    pair = {
        "sssom_sha256": "a" * 64,
        "companion_sha256": "b" * 64,
        "registry_selection_sha256": sha(registry.read_bytes()),
    }
    stock = SimpleNamespace(enrollments=lambda: [SimpleNamespace(sssom_sha="a" * 64, companion_sha="b" * 64)])
    version = "c" * 64
    raw = encode(
        {
            "mim_download_pair": pair,
            "source_finalization_sha256": sha(marker),
            "ingredient_input_manifest": {"sha256": version},
            "archive": "unverified",
            "production_ready": False,
            "source_members": {graph.name: SourceAdmission().capture(graph)},
        }
    )
    census.write_bytes(raw)
    monkeypatch.setattr(package, "STOCK_4178_CENSUS", sha(raw))

    def reopen():
        """Reopen fresh physical inputs on each independent check."""
        return package.paired_registry(SourceAdmission(), stock, registry, census, marker, version, [graph])

    assert reopen() == pair
    for file in (registry, graph, census):
        original = file.read_bytes()
        file.write_bytes(original + b" ")
        with pytest.raises(SourceFinalizationRequired):
            reopen()
        file.write_bytes(original)
