"""Keep opaque BacDive source locators aligned to the native material item and its exact ChEBI ID."""

from pathlib import Path

import pytest

from kg_microbe.transform_utils.bacdive import material_occurrences as material
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json


def test_distinct_locations_for_equal_material_items():
    """A repeated source field retains two positions, with a separate opaque parent from another source record."""
    row = {"metabolite": material.LABEL, "Chebi-ID": 17521, "private": "fixture"}
    phase, block = material.SCOPE
    records = [
        {"opaque": 1, phase: {block: [row, False, row, {"metabolite": material.LABEL}, {"Chebi-ID": "17521"}]}},
        {"opaque": 2, phase: {block: row}},
    ]
    result = material.source_inventory(enumerate(records))
    assert result["coordinate_count"] == 3 and result["matching_source_records"] == 2
    assert result["typed_material_items"] == 5
    assert result["typed_item_classes"] == {"exact_material": 3, "literal_label_only": 1, "native_id_only": 1}
    assert {tuple(observation["field"]) for observation in result["selected"]} == {
        material.SCOPE,
        (*material.SCOPE, 0),
        (*material.SCOPE, 2),
    }
    assert all(
        set(item) == {"record_sha256", "field", "item_sha256", "coordinate_sha256"} for item in result["selected"]
    )
    first = material.source_inventory(enumerate(records), selected="first")
    assert first["selected"] == result["selected"][:1]
    one = material.source_inventory(enumerate(records), selected=first["selected"][0]["coordinate_sha256"])
    assert first == one
    with pytest.raises(ValueError, match="absent"):
        material.source_inventory(enumerate(records), selected="different")


def test_selected_mim_material_retains_position_in_complete_parent_list(monkeypatch):
    """Only the enrolled chemical's original item and position can enter the evidence comparison."""
    identity = material.Material("acetone", "CHEBI:15347", "bacdive.material-label:acetone")
    item = {"metabolite": "acetone", "Chebi-ID": 15347}
    different = {"metabolite": "different", "Chebi-ID": 15347}
    phase, block = material.SCOPE
    parent = {phase: {block: [different, item]}}
    observed = []
    material.observe_written(parent, [phase, block, 0], different, identity.target, observed, identity)
    material.observe_written(parent, [phase, block, 1], item, identity.target, observed, identity)
    expected = material.coordinate(content_sha256(canonical_json(parent)), [phase, block, 1], item)
    assert observed == [expected]
    fixture = canonical_json(
        {
            "material": {
                "literal_material": identity.label,
                "native_chemical_id": identity.target,
                "source_key": identity.source_key,
            },
            "selected": [{**expected, "serialized_native_chemical_ids": [identity.target]}],
        }
    )
    with pytest.raises(ValueError, match="Different MIM"):
        material.verify_mim_writer_report(observed, fixture)
    monkeypatch.setattr(material, "ACETONE_COHORT_SHA", content_sha256(fixture))
    report = material.verify_mim_writer_report(observed, fixture)
    assert report["native_chemical_id"] == identity.target
    assert report["mim_material_evidence_sha256"] == content_sha256(fixture)
    assert report["accepted_source_bindings"] == report["new_mim_bindings"] == 0
    with pytest.raises(ValueError, match="differ"):
        material.verify_mim_writer_report([dict(expected, item_sha256="changed")], fixture)
    with pytest.raises(ValueError, match="original|originate"):
        material.observe_written(parent, [phase, block, 0], item, identity.target, observed, identity)
    with pytest.raises(ValueError, match="Different MIM"):
        material.mim_cohort(b"{}")


def test_ambiguous_key_or_duplicate_coordinate_fails_closed():
    """An alternative chemical spelling or a duplicate entire source record cannot create an assignment."""
    phase, block = material.SCOPE
    item = {"metabolite": "different", "Chebi-ID": "17521"}
    record = {phase: {block: item}}
    with pytest.raises(ValueError, match="No original"):
        material.source_inventory(enumerate([record]))
    item["metabolite"] = material.LABEL
    with pytest.raises(ValueError, match="Duplicate"):
        material.source_inventory(enumerate([record, record]))


def test_source_emitter_observes_only_a_completed_material_write(monkeypatch):
    """The opt-in material receipt follows the native write and preserves the usual unselected graph rows."""
    from kg_microbe.transform_utils.bacdive.bacdive import BacDiveTransform
    from kg_microbe.transform_utils.constants import UTILIZATION_ACTIVITY, UTILIZATION_TYPE_TESTED

    class Rows:
        """Collect synthetic graph writes without persisting or publishing graph fields."""

        def __init__(self):
            """Retain the fixture's rows for comparison between identical input paths."""
            self.values = []

        def writerow(self, row, **kwargs):
            """Accept a native writer invocation."""
            self.values.append(row)

    transform = BacDiveTransform.__new__(BacDiveTransform)
    transform.metpo_metabolite_utilization_mappings = {"fixture": {"fixture": {"curie": "METPO:2000006"}}}
    transform.chemical_loader = None
    transform.chebi_categories = {}
    transform.knowledge_source = "infores:bacdive"
    monkeypatch.setattr(transform, "_create_node_row", lambda *args, **kwargs: args)
    phase, field = material.SCOPE
    item = {
        "metabolite": material.LABEL,
        "Chebi-ID": "17521",
        UTILIZATION_ACTIVITY: "fixture",
        UTILIZATION_TYPE_TESTED: "fixture",
    }
    record = {phase: {field: [None, item]}}
    block = record[phase][field]
    baseline_nodes, baseline_edges, nodes, edges = (Rows() for _ in range(4))
    transform._emit_metabolite_utilization(block, "unused:subject", baseline_nodes, baseline_edges, {})
    seen = []
    transform._emit_metabolite_utilization(block, "unused:subject", nodes, edges, {}, material_context=(record, seen))
    assert len(edges.values) == len(nodes.values) == 1
    assert baseline_edges.values == edges.values and nodes.values == baseline_nodes.values
    assert edges.values[0][2] == material.TARGET
    assert seen == material.source_inventory(enumerate([record]))["selected"]
    with pytest.raises(ValueError, match="Duplicate"):
        material.writer_report(seen * 2)

    def fail_write(*args, **kwargs):
        """Simulate a failed edge write before the observation can be recorded."""
        raise OSError("test writer failed")

    monkeypatch.setattr(edges, "writerow", fail_write)
    pending = []
    with pytest.raises(OSError):
        transform._emit_metabolite_utilization(
            block, "unused:subject", nodes, edges, {}, material_context=(record, pending)
        )
    assert pending == []


def test_frozen_native_receipts_partition_all_original_fields():
    """Reconcile every opaque writer result and omission against the complete prior selection."""
    folder = Path(__file__).resolve().parents[1] / "docs/bacdive-material-readback-2002/quinic-occurrences"
    for name, size in (("canary", 1), ("full", 96)):
        source_bytes = (folder / f"source-{name}.json").read_bytes()
        source = read_json(source_bytes)
        writer = read_json((folder / f"writer-{name}.json").read_bytes())
        assert writer["source_receipt_sha256"] == content_sha256(source_bytes)
        assert source["original_source_sha256"] == writer["original_source_sha256"] == material.RAW_SHA
        assert source["native_chemical_id"] == writer["native_chemical_id"] == material.TARGET
        assert writer["new_mim_bindings"] == source["new_mim_bindings"] == 0
        assert (
            source["historical_graph_edges_verified_by_coordinate"]
            == writer["historical_graph_edges_verified_by_coordinate"]
            == 0
        )
        fields = {row["coordinate_sha256"]: row for row in source["selected"]}
        for key, row in fields.items():
            assert set(row) == {"coordinate_sha256", "field", "record_sha256", "item_sha256"}
            assert key == content_sha256(canonical_json({k: row[k] for k in ("record_sha256", "field")}))
        assert len(fields) == len(source["selected"]) == writer["selected_source_fields"] == size
        emitted = {row["coordinate_sha256"]: row for row in writer["material_coordinates"]}
        assert all(row == fields[key] for key, row in emitted.items())
        assert len(emitted) == len(writer["material_coordinates"]) == writer["source_fields_observed"]
        assert sorted(fields.keys() - emitted.keys()) == writer["fields_without_native_predicate"]
        assert len(fields) - len(emitted) == writer["fields_without_native_writer_event"]
        if name == "full":
            assert content_sha256(canonical_json(source["selected"])) == source["complete_coordinate_set_sha256"]
            assert writer["source_fields_observed"] == 94


def test_probe_parses_exact_captured_routing_despite_selector_change(tmp_path, monkeypatch):
    """Keep the material replay on the admitted bytes even when the ordinary caller would select a different file."""
    from kg_microbe.merge_utils.source_admission import SourceAdmission
    from kg_microbe.utils.mapping_file_utils import load_metpo_metabolite_utilization_mappings
    from scripts.adhoc import probe_bacdive_quinic_writer as probe

    first, second = tmp_path / "first", tmp_path / "second"
    texts = (
        "ID\tlabel\tsynonym property and value TUPLES\tassay outcome\n\n"
        "METPO:FixtureA\tmaterial\toboInOwl:hasRelatedSynonym 'fixture'\t+\n"
    )
    for root, identifier in ((first, "FixtureA"), (second, "FixtureB")):
        root.mkdir()
        (root / "metpo-properties.tsv").write_text(texts.replace("FixtureA", identifier))
    guard = SourceAdmission()
    capture = guard.capture

    def change_selector_after_read(path, **kwargs):
        """Change the template directory after capturing the original routing bytes."""
        value = capture(path, **kwargs)
        monkeypatch.setenv("KG_MICROBE_METPO_TEMPLATE_DIR", str(second))
        return value

    monkeypatch.setattr(guard, "capture", change_selector_after_read)
    monkeypatch.setenv("KG_MICROBE_METPO_TEMPLATE_DIR", str(first))
    monkeypatch.setattr(probe, "ROUTING_SHA", content_sha256(texts.encode()))
    assert probe.capture_routing(guard)["fixture"]["+"]["curie"] == "METPO:FixtureA"
    guard.verify()
    assert load_metpo_metabolite_utilization_mappings()["fixture"]["+"]["curie"] == "METPO:FixtureB"
