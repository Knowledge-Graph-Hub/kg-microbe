"""Exercise MIM coordinate evidence through KG-Microbe's ordinary writer and graph checks."""

from types import SimpleNamespace

import pytest

from kg_microbe.ingredient_release_acceptance import summarize
from kg_microbe.transform_utils.mediadive import reviewed_ingredient as jcm
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256
from kg_microbe.utils.source_finalization import SourceFinalizationRequired


@pytest.fixture
def candidate(monkeypatch):
    """Make an artificial finite population without using or disclosing provider records."""
    raw = {"compound_id": 4, "token": "original"}
    source = {key: {"sha256": content_sha256(key.encode())} for key in water.ORIGINAL_ROLES}
    rows = []
    for i in range(3958):
        selected = i < 118
        rows.append(
            {
                "coordinate": f"mediadive.solution:1#recipe/{i + 1}",
                "source_row_sha256": content_sha256(canonical_json(raw)),
                "source_context_sha256": content_sha256(str(i).encode()),
                "medium_detail_copies": 1,
                "owner_id": water.NATIVE_OWNER if selected else None,
                "scope": "SELECTED" if selected else "OPEN",
                "disposition": "SUPPORTED" if selected else "OPEN",
            }
        )
    claims = [
        {**row, "source_id": water.SOURCE, "graph_id": water.OWNER, "scope": "listed_source_coordinate"}
        for row in rows[:118]
    ]
    data = canonical_json(
        {"coverage": rows, "source_id": water.SOURCE, "source_inputs": {**source, "owner": {"sha256": water.OWNER_SHA}}}
    )
    monkeypatch.setattr(water, "COVERAGE_SHA", content_sha256(data))
    monkeypatch.setattr(water, "CLAIMS_SHA", content_sha256(canonical_json(claims)))
    snapshots = {kg: source[native] for native, kg in water.ORIGINAL_ROLES.items()}
    snapshots[water.ROLE] = {"sha256": water.COVERAGE_SHA}
    return raw, data, snapshots


def test_native_evidence_is_exact_and_all_original_contexts_are_bound(candidate):
    """Reject changed native data, claims or a switched physical provider input."""
    raw, evidence, snapshots = candidate
    positions = water.positions(evidence, snapshots)
    assert len(positions) == 3958
    assert water.target(positions, "mediadive.solution:1#recipe/1", raw) == water.OWNER
    assert water.target(positions, "mediadive.solution:1#recipe/119", raw) == water.SOURCE
    with pytest.raises(SourceFinalizationRequired):
        water.positions(evidence + b" ")
    for role in snapshots:
        with pytest.raises(SourceFinalizationRequired):
            water.positions(evidence, {**snapshots, role: {"sha256": "different"}})
    with pytest.raises(SourceFinalizationRequired):
        water.read_recorded(jcm.PROFILE, snapshots, None)


def test_ordinary_endpoint_and_census_respect_approved_and_open_coordinates(candidate):
    """Do not generalize a supported owner to other positions of the same source."""
    raw, evidence, snapshots = candidate
    coverage = water.positions(evidence, snapshots)
    transform = SimpleNamespace(_reviewed_water_positions=coverage)
    selected, outside = "mediadive.solution:1#recipe/1", "mediadive.solution:1#recipe/119"
    for key, target in ((selected, water.OWNER), (outside, water.SOURCE)):
        assert (
            MediaDiveTransform.standardize_compound_id(
                transform, "4", "original", source_record=raw, source_assertion_id=key
            )
            == target
        )
    for key, record in ((selected, {**raw, "token": "changed"}), ("unknown", raw), (None, raw)):
        with pytest.raises(SourceFinalizationRequired):
            MediaDiveTransform.standardize_compound_id(
                transform, "4", "original", source_record=record, source_assertion_id=key
            )
    summary, _ = summarize(
        {selected: raw, outside: raw}, {selected: water.OWNER, outside: water.SOURCE}, {}, set(), coverage
    )
    assert summary["occurrences_by_identity_evidence"]["reviewed_permanent_mim"] == 1
    assert summary["source_ids_fully_accepted"] == 0
    with pytest.raises(SourceFinalizationRequired):
        summarize({outside: raw}, {outside: water.OWNER}, {}, set(), coverage)


def test_graph_verification_rejects_display_aliases_wrong_complement_and_scope():
    """Validate both dispositions, material display and the withheld external relation."""
    selected, outside = "mediadive.solution:2#recipe/1", "mediadive.solution:2#recipe/2"
    raw = canonical_json({"compound_id": 4, "token": "original"})
    digest = content_sha256(raw)
    coords = {selected: (digest, water.OWNER), outside: (digest, water.SOURCE)}
    nodes = [{"id": jcm.OWNER, "name": jcm.NAME}, {"id": water.OWNER, "name": water.NAME}]
    edges = [
        {
            "subject": "mediadive.solution:2",
            "predicate": "biolink:has_part",
            "object": owner,
            "source_assertion_id": key,
            "source_record": raw.decode(),
        }
        for key, (_, owner) in coords.items()
    ]
    jcm.verify_members(nodes, edges, {}, coords)
    for successor_nodes, successor_edges in (
        (nodes[:-1], edges),
        (nodes + [nodes[-1]], edges),
        ([nodes[0], {**nodes[1], "name": "Generic water"}], edges),
        ([nodes[0], {**nodes[1], "xref": water.HELD}], edges),
        (nodes, [edges[0]]),
        (nodes, [edges[0], edges[0]]),
        (nodes, [edges[0], {**edges[1], "object": water.OWNER}]),
        (nodes, [{**edges[0], "source_record": "{}"}, edges[1]]),
        (nodes, [*edges, {"subject": water.OWNER, "object": water.HELD, "predicate": "skos:exactMatch"}]),
    ):
        with pytest.raises(SourceFinalizationRequired):
            jcm.verify_members(successor_nodes, successor_edges, {}, coords)


@pytest.mark.parametrize("compressed", [True, False])
def test_reopen_archive_carries_complete_native_product_and_verifies_every_endpoint(
    tmp_path, monkeypatch, candidate, compressed
):
    """Reopen the graph archive and loose files, including every open coordinate and original coverage byte."""
    from kg_microbe.merge_utils.artifact_manifest import file_identity, write_graph_archive, write_loose_manifest
    from kg_microbe.merge_utils.source_qualifications import package_qualifications

    raw, evidence, _ = candidate
    nodes = tmp_path / "kg_nodes.tsv"
    edges = tmp_path / "kg_edges.tsv"
    ledger = tmp_path / "jcm-input.tsv"
    coverage = tmp_path / "water-input.json"
    ledger.write_text("source_assertion_id\tcomplete_source_row_sha256\n")
    monkeypatch.setitem(jcm.PINS, jcm.LEDGER_ROLE, content_sha256(ledger.read_bytes()))
    monkeypatch.setitem(jcm.FILES, jcm.LEDGER_ROLE, ledger)
    coverage.write_bytes(evidence)
    nodes.write_text(f"id\tname\n{jcm.OWNER}\t{jcm.NAME}\n{water.OWNER}\t{water.NAME}\n")
    positions = water.positions(evidence)
    header = "subject\tpredicate\tobject\tsource_assertion_id\tsource_record\n"
    rows = [
        f"mediadive.solution:1\tbiolink:has_part\t{target}\t{key}\t{canonical_json(raw).decode()}\n"
        for key, (_, target) in positions.items()
    ]
    edges.write_text(header + "".join(rows))
    audit = tmp_path / "endpoint-audit.tsv"
    audit.write_text("endpoint\tstate\nfixture-endpoint\tnonempty\n")
    record = {
        "source": "mediadive",
        "participation": "graph_input",
        "reviewed_ingredient_profile": water.PROFILE,
        "audit": {"path": str(audit), **file_identity(audit)},
        "summary": {"association_coverage_complete": True},
        "generation": {},
        "water_coordinate_coverage": {"path": str(coverage), **file_identity(coverage)},
    }
    qualification_members, _, portable = package_qualifications([record], tmp_path, "kg")
    provenance = {
        "source_finalization": {"required": True, "diagnostic_opt_out": False},
        "source_qualifications": portable,
    }
    output = tmp_path / ("kg.tar.gz" if compressed else "kg_manifest.json")
    write = write_graph_archive if compressed else write_loose_manifest
    verify = jcm.verify_archive if compressed else jcm.verify_loose
    members = [nodes, edges, *qualification_members]
    write(output, members, provenance)
    verify(output, "kg", water.PROFILE)
    from kg_microbe.utils.stable_ingredient_kgx import stable_identifier_uri

    jcm_uri = stable_identifier_uri(jcm.OWNER)
    water_uri = stable_identifier_uri(water.OWNER)
    water_target = "http://purl.obolibrary.org/obo/CHEBI_15377"
    micro_target = "http://purl.obolibrary.org/obo/MICRO_0000460"
    legacy_target = "https://w3id.org/kg-microbe/ingredient/vitamin_solution_see_medium_no_403"
    edge_rows = header.rstrip("\n") + "\trelation\n" + "".join(rows)
    for subject, predicate, target_id, relation, error in (
        (jcm_uri, "biolink:related_to", micro_target, "", None),
        (jcm_uri, "owl:sameAs", "CHEBI:15377", "", None),
        (water_uri, "biolink:related_to", water_target, "", None),
        (jcm_uri, "owl:sameAs", micro_target, "", "withheld mapping"),
        (legacy_target, "biolink:related_to", jcm.OWNER, "https://www.w3.org/2002/07/owl#sameAs", "withheld mapping"),
        (water_target, "biolink:related_to", water_uri, "skos:exactMatch", "held material equivalence"),
    ):
        edges.write_text(edge_rows + f"{subject}\t{predicate}\t{target_id}\t\t\t{relation}\n")
        write(output, members, provenance)
        if error:
            with pytest.raises(SourceFinalizationRequired, match=error):
                verify(output, "kg", water.PROFILE)
        else:
            verify(output, "kg", water.PROFILE)
    edges.write_text(header + "".join(rows))
    native_nodes = nodes.read_text()
    for subject, alias, error in (
        (micro_target, jcm_uri, "withheld external alias"),
        (jcm_uri, legacy_target, "withheld external alias"),
        (water_target, water_uri, "unreviewed owner alias"),
        (water_uri, water.SOURCE, "unreviewed owner alias"),
    ):
        nodes.write_text(native_nodes.replace("id\tname\n", "id\tname\txref\n") + f"{subject}\t\t{alias}\n")
        write(output, members, provenance)
        with pytest.raises(SourceFinalizationRequired, match=error):
            verify(output, "kg", water.PROFILE)
    nodes.write_text(native_nodes)
    with pytest.raises(SourceFinalizationRequired):
        verify(output, "kg", jcm.PROFILE)
    portable[0]["audit"]["sha256"] = water.COVERAGE_SHA
    write(output, members, provenance)
    with pytest.raises(SourceFinalizationRequired, match="endpoint audit identity"):
        verify(output, "kg", water.PROFILE)
    portable[0]["audit"]["sha256"] = file_identity(audit)["sha256"]
    extra = (
        "mediadive.solution:1\tbiolink:has_part\tCHEBI:15377\tmediadive.solution:1#recipe/3959\t"
        f"{canonical_json(raw).decode()}\n"
    )
    edges.write_text(header + "".join(rows) + extra)
    write(output, members, provenance)
    with pytest.raises(SourceFinalizationRequired, match="additional original water"):
        verify(output, "kg", water.PROFILE)
    edges.write_text(header + "".join(rows[:-1]))
    write(output, members, provenance)
    with pytest.raises(SourceFinalizationRequired):
        verify(output, "kg", water.PROFILE)


@pytest.mark.parametrize("field", ["predicate", "relation"])
@pytest.mark.parametrize(
    "term",
    [
        "owl:sameAs",
        "http://www.w3.org/2002/07/owl#sameAs",
        "https://www.w3.org/2004/02/skos/core#exactMatch",
        "https://w3id.org/biolink/vocab/same_as",
    ],
)
def test_withheld_water_assertion_rejects_predicate_and_relation_spellings(field, term):
    """Reject both directions of a withheld equivalence in either KGX assertion field."""
    for left, right in ((water.OWNER, water.HELD), (water.HELD, water.OWNER)):
        row = {"subject": left, "object": right, "predicate": "biolink:related_to", field: term}
        with pytest.raises(SourceFinalizationRequired, match="held material"):
            water.observe_edge(row, {}, set())
