"""Test source/registry scoring of two independently enrolled original nested stocks."""

import io
from types import SimpleNamespace

import pytest

from kg_microbe import ingredient_release_acceptance as gate
from kg_microbe.transform_utils.mediadive import nested_material
from tests.test_nested_stock_cohort import stock_fixture
from tests.test_nested_stock_ingredient_census import graph_bytes, original_and_derived


def stock_graph():
    """Return both accepted roles at each of two original source positions."""
    spec, bodies, originals = stock_fixture()
    selections = nested_material._selection(spec, bodies)
    _, _, example, _ = original_and_derived()
    rows = []
    for locator, raw in originals.items():
        stock = selections.for_locator(locator)
        record = gate.canonical_json(raw).decode()
        native = dict(
            example,
            subject=locator.split("#")[0],
            object=stock.source_id,
            source_assertion_id=locator,
            source_record=record,
        )
        rows += [native, stock.edge(locator, record)]
    return selections, originals, rows


def test_census_reopens_both_native_references_and_material_roles():
    """The union is accepted only if each source keeps its separately enrolled coordinates."""
    stocks, originals, rows = stock_graph()
    raw = graph_bytes(rows)
    seen = set()
    found = gate.checked_endpoints(
        io.BytesIO(raw), {"bytes": len(raw), "sha256": gate.content_sha256(raw)}, originals, stocks, seen
    )
    assert set(found.values()) == {stock.source_id for stock in stocks.enrollments()}
    assert seen == stocks.keys()
    records = {
        loc: {"cohort": "nested", "target": value, "parent": "100", "child_status": "present"}
        for loc, value in found.items()
    }
    counts = gate.nested_mixture_summary(records, found, seen)
    assert counts["reviewed_occurrences_by_source_solution"] == dict.fromkeys(found.values(), 1)
    assert counts["reviewed_whole_material_occurrences"] == 2
    with pytest.raises(ValueError, match="nested material"):
        gate.endpoints(io.StringIO(graph_bytes(rows[:-1]).decode()), originals, stocks)
    with pytest.raises(ValueError, match="nested material"):
        gate.endpoints(
            io.StringIO(graph_bytes([*rows[:-1], {**rows[-1], "object": rows[1]["object"]}]).decode()),
            originals,
            stocks,
        )
    extra = dict(originals)
    locator = "mediadive.solution:103#recipe/1"
    extra[locator] = list(originals.values())[-1]
    extra_native = dict(rows[-2], subject=locator.split("#")[0], source_assertion_id=locator)
    with pytest.raises(ValueError, match="uncertified|unenrolled|unexpected|nested"):
        gate.endpoints(io.StringIO(graph_bytes([*rows, extra_native]).decode()), extra, stocks)


def test_census_verifies_every_independent_owner_and_external_partition():
    """Corrupting the second owner fails an otherwise coherent, independently read registry pair."""
    stocks, _, _ = stock_graph()
    first, second = stocks.enrollments()
    pair = {"download_pair": {"sssom_sha256": first.sssom_sha, "companion_sha256": first.companion_sha}}
    owners = {
        s.native_owner: {"sha256": s.owner_sha, "ingredient_node": True, "source_ingredient_type": "STOCK_SOLUTION"}
        for s in stocks.enrollments()
    }
    reviewed = SimpleNamespace(disposition_rows=[])
    gate.verify_nested_registry(stocks, reviewed, owners, pair)
    for change in (
        {"sha256": first.owner_sha},
        {"ingredient_node": False},
        {"source_ingredient_type": "SINGLE_INGREDIENT"},
    ):
        damaged = {**owners, second.native_owner: owners[second.native_owner] | change}
        with pytest.raises(ValueError, match="nested stock owner"):
            gate.verify_nested_registry(stocks, reviewed, damaged, pair)
    with pytest.raises(ValueError, match="nested stock owner"):
        gate.verify_nested_registry(
            stocks, SimpleNamespace(disposition_rows=[{"subject_id": second.native_owner}]), owners, pair
        )


def test_nested_manifest_preserves_historical_shape_and_matches_each_stock_packet():
    """The caller's selected role has to match the precise source, permanent owner and packet."""
    spec, bodies, _ = stock_fixture()
    stocks = nested_material._selection(spec, bodies)
    first, second = spec["nested_stocks"]
    evidence, roles = gate.nested_manifest_evidence(spec, stocks)
    assert evidence == {"nested_stocks": [first, second]}
    assert roles == {first["role"], second["role"]}
    v3 = {key: value for key, value in spec.items() if key != "nested_stocks"} | {"nested_stock": first}
    assert gate.nested_manifest_evidence(v3, stocks.for_source(first["source_id"])) == (
        {"nested_stock": first},
        {first["role"]},
    )
    assert gate.nested_manifest_evidence(None, None) == ({}, set())
    with pytest.raises(ValueError, match="nested material roster"):
        gate.nested_manifest_evidence(v3, stocks)
    for key in ("native_owner", "source_id"):
        wrong = dict(spec, nested_stocks=[first, second | {key: first[key]}])
        with pytest.raises(ValueError, match="nested material source"):
            gate.nested_manifest_evidence(wrong, stocks)
    changed = dict(spec, artifacts=spec["artifacts"] | {second["role"]: {"sha256": stocks.enrollments()[0].packet_sha}})
    with pytest.raises(ValueError, match="nested material source"):
        gate.nested_manifest_evidence(changed, stocks)
