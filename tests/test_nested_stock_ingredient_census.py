"""Keep the nested stock's source observation and derived whole-material endpoint independently verifiable."""

import csv
import io
import tarfile
from types import SimpleNamespace

import pytest

from kg_microbe import ingredient_release_acceptance as gate
from kg_microbe.transform_utils.mediadive import nested_material
from tests.test_nested_material_identity import nested_fixture


def original_and_derived():
    """Construct both physical graph roles from the same enrolled original coordinate."""
    spec, bodies, originals = nested_fixture()
    positions = nested_material.Positions(spec, bodies[nested_material.ROLE])
    locator, raw = next(iter(originals.items()))
    native = {
        "subject": locator.split("#")[0],
        "predicate": "biolink:has_part",
        "object": positions.source_id,
        "relation": "BFO:0000051",
        "primary_knowledge_source": "infores:mediadive",
        "knowledge_level": "observation",
        "agent_type": "manual_agent",
        "source_assertion_id": locator,
        "source_record": gate.canonical_json(raw).decode(),
    }
    for column, field in (("value", "amount"), ("unit", "unit"), ("g_l", "g_l"), ("mmol_l", "mmol_l")):
        if raw.get(field) is not None:
            native[column] = str(raw[field])
    return positions, originals, native, positions.edge(locator, native["source_record"])


def graph_bytes(rows):
    """Produce literal KGX TSV so both physical census entry points read the same cells."""
    output = io.StringIO(newline="")
    columns = dict.fromkeys(key for row in rows for key in row)
    writer = csv.DictWriter(
        output, fieldnames=columns, delimiter="\t", quoting=csv.QUOTE_NONE, quotechar=None, lineterminator="\n"
    )
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode()


def test_verified_nested_material_and_provider_roles_count_once_per_original():
    """Preserve the provider graph endpoint and count its additional material identity once."""
    positions, originals, native, derived = original_and_derived()
    raw = graph_bytes([derived, native])
    identity = {"bytes": len(raw), "sha256": gate.content_sha256(raw)}
    seen = set()
    found = gate.checked_endpoints(io.BytesIO(raw), identity, originals, positions, seen)
    records = {
        locator: {"cohort": "nested", "target": positions.source_id, "parent": "1", "child_status": "present"}
        for locator in originals
    }
    summary = gate.nested_mixture_summary(records, found, seen)
    assert summary["occurrences"] == summary["reviewed_whole_material_occurrences"] == 1
    assert list(found.values()) == [positions.source_id]
    assert summary["unverified_whole_material_occurrences"] == 0
    assert summary["reviewed_occurrences_by_source_solution"] == {positions.source_id: 1}
    with pytest.raises(ValueError, match="physical ingredient census edge"):
        gate.checked_endpoints(io.BytesIO(raw), {**identity, "sha256": "0" * 64}, originals, positions)
    with pytest.raises(ValueError, match="unenrolled nested material"):
        gate.endpoints(io.StringIO(raw.decode()), originals)


@pytest.mark.parametrize("damage", ["missing_material", "lost_reference", "duplicate_material", "changed_owner"])
def test_physical_archive_rejects_incomplete_or_extra_nested_roles(tmp_path, damage):
    """Reject a corrupted role even when a physical tar carries matching graph byte hashes."""
    positions, originals, native, derived = original_and_derived()
    variants = {
        "missing_material": [native],
        "lost_reference": [derived],
        "duplicate_material": [native, derived, derived],
        "changed_owner": [native, {**derived, "object": "MIM.ingredient:0000001"}],
    }
    raw = graph_bytes(variants[damage])
    manifest = {
        "provenance": {"source_finalization": {"required": True, "diagnostic_opt_out": False}},
        "members": {"kg_edges.tsv": {"bytes": len(raw), "sha256": gate.content_sha256(raw)}},
    }
    path = tmp_path / "kg.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        for name, body in [("manifest.json", gate.canonical_json(manifest)), ("kg_edges.tsv", raw)]:
            member = tarfile.TarInfo(name)
            member.size = len(body)
            archive.addfile(member, io.BytesIO(body))
    with pytest.raises(ValueError, match="nested material|original ingredient occurrence"):
        gate.archive_result(path, originals, dict.fromkeys(originals, positions.source_id), nested_positions=positions)


def test_nested_permanent_owner_requires_the_two_downloads_and_eligible_native_stock():
    """A native source decision requires the same stock in the selected paired registry."""
    positions, _, _, _ = original_and_derived()
    pair = {"sssom_sha256": positions.sssom_sha, "companion_sha256": positions.companion_sha}
    owner = {"sha256": positions.owner_sha, "source_ingredient_type": "STOCK_SOLUTION", "ingredient_node": True}
    reviewed = SimpleNamespace(disposition_rows=[])
    gate.verify_nested_registry(positions, reviewed, {positions.native_owner: owner}, {"download_pair": pair})
    for changed in ({"ingredient_node": False}, {"source_ingredient_type": "SINGLE_INGREDIENT"}, {"sha256": "0" * 64}):
        with pytest.raises(ValueError, match="nested stock owner"):
            gate.verify_nested_registry(
                positions, reviewed, {positions.native_owner: owner | changed}, {"download_pair": pair}
            )
    with pytest.raises(ValueError, match="nested stock owner"):
        gate.verify_nested_registry(positions, reviewed, {positions.native_owner: owner}, {})
