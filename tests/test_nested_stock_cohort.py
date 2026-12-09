"""Compose distinct reviewed stock packets while preserving their original coordinate identities."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from kg_microbe.transform_utils.mediadive import input_manifest, nested_material
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from scripts.adhoc.rehearse_nested_material_2074 import canary
from tests.test_nested_material_identity import nested_fixture


def stock_fixture():
    """Return two separate reviewed stock packets, their selected manifest and original rows."""
    spec, bodies, originals = nested_fixture()
    first = spec.pop("nested_stock")
    second = deepcopy(first)
    second.update(
        role=nested_material.ROLE + "_92",
        source_id="mediadive.solution:92",
        native_owner="MIM:0008002",
        owner_sha256="3" * 64,
        owner_name="Source-qualified second stock",
        same_name_source_ids=["mediadive.solution:92", "mediadive.solution:93"],
        generic_label_disposition="REJECTED_LABEL",
    )
    locator = "mediadive.solution:100#recipe/4"
    original = dict(next(iter(originals.values())), solution_id=92)
    originals[locator] = original
    rows = [
        {
            "coordinate_sha256": content_sha256(locator.encode()),
            "source_record_sha256": content_sha256(canonical_json(original)),
            "native_audit_row_sha256": "e" * 64,
        }
    ]
    second["coordinate_set_sha256"] = content_sha256(canonical_json(rows))
    second["definition_sha256"] = content_sha256(canonical_json({"id": 92, "name": "Test stock"}))
    spec["nested_stocks"] = [first, second]
    packet = read_json(bodies[first["role"]])
    packet.update(
        source_id=second["source_id"],
        same_name_source_ids=second["same_name_source_ids"],
        generic_label_disposition=second["generic_label_disposition"],
        source_definition_sha256=second["definition_sha256"],
        coordinates=rows,
        coordinates_sha256=second["coordinate_set_sha256"],
    )
    packet["owner"].update(mim_id=second["native_owner"], owner_sha256=second["owner_sha256"])
    for role, review in packet["reviews"].items():
        review.update(target_id="stock-92", review_id="stock-92-" + role)
    body = canonical_json(packet)
    spec["artifacts"][second["role"]] = {"filename": "nested-92.json", "sha256": content_sha256(body)}
    bodies[second["role"]] = body
    bodies[input_manifest.ROLE] = canonical_json(spec)
    return spec, bodies, originals


def test_two_stock_roles_keep_their_own_positions_and_owners():
    """Check both legitimate roles and reject swapped positions or an omitted packet."""
    spec, bodies, originals = stock_fixture()
    stocks = nested_material._selection(spec, bodies)
    assert len(stocks.keys()) == len(stocks.enrollments()) == 2
    seen = set()
    for locator, original in originals.items():
        stock = stocks.for_locator(locator)
        edge = stocks.edge(locator, canonical_json(original).decode())
        assert stocks.for_owner(edge["object"]) is stock
        assert stocks.observe_material(edge, seen)
        other = next(s for s in stocks.enrollments() if s is not stock)
        with pytest.raises(SourceFinalizationRequired):
            stocks.observe_material(dict(edge, object=other.owner), set())
    assert seen == stocks.keys()
    with pytest.raises(SourceFinalizationRequired, match="packets"):
        nested_material._selection(spec, {nested_material.ROLE: bodies[nested_material.ROLE]})


def test_777_canary_rejects_alternative_consistent_marker(tmp_path):
    """Refuse a different source marker even if its provider and graph hashes agree with its inputs."""
    for name in ("solutions.json", "edges.tsv"):
        (tmp_path / name).write_bytes(b"unrelated physical fixture")
    target = tmp_path / "solutions.json"
    digest = content_sha256(target.read_bytes())
    marker = {
        "consumed_inputs": {"mediadive_solutions": {"path": str(target), "sha256": digest}},
        "members": {"edges.tsv": {"sha256": digest}},
    }
    (tmp_path / "source_finalization.json").write_bytes(canonical_json(marker))
    with pytest.raises(SourceFinalizationRequired, match="different finalized 5980"):
        canary(SimpleNamespace(source=tmp_path, stock=777))
