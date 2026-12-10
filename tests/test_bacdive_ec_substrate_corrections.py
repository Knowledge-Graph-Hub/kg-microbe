"""Finite source-row corrections preserve original evidence, independent assay outputs and admission."""

import copy
import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

import pytest

from kg_microbe.transform_utils.bacdive import bacdive as producer
from kg_microbe.transform_utils.bacdive import ec_substrate_corrections as correction
from kg_microbe.utils.producer_audits import verify_producer_audits
from kg_microbe.utils.source_finalization import SourceFinalizationRequired, graph_rows, verify_finalized_source_files
from tests.test_bacdive_run_references import FIXTURE as RECORDS
from tests.test_bacdive_run_references import _run_fixture

FIXTURE = Path(__file__).parent / "resources/bacdive_ec_substrate_corrections/authority.json"
PHOSPHATE = {
    "CHEBI_ID": "CHEBI:1744",
    "substrate": "Para-nitrophenylphosphate (4-nitrophenyl phos",
    "KEGG_ID": "KEGG:C03360",
    "CAS_RN_ID": "CAS-RN:330-13-2",
    "EC_ID": "EC:3.1.3.1",
    "enzyme": "alkaline phosphatase",
    "pseudo_CURIE": "kgmicrobe.assay:API_NH_PAL",
    "reaction_name": "Alkaline phosphatase",
}
ONPG_ASSAY = "kgmicrobe.assay:API_20E_ONPG"
ONPG_NAME = "2-nitrophenyl beta-D-galactoside"
LEGACY_MAPPING = Path(producer.__file__).parent / "tmp" / producer.BACDIVE_MAPPING_FILE


def _evidence():
    """Read complete immutable original/native records without production data access."""
    raw = FIXTURE.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == "9dac3cd68874e887e116426e26f120b3ff6e8e04ae7d24210ae0f049a054abb6"
    return json.loads(raw)


def _originals():
    """Return the complete reviewed legacy cells, including the trailing space and contradictory KEGG."""
    return [(row["line_number"], row["row"]) for row in _evidence()["legacy_rows"]["selected_rows"]]


def _policy():
    """Read the actual finite canonical policy through its production parser."""
    with correction.POLICY_PATH.open() as stream:
        return correction.load_policy(stream)


def _apply(rows, policies=None):
    """Exercise production correction, never a copied mapping loop."""
    return correction.apply_corrections(
        rows, _policy() if policies is None else policies, knowledge_source="infores:bacdive"
    )


def _write_source(path, rows):
    """Serialize a tiny selected source cohort with real schema and original cell values."""
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=correction.SOURCE_FIELDS, delimiter="\t")
        writer.writeheader()
        writer.writerows(row for _, row in rows)


def _write_policy(path, rules, fields=correction.POLICY_FIELDS):
    """Retain an earlier policy generation for comparisons on the same source rows."""
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rules)


def _legacy_rows():
    """Read the complete shipped producer input with its physical line numbers."""
    with LEGACY_MAPPING.open() as source:
        return list(correction._rows(source))


def _run(tmp_path, monkeypatch, rows, records=None, during_prepare=None, policy_path=correction.POLICY_PATH):
    """Run the existing tiny real producer fixture, injecting only its finite legacy source table."""
    real_prepare = correction.prepare_corrections
    captured = []

    def prepare(transform, legacy_path):
        """Use actual snapshots and correction after writing a synthetic source before its read."""
        if rows is None:
            legacy_path.write_bytes(LEGACY_MAPPING.read_bytes())
        else:
            _write_source(legacy_path, rows)
        captured.append(transform)
        result = real_prepare(transform, legacy_path, policy_path=policy_path)
        if during_prepare:
            during_prepare(transform, legacy_path, result)
        return result

    monkeypatch.setattr(producer, "prepare_corrections", prepare)
    edges, nodes = _run_fixture(tmp_path, monkeypatch, [] if records is None else records)
    return captured[0], edges, nodes


def test_policy_exact_original_cells_and_independent_stereostructures():
    """Each rule has a complete reviewed source row and the two stereoisomers remain distinct."""
    evidence = _evidence()
    (onpg,) = [row for _, row in _legacy_rows() if row["pseudo_CURIE"] == ONPG_ASSAY]
    expected_rows = [row for _, row in _originals()] + [PHOSPHATE, onpg]
    assert {tuple(rule[key] for key in correction.SOURCE_FIELDS) for rule in _policy()} == {
        tuple(row[key] for key in correction.SOURCE_FIELDS) for row in expected_rows
    }
    native = {
        item["node"]["id"].rsplit("_", 1)[-1]: item["node"]
        for item in evidence["raw_selected_nodes_or_exact_identifier_references"]
    }
    for source, identifier in zip(evidence["primary_structure_witnesses"], ("91122", "546840"), strict=True):
        properties = {p["pred"].rsplit("/", 1)[-1]: p["val"] for p in native[identifier]["meta"]["basicPropertyValues"]}
        assert properties["inchi_string"] == source["inchi"]
        assert properties["inchi_key_string"] == source["inchi_key"]
    assert native["91122"]["meta"]["definition"]["val"].startswith("An α-")
    assert "β-" in native["91122"]["meta"]["definition"]["val"]  # Original prose caveat retained.
    assert evidence["withheld_kegg_witness"]["name"] == "alpha,alpha-Trehalose"


def test_four_complete_rows_correct_only_their_reviewed_targets_and_withhold_wrong_kegg():
    """Line120's ancillary contradiction is audit-only; no raw cells are mutated."""
    originals = _originals()
    before = copy.deepcopy(originals)
    rows, audit = _apply(originals)
    assert originals == before
    assert [row["CHEBI_ID"] for row in rows] == ["CHEBI:546840", "CHEBI:91122", "CHEBI:546840", "CHEBI:546840"]
    assert [entry["source_line"] for entry in audit] == ["28", "119", "120", "271"]
    assert rows[2]["KEGG_ID"] == ""
    assert json.loads(audit[2]["source_row_json"])["KEGG_ID"] == "KEGG:C01083"
    assert audit[2]["withheld_source_fields"] == "KEGG_ID"
    assert all(entry["status"] == "corrected" for entry in audit)
    for row, entry in zip(rows, audit, strict=True):
        edge = json.loads(entry["emitted_edge_json"])
        assert edge == {
            "subject": row["EC_ID"],
            "predicate": "biolink:has_input",
            "object": row["CHEBI_ID"],
            "relation": "RO:0002233",
            "primary_knowledge_source": "infores:bacdive",
            "knowledge_level": "knowledge_assertion",
            "agent_type": "manual_agent",
        }


@pytest.mark.parametrize("field", correction.SOURCE_FIELDS)
@pytest.mark.parametrize("index", range(4))
def test_one_changed_original_cell_cannot_inherit_reviewed_correction(field, index):
    """A known row cannot evade exact review by changing or blanking any source field."""
    rows = _originals()
    rows[index][1][field] = "" if rows[index][1][field] else "changed"
    with pytest.raises(ValueError, match="scope changed"):
        _apply(rows)


def test_unrelated_old_id_is_not_a_global_alias_and_does_not_gain_new_identity():
    """An unrelated EC/source record keeps every cell; policy does not rewrite an ontology ID globally."""
    row = {**_originals()[0][1], "EC_ID": "EC:1.1.1.1", "CAS_RN_ID": "", "pseudo_CURIE": "kgmicrobe.assay:other"}
    rows, audit = _apply([(7, row)])
    assert rows == [row] and audit == []


def test_duplicates_and_already_corrected_rows_keep_full_multiplicity():
    """Reordered physical rows stay scoped by complete cells, not a historical ordinal allowlist."""
    original = _originals()[1][1]
    first, audit = _apply([(11, original), (9, original)])
    assert len(first) == len(audit) == 2
    assert [entry["source_line"] for entry in audit] == ["11", "9"]
    second, second_audit = _apply(list(enumerate(first, 40)))
    assert second == first
    assert all(entry["status"] == "already_corrected" for entry in second_audit)


def test_api_nh_pal_emits_registry_identity_and_label(tmp_path, monkeypatch):
    """Read the actual producer files and retain the literal mismatched raw cells in the audit."""
    transform, edges, nodes = _run(tmp_path, monkeypatch, [(307, PHOSPHATE)])
    assert [(row["subject"], row["predicate"], row["object"]) for row in edges] == [
        ("EC:3.1.3.1", "biolink:has_input", "CHEBI:17440")
    ]
    assert [(node["id"], node["name"]) for node in nodes] == [("CHEBI:17440", "4-nitrophenyl phosphate")]
    (entry,) = graph_rows(transform.output_dir / correction.AUDIT_FILE)
    assert json.loads(entry["source_row_json"]) == PHOSPHATE
    assert entry["status"] == "corrected"
    verify_producer_audits(transform)


def test_phosphate_rule_preserves_prior_policy_and_unrelated_source_rows(tmp_path, monkeypatch):
    """Compare the complete mapping and both saved producer graphs against the prior policy schema."""
    legacy_fields = [field for field in correction.POLICY_FIELDS if field != "corrected_substrate"]
    prior_policy = tmp_path / "prior.tsv"
    phosphate_rules = [rule for rule in _policy() if rule["pseudo_CURIE"] != ONPG_ASSAY]
    phosphate_policy = tmp_path / "phosphate.tsv"
    _write_policy(phosphate_policy, phosphate_rules)
    _write_policy(
        prior_policy,
        [rule for rule in phosphate_rules if rule["pseudo_CURIE"] != PHOSPHATE["pseudo_CURIE"]],
        legacy_fields,
    )
    originals = _legacy_rows()
    with prior_policy.open() as prior:
        baseline, old_audit = _apply(originals, correction.load_policy(prior))
    corrected, new_audit = _apply(originals, phosphate_rules)
    differences = [(old, new) for old, new in zip(baseline, corrected, strict=True) if old != new]
    expected = {**PHOSPHATE, "CHEBI_ID": "CHEBI:17440", "substrate": "4-nitrophenyl phosphate"}
    assert differences == [(PHOSPHATE, expected)]
    (entry,) = [item for item in new_audit if item not in old_audit]
    assert entry["source_line"] == "307"
    assert [item for item in new_audit if item != entry] == old_audit
    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    after.mkdir()
    _, old_edges, old_nodes = _run(before, monkeypatch, originals, policy_path=prior_policy)
    _, new_edges, new_nodes = _run(after, monkeypatch, originals, policy_path=phosphate_policy)
    (old_edge,) = [row for row in old_edges if row["object"] == PHOSPHATE["CHEBI_ID"]]
    (old_node,) = [row for row in old_nodes if row["id"] == PHOSPHATE["CHEBI_ID"]]
    assert old_edge["subject"] == PHOSPHATE["EC_ID"] and old_node["name"] == PHOSPHATE["substrate"]
    expected_edge = {**old_edge, "object": expected["CHEBI_ID"]}
    expected_node = {**old_node, "id": expected["CHEBI_ID"], "name": expected["substrate"]}
    assert Counter(tuple(r.items()) for r in new_edges) == Counter(
        tuple((expected_edge if r == old_edge else r).items()) for r in old_edges
    )
    assert Counter(tuple(r.items()) for r in new_nodes) == Counter(
        tuple((expected_node if r == old_node else r).items()) for r in old_nodes
    )
    for row in (expected, {**PHOSPHATE, "CHEBI_ID": "CHEBI:17440"}):
        replay, replay_audit = _apply([(307, row)])
        assert replay == [expected]
        assert replay_audit[0]["status"] == ("already_corrected" if row == expected else "corrected")


def test_api_20e_onpg_emits_only_the_reviewed_label(tmp_path, monkeypatch):
    """Run the original physical row through the native emitter and reopen its nodes, edges and audit."""
    (original,) = [(line, row) for line, row in _legacy_rows() if row["pseudo_CURIE"] == ONPG_ASSAY]
    line, raw = original
    assert line == 327 and raw["substrate"] == "o-nitrophenyl-beta-D-galactopyranosid"
    transform, edges, nodes = _run(tmp_path, monkeypatch, [original])
    assert [(node["id"], node["name"]) for node in nodes] == [("CHEBI:90144", ONPG_NAME)]
    (edge,) = edges
    assert (edge["subject"], edge["predicate"], edge["object"]) == ("EC:3.2.1.23", "biolink:has_input", "CHEBI:90144")
    (entry,) = graph_rows(transform.output_dir / correction.AUDIT_FILE)
    assert json.loads(entry["source_row_json"]) == raw
    assert entry["status"] == "corrected"
    verify_producer_audits(transform)
    expected = {**raw, "substrate": ONPG_NAME}
    replay, audit = _apply([(line, expected)])
    assert replay == [expected] and audit[0]["status"] == "already_corrected"
    unrelated = {**raw, "pseudo_CURIE": "kgmicrobe.assay:another_well"}
    assert _apply([(line, unrelated)]) == ([unrelated], [])
    with pytest.raises(ValueError, match="scope changed"):
        _apply([(line, {**raw, "substrate": "unreviewed spelling"})])


def test_full_onpg_policy_changes_one_cell_and_one_node_label(tmp_path, monkeypatch):
    """Compare all real legacy rows and native output columns with the phosphate policy predecessor."""
    originals = _legacy_rows()
    prior_rules = [rule for rule in _policy() if rule["pseudo_CURIE"] != ONPG_ASSAY]
    baseline, prior_audit = _apply(originals, prior_rules)
    corrected, audit = _apply(originals)
    [(old, new)] = [(a, b) for a, b in zip(baseline, corrected, strict=True) if a != b]
    assert old["pseudo_CURIE"] == ONPG_ASSAY and new == {**old, "substrate": ONPG_NAME}
    assert [row for row in audit if row["source_line"] != "327"] == prior_audit
    (new_audit,) = [row for row in audit if row["source_line"] == "327"]
    assert json.loads(new_audit["source_row_json"]) == old
    policy = tmp_path / "prior.tsv"
    policy.write_bytes(
        b"".join(
            line
            for line in correction.POLICY_PATH.read_bytes().splitlines(keepends=True)
            if b"bacdive-api-20e-onpg-label-2148" not in line
        )
    )
    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    after.mkdir()
    _, before_edges, before_nodes = _run(before, monkeypatch, None, policy_path=policy)
    transform, after_edges, after_nodes = _run(after, monkeypatch, None)
    assert before_edges == after_edges
    [(old_node, new_node)] = [(a, b) for a, b in zip(before_nodes, after_nodes, strict=True) if a != b]
    assert old_node["id"] == "CHEBI:90144" and old_node["name"] == old["substrate"]
    assert new_node == {**old_node, "name": ONPG_NAME}
    verify_producer_audits(transform)


@pytest.mark.parametrize("damaged_assay", [None, "", " ", "kgmicrobe.assay:", "kgmicrobe.assay: ", "API_20E_ONPG"])
def test_onpg_source_with_missing_or_malformed_assay_requires_review(damaged_assay):
    """Recognize a damaged assay anchor when all seven other source cells match."""
    ((line, row),) = [pair for pair in _legacy_rows() if pair[1]["pseudo_CURIE"] == ONPG_ASSAY]
    damaged = dict(row)
    if damaged_assay is None:
        del damaged["pseudo_CURIE"]
    else:
        damaged["pseudo_CURIE"] = damaged_assay
    with pytest.raises(ValueError, match="scope changed"):
        _apply([(line, damaged)])


@pytest.mark.parametrize("kind", ["same-label", "withheld-identifier"])
def test_label_only_policy_needs_a_real_name_change_and_preserves_identifiers(tmp_path, kind):
    """A same-ID rule may change only its sourced display name."""
    rule = dict(next(row for row in _policy() if row["pseudo_CURIE"] == ONPG_ASSAY))
    if kind == "same-label":
        rule["corrected_substrate"] = rule["substrate"]
    else:
        rule.update(KEGG_ID="KEGG:C00001", withheld_source_fields="KEGG_ID")
    path = tmp_path / "policy.tsv"
    _write_policy(path, [rule])
    with path.open() as stream, pytest.raises(ValueError, match="Invalid"):
        correction.load_policy(stream)


@pytest.mark.parametrize(
    "field,value",
    [
        ("corrected_chebi_id", "CHEBI:54684"),
        ("corrected_chebi_id", "CHEBI:x"),
        ("corrected_substrate", " "),
        ("corrected_substrate", "phos\tphate"),
        ("withheld_source_fields", "EC_ID"),
        ("evidence_uri", ""),
        ("reason", ""),
        ("pseudo_CURIE", ""),
        ("EC_ID", "not-an-EC"),
    ],
)
def test_malformed_policy_rejected(field, value):
    """Policy metadata cannot turn partial/ambiguous context into a scientific correction."""
    rule = dict(_policy()[0], **{field: value})
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=correction.POLICY_FIELDS, delimiter="\t")
    writer.writeheader()
    writer.writerow(rule)
    text.seek(0)
    with pytest.raises(ValueError, match="Invalid"):
        correction.load_policy(text)


@pytest.mark.parametrize("damage", ["duplicate-rule", "duplicate-header", "short-row", "empty-policy", "extra-header"])
def test_ambiguous_policy_shape_rejected(damage):
    """Dictionary parsing cannot silently discard duplicate or malformed authoritative fields."""
    text = correction.POLICY_PATH.read_text()
    header, *lines = text.splitlines()
    if damage == "duplicate-rule":
        text += lines[0] + "\n"
    elif damage == "duplicate-header":
        text = header + "\tCHEBI_ID\n" + lines[0] + "\tCHEBI:54684\n"
    elif damage == "short-row":
        text = header + "\nshort\n"
    elif damage == "empty-policy":
        text = header + "\n"
    else:
        text = header + "\tunused\n" + lines[0] + "\tvalue\n"
    with pytest.raises(ValueError):
        correction.load_policy(io.StringIO(text))


@pytest.mark.parametrize("damage", ["duplicate-header", "short-row", "extra-cell"])
def test_malformed_source_shape_rejected(damage):
    """Complete-row matching never proceeds after a malformed source header or record."""
    if damage == "duplicate-header":
        text = "EC_ID\tCHEBI_ID\tsubstrate\tCHEBI_ID\n"
    elif damage == "short-row":
        text = "EC_ID\tCHEBI_ID\tsubstrate\nEC:1\tCHEBI:1\n"
    else:
        text = "EC_ID\tCHEBI_ID\tsubstrate\nEC:1\tCHEBI:1\twater\textra\n"
    with pytest.raises(ValueError):
        list(correction._rows(io.StringIO(text)))


def test_actual_run_retains_assay_observations_and_full_audit(tmp_path, monkeypatch):
    """Only the finite EC/substrate assertions change; independent strain observations remain identical."""
    records = json.loads(RECORDS.read_text())
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    _, old_edges, _ = _run(baseline, monkeypatch, [], records)
    transform, new_edges, nodes = _run(candidate, monkeypatch, _originals(), records)
    additions = [row for row in new_edges if row["predicate"] == "biolink:has_input"]
    assert {(row["subject"], row["object"]) for row in additions} == {
        ("EC:3.2.1.20", "CHEBI:91122"),
        ("EC:3.2.1.22", "CHEBI:546840"),
    }
    assert Counter(
        tuple(sorted(row.items())) for row in new_edges if row["predicate"] != "biolink:has_input"
    ) == Counter(tuple(sorted(row.items())) for row in old_edges)
    assert not any(row["object"].startswith(("CAS", "cas:", "KEGG:")) for row in additions)
    assert not any(node["id"] == "CHEBI:54684" for node in nodes)
    audit = list(graph_rows(transform.output_dir / correction.AUDIT_FILE))
    assert len(audit) == 4
    assert [json.loads(row["source_row_json"]) for row in audit] == [row for _, row in _originals()]
    for row in audit:
        assert row["source_sha256"] == hashlib.sha256(Path(row["source_file"]).read_bytes()).hexdigest()
        assert row["policy_sha256"] == hashlib.sha256(Path(row["policy_file"]).read_bytes()).hexdigest()
    assert set(transform.consumed_input_snapshots) == set(producer.BacDiveTransform.REQUIRED_CONSUMED_INPUTS)
    verify_producer_audits(transform)


def test_absent_cohort_still_binds_policy_source_and_header_only_audit(tmp_path, monkeypatch):
    """Removing a reviewed source claim is normal, not a forced historical count or hidden fixture bypass."""
    transform, edges, nodes = _run(tmp_path, monkeypatch, [])
    assert not edges and not nodes
    assert list(graph_rows(transform.output_dir / correction.AUDIT_FILE)) == []
    assert set(transform.consumed_input_snapshots) == set(producer.BacDiveTransform.REQUIRED_CONSUMED_INPUTS)
    verify_producer_audits(transform)


@pytest.mark.parametrize("damage", ["policy", "source", "symlink-retarget"])
def test_changed_prepared_inputs_abort_without_replacing_prior_graph(tmp_path, monkeypatch, damage):
    """The original admission and immutable snapshots remain guards through atomic output publication."""
    output = tmp_path / "transformed/bacdive"
    output.mkdir(parents=True)
    prior = {}
    for name in ("nodes.tsv", "edges.tsv", correction.AUDIT_FILE):
        path = output / name
        path.write_text("previous complete artifact\n")
        prior[path] = path.read_bytes()
    selected_policy = tmp_path / "policy.tsv"
    selected_policy.write_bytes(correction.POLICY_PATH.read_bytes())
    real_prepare = correction.prepare_corrections

    def prepare(transform, legacy):
        """Mutate only temporary fixture inputs after their actual read."""
        _write_source(legacy, _originals())
        if damage == "symlink-retarget":
            original = legacy.with_suffix(".original")
            original.write_bytes(legacy.read_bytes())
            legacy.unlink()
            legacy.symlink_to(original)
        result = real_prepare(transform, legacy, policy_path=selected_policy)
        if damage == "symlink-retarget":
            replacement = legacy.with_suffix(".replacement")
            replacement.write_bytes(legacy.read_bytes())
            legacy.unlink()
            legacy.symlink_to(replacement)
        else:
            target = selected_policy if damage == "policy" else legacy
            target.write_text(target.read_text() + "changed\n")
        return result

    monkeypatch.setattr(producer, "prepare_corrections", prepare)
    with pytest.raises((SourceFinalizationRequired, ValueError, RuntimeError)):
        _run_fixture(tmp_path, monkeypatch, [])
    assert all(path.read_bytes() == content for path, content in prior.items())


@pytest.mark.usefixtures("local_source_schema")
def test_actual_finalization_repeat_and_public_admission_require_original_audit(tmp_path, monkeypatch):
    """A normal real producer with no reviewed cohort still publishes a mandatory consumed/audit contract."""
    transform, _, _ = _run(tmp_path, monkeypatch, [])
    audit = transform.output_dir / correction.AUDIT_FILE
    before = audit.read_bytes()
    report = transform.finalize(fresh_run=True)
    assert (
        report["producer_audit_members"][correction.AUDIT_FILE]
        == transform.producer_audit_snapshots[correction.AUDIT_FILE]
    )
    assert set(report["consumed_inputs"]) == set(producer.BacDiveTransform.REQUIRED_CONSUMED_INPUTS)
    assert transform.finalize() == report
    verify_finalized_source_files([transform.output_node_file, transform.output_edge_file])
    assert audit.read_bytes() == before
    audit.write_bytes(before + b"tampered\n")
    with pytest.raises(SourceFinalizationRequired, match="audit"):
        verify_finalized_source_files([transform.output_node_file, transform.output_edge_file])


@pytest.mark.usefixtures("local_source_schema")
def test_actual_corrected_graph_finalizes_with_native_targets_and_unchanged_audit(tmp_path, monkeypatch):
    """The real finite graph and original audit survive native closure and strict source admission."""
    transform, _, _ = _run(tmp_path, monkeypatch, _originals())
    native = transform.output_base_dir / "ontologies"
    native.mkdir()
    evidence = _evidence()
    chebi_rows = evidence["native_chebi_rows"]
    (native / "chebi_nodes.tsv").write_text(
        "\t".join(chebi_rows["header"])
        + "\n"
        + "".join(entry["original_line"] for entry in chebi_rows["selected_rows"])
    )
    (native / "ec_nodes.tsv").write_text(
        "id\tcategory\tname\tprovided_by\n"
        "EC:3.2.1.20\tbiolink:MolecularActivity|biolink:Protein\talpha-glucosidase\tinfores:ec\n"
        "EC:3.2.1.22\tbiolink:MolecularActivity|biolink:Protein\talpha-galactosidase\tinfores:ec\n"
    )
    (transform.input_base_dir / "chebi.json").write_text(
        json.dumps(
            {
                "graphs": [
                    {
                        "nodes": [
                            entry["node"] for entry in evidence["raw_selected_nodes_or_exact_identifier_references"]
                        ]
                    }
                ]
            }
        )
    )
    before = (transform.output_dir / correction.AUDIT_FILE).read_bytes()
    report = transform.finalize(fresh_run=True)
    assert (transform.output_dir / correction.AUDIT_FILE).read_bytes() == before
    assert len(list(graph_rows(transform.output_edge_file))) == 2
    assert (
        report["producer_audit_members"][correction.AUDIT_FILE]
        == transform.producer_audit_snapshots[correction.AUDIT_FILE]
    )
    verify_finalized_source_files([transform.output_node_file, transform.output_edge_file])
