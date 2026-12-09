"""Check occurrence conservation, identity semantics and the ordinary production entry points."""

import io
import json
import tarfile
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from kg_microbe import ingredient_release_acceptance as gate
from kg_microbe.merge_utils import merge_kg
from kg_microbe.run import main


@pytest.mark.parametrize(
    "target",
    [
        "kgmicrobe.ingredient:cholesterol_lipid_concentrate",
        "unknown:123",
        "pubchem.compound:123",
        "CHEBI:",
        "CHEBI:123|456",
        "CHEBI:123 456",
        "CHEBI:123:456",
    ],
)
def test_supported_exact_mapping_to_evidence_only_target_is_unresolved(target):
    """Only an active external target may stand in for an enrolled permanent material."""
    owner = "MIM.ingredient:0000687"
    assert gate.identity_status(owner, target, {(owner, target)}, {owner}) == "endpoint_lacks_reviewed_identity"


def test_approved_source_identity_required_for_each_endpoint():
    """Bare provider, external, local and permanent identifiers all need reviewed, scope-specific evidence."""
    owner = gate.jcm.OWNER
    exact = {(owner, "CHEBI:1234"), (owner, "kgmicrobe.compound:test")}
    for target in [owner, "CHEBI:1234", "kgmicrobe.compound:test", gate.jcm.SOURCE]:
        assert gate.identity_status(None, target, exact) == "missing_current_source_identity_review"
    assert gate.identity_status(owner, owner, exact) == "reviewed_permanent_mim"
    assert gate.identity_status(owner, "CHEBI:1234", exact) == "reviewed_exact_same_material"
    assert gate.identity_status(owner, "kgmicrobe.compound:test", exact) == "endpoint_lacks_reviewed_identity"
    assert gate.identity_status(owner, "CHEBI:4321", exact) == "endpoint_lacks_reviewed_identity"
    assert (
        gate.identity_status(owner, gate.jcm.SOURCE, {(owner, gate.jcm.SOURCE)}) == "endpoint_lacks_reviewed_identity"
    )


def test_paired_identity_requires_a_projected_material():
    """An exact source decision still requires the owner to be an ingredient in the selected edition."""
    owner = gate.jcm.OWNER
    pair = {(owner, "CHEBI:1234")}
    for target in (owner, "CHEBI:1234"):
        assert gate.identity_status(owner, target, pair, set()) == "reviewed_owner_outside_ingredient_roster"
    assert gate.identity_status(owner, "CHEBI:1234", pair, {owner}) == "reviewed_exact_same_material"


@pytest.mark.parametrize(
    "changed_field", ["registry_selection_sha256", "source_archive_sha256", "registry_graph_edges"]
)
def test_archive_checks_the_original_acquisition_and_typed_counts(tmp_path, changed_field):
    """Identical public downloads cannot conceal a changed native selection or JSON count type."""
    expected = {
        "sssom_sha256": "a" * 64,
        "companion_sha256": "b" * 64,
        "registry_selection_sha256": "c" * 64,
        "source_archive_sha256": "d" * 64,
        "registry_graph_edges": 0,
    }
    altered = {**expected, changed_field: False if changed_field == "registry_graph_edges" else "e" * 64}
    raw = json.dumps({"provenance": {"mim_download_pair": altered}}).encode()
    path = tmp_path / "kg.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        member = tarfile.TarInfo("manifest.json")
        member.size = len(raw)
        archive.addfile(member, io.BytesIO(raw))
    with pytest.raises(ValueError, match="Archived MIM download pair differs"):
        gate.archive_result(path, {}, {}, download_pair=expected)


def test_graph_edges_cannot_hide_or_relabel_original_occurrences():
    """Validate each physical location and complete source record independently from its endpoint."""
    locator, parent = "mediadive.solution:1#recipe/1", "mediadive.solution:1"
    raw = {"compound_id": 1855, "compound": "test stock"}
    original = {locator: raw}
    header = "subject\tpredicate\tobject\tsource_assertion_id\tsource_record\trelation\tprimary_knowledge_source\n"
    row = (
        "\t".join(
            (parent, "biolink:has_part", gate.jcm.OWNER, locator, json.dumps(raw), "BFO:0000051", "infores:mediadive")
        )
        + "\n"
    )
    assert gate.endpoints(io.StringIO(header + row), original) == {locator: gate.jcm.OWNER}
    for changed in (
        "",
        row + row,
        row.replace("#recipe/1", "#recipe/2"),
        row.replace("test stock", "different stock"),
        row.replace("biolink:has_part", "biolink:related_to"),
        row.replace(parent, "mediadive.solution:2", 1),
        row.replace("BFO:0000051", "skos:exactMatch"),
        row.replace("infores:mediadive", "infores:other"),
    ):
        with pytest.raises(ValueError):
            gate.endpoints(io.StringIO(header + changed), original)


def test_nested_ingredients_are_conserved_and_counted_as_native_preparation_references():
    """Keep repeated stock references and missing definitions visible in both material and archive accounting."""
    header = "subject\tpredicate\tobject\tsource_assertion_id\tsource_record\trelation\tprimary_knowledge_source\n"
    parent = "mediadive.solution:1"
    records = {}
    edges = []
    for position, (child, status) in enumerate([(2, "present"), (2, "present"), (3, "missing")], 1):
        locator = f"{parent}#recipe/{position}"
        raw = {"solution_id": child, "solution": "stock"}
        target = f"mediadive.solution:{child}"
        records[locator] = dict(raw=raw, parent="1", cohort="nested", child_status=status, target=target)
        edges.append(
            "\t".join(
                [parent, "biolink:has_part", target, locator, json.dumps(raw), "BFO:0000051", "infores:mediadive"]
            )
            + "\n"
        )
    original = {loc: item["raw"] for loc, item in records.items()}
    actual = gate.endpoints(io.StringIO(header + "".join(edges)), original)
    summary = gate.nested_mixture_summary(records, actual)
    assert summary["source_solution_ids"] == 2
    assert summary["referencing_parent_solution_ids"] == 1
    assert summary["source_solution_ids_with_definition"] == 1
    assert summary["occurrences_by_source_solution"] == {"mediadive.solution:2": 2, "mediadive.solution:3": 1}
    assert summary["missing_child_ids"] == ["mediadive.solution:3"]
    assert summary["missing_child_occurrences"] == 1
    assert summary["unverified_whole_material_occurrences"] == 3
    assert summary["reviewed_whole_material_occurrences"] == 0
    for changed in (edges[1:], edges + edges[:1], edges + [edges[0].replace("#recipe/1", "#recipe/4")]):
        with pytest.raises(ValueError):
            gate.endpoints(io.StringIO(header + "".join(changed)), original)
    actual[f"{parent}#recipe/1"] = "MIM.ingredient:0000001"
    with pytest.raises(ValueError, match="differs from original solution identity"):
        gate.nested_mixture_summary(records, actual)


@pytest.mark.parametrize("damage", ["omitted", "relation", "primary_source"])
def test_archive_must_still_contain_the_nested_recipe_position(tmp_path, damage):
    """The physical archive retains the location, relation and attribution of the preparation."""
    path = tmp_path / "graph.tar.gz"
    edges = b"subject\tpredicate\tobject\tsource_assertion_id\tsource_record\trelation\tprimary_knowledge_source\n"
    locator = "mediadive.solution:1#recipe/1"
    original = {locator: {"solution_id": 2, "solution": "stock"}}
    if damage != "omitted":
        relation = "skos:exactMatch" if damage == "relation" else "BFO:0000051"
        primary = "infores:other" if damage == "primary_source" else "infores:mediadive"
        fields = [
            "mediadive.solution:1",
            "biolink:has_part",
            "mediadive.solution:2",
            locator,
            json.dumps(original[locator]),
            relation,
            primary,
        ]
        edges += ("\t".join(fields) + "\n").encode()
    manifest = {
        "provenance": {"source_finalization": {"required": True, "diagnostic_opt_out": False}},
        "members": {"graph_edges.tsv": {}},
    }
    with tarfile.open(path, "w:gz") as archive:
        for name, payload in [("manifest.json", json.dumps(manifest).encode()), ("graph_edges.tsv", edges)]:
            member = tarfile.TarInfo(name)
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
    message = (
        "Missing original ingredient occurrence" if damage == "omitted" else "Changed ingredient relation or primary"
    )
    with pytest.raises(ValueError, match=message):
        gate.archive_result(path, original, {locator: "mediadive.solution:2"})


def test_conflicting_holds_or_broader_matches_cannot_become_identity():
    """Keep exact rows usable solely for pairs with no conflicting current decision."""
    exact = {"subject_id": "MIM:0002625", "predicate_id": "skos:exactMatch", "object_id": "CHEBI:1234"}
    assert gate.unambiguous_exact([exact], []) == {(gate.jcm.OWNER, "CHEBI:1234")}
    assert not gate.unambiguous_exact([exact], [exact])
    assert not gate.unambiguous_exact([exact, {**exact, "predicate_id": "skos:broadMatch"}], [])


def test_preflight_reports_block_and_diagnostic_merge_remains_independent(tmp_path, monkeypatch):
    """An explicitly selected production profile blocks before KGX; the diagnostic CLI reports the reason."""
    select = tmp_path / "selector.json"
    select.write_text("{}")
    blockers = ["unverified_ingredient_occurrence_identities"]
    monkeypatch.setattr(gate, "assess", lambda *args, **kwargs: ({"production_ready": False, "blockers": blockers}, []))
    run = CliRunner().invoke(main, ["check-ingredient-release", str(select), "--show-rows"])
    assert run.exit_code == 2 and json.loads(run.output)["blockers"] == blockers
    config = {
        "configuration": {"output_directory": str(tmp_path / "output")},
        "merged_graph": {
            "source": {
                "mediadive": {
                    "input": {
                        "format": "tsv",
                        "filename": ["data/transformed/mediadive/nodes.tsv", "data/transformed/mediadive/edges.tsv"],
                    }
                }
            },
            "destination": {"graph": {"format": "tsv", "compression": "tar.gz", "filename": "merged-kg"}},
        },
    }
    monkeypatch.setattr(merge_kg, "parse_load_config", lambda path: config)
    monkeypatch.setattr(merge_kg, "_validate_publication_paths", lambda *args, **kwargs: None)
    with pytest.raises(ValueError, match="ordinary producer roster"):
        gate.validate_selection(config, Path(select), None)
    config["merged_graph"]["source"] = yaml.safe_load((gate.ROOT / "merge.yaml").read_text())["merged_graph"]["source"]
    with pytest.raises(ValueError, match="Production ingredient acceptance blocked"):
        merge_kg.load_and_merge(str(select), ingredient_release_gate=str(select))
    with pytest.raises(ValueError, match="complete strict merge"):
        gate.validate_selection(config, Path(select), ["mediadive"])
    config["configuration"]["allow_unfinalized_sources"] = True
    with pytest.raises(ValueError, match="complete strict merge"):
        gate.validate_selection(config, Path(select), None)
