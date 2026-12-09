"""Verify the actual category database and OWL used by the registered ChEBI producer."""

import gzip
import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from kg_microbe.transform_utils import constants
from kg_microbe.transform_utils.ontologies import chebi_input
from kg_microbe.utils import ontology_utils as ontology
from kg_microbe.utils.source_finalization import SourceFinalizationRequired, graph_rows
from tests.db_helpers import hold_semsql_toolchain
from tests.test_chebi_db_build import OWL_VERSION_IRI, _make_db
from tests.test_merge_source_freshness import prepare_source


@pytest.mark.parametrize("archive", [False, True])
def test_ordinary_category_uses_selected_authority_and_persists_both_files(tmp_path, monkeypatch, archive):
    """A conflicting checkout and plain copy cannot replace the selected release or row category."""
    transform = prepare_source(tmp_path, "ontologies", prefix="chebi_", marker=False)
    hold_semsql_toolchain(monkeypatch)
    raw = Path(transform.input_base_dir)
    decoy = tmp_path / "other-checkout" / "data" / "raw"
    decoy.mkdir(parents=True)
    monkeypatch.setattr(constants, "CHEBI_SOURCE", decoy / "chebi.owl")
    monkeypatch.setattr(ontology, "_CHEBI_DB_MIN_SIZE", 1)
    monkeypatch.setenv("KG_SEMSQL_BUILD", "off")
    monkeypatch.setenv("KG_CHEBI_VERSION_CHECK", "strict")
    (decoy / "chebi.owl").write_text(OWL_VERSION_IRI.format(v=50))
    _make_db(decoy, "50")
    db = Path(_make_db(raw, "249"))
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO entailed_edge VALUES ('CHEBI:900', 'rdfs:subClassOf', 'CHEBI:50906')")
    owl = raw / "chebi.owl"
    owl.write_text(OWL_VERSION_IRI.format(v=1 if archive else 249))
    if archive:
        owl = raw / "chebi.owl.gz"
        owl.write_bytes(gzip.compress(OWL_VERSION_IRI.format(v=249).encode()))
    nodes = transform.output_dir / "chebi_nodes.tsv"
    with nodes.open("a") as stream:
        stream.write("CHEBI:900\tbiolink:ChemicalEntity\tselected role\tinfores:test\n")
    transform._fix_node_categories(nodes, "chebi")
    (row,) = (item for item in graph_rows(nodes) if item["id"] == "CHEBI:900")
    assert row["category"] == constants.ROLE_CATEGORY
    result = transform.finalize(file_prefix="chebi_", fresh_run=True)
    marker = transform.output_dir / "chebi_source_finalization.json"
    assert json.loads(marker.read_bytes()) == result
    for role, path in ((chebi_input.DB_ROLE, db), (chebi_input.OWL_ROLE, owl)):
        assert result["consumed_inputs"][role] == {
            "path": str(path.resolve()),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    revised = dict(
        result,
        consumed_inputs={
            k: v for k, v in result["consumed_inputs"].items() if k not in (chebi_input.DB_ROLE, chebi_input.OWL_ROLE)
        },
    )
    with pytest.raises(SourceFinalizationRequired, match="ChEBI category input"):
        type(transform).verify_recorded_native_inputs(revised, marker)
    with pytest.raises(SourceFinalizationRequired, match="ChEBI category input"):
        chebi_input.verify_bindings(decoy, result["consumed_inputs"], transform.output_dir, result["members"])
    sidecar = Path(str(db) + "-wal")
    sidecar.write_bytes(b"a pending transaction")
    with pytest.raises(SourceFinalizationRequired, match="SQLite sidecar"):
        type(transform).verify_recorded_native_inputs(result, marker)


def test_strict_selected_release_mismatch_is_fatal(tmp_path, monkeypatch):
    """Aligned checkout defaults cannot satisfy a different selected raw directory."""
    transform = prepare_source(tmp_path, "ontologies", prefix="chebi_", marker=False)
    raw = Path(transform.input_base_dir)
    hold_semsql_toolchain(monkeypatch)
    monkeypatch.setattr(ontology, "_CHEBI_DB_MIN_SIZE", 1)
    monkeypatch.setenv("KG_SEMSQL_BUILD", "off")
    monkeypatch.setenv("KG_CHEBI_VERSION_CHECK", "strict")
    default_owl = tmp_path / "chebi.owl"
    default_owl.write_text(OWL_VERSION_IRI.format(v=249))
    monkeypatch.setattr(constants, "CHEBI_SOURCE", default_owl)
    _make_db(tmp_path, "249")
    _make_db(raw, "249")
    (raw / "chebi.owl.gz").write_bytes(gzip.compress(OWL_VERSION_IRI.format(v=250).encode()))
    with pytest.raises(ontology.OntologyVersionMismatchError, match="chebi.owl=250 vs chebi.db=249"):
        with chebi_input.selected_adapter(transform):
            pytest.fail("Selected source mismatch yielded a category adapter")
    assert chebi_input.DB_ROLE not in transform.consumed_input_snapshots


@pytest.mark.parametrize(
    "source,change",
    [
        ("chebi", None),
        ("ontologies", None),
        ("chebi", "replace_owl"),
        ("ontologies", "prefer_archive"),
        ("chebi", "replace_after_lookup"),
        ("chebi", "switch_raw_after_lookup"),
    ],
)
def test_cold_registered_dispatch_converts_selected_plain_owl(tmp_path, monkeypatch, source, change):
    """Run both ordinary selectors and refuse a ChEBI refresh between graph and category reads."""
    from kg_microbe.transform import _run_one
    from kg_microbe.transform_utils.ontologies import ontologies_transform as module

    raw = tmp_path / "raw"
    raw.mkdir()
    owl = raw / "chebi.owl"
    selected_bytes = b"""<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
      xmlns:owl="http://www.w3.org/2002/07/owl#" xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#">
      <owl:Ontology rdf:about="http://purl.obolibrary.org/obo/chebi.owl">
        <owl:versionIRI rdf:resource="http://purl.obolibrary.org/obo/chebi/249/chebi.owl"/>
      </owl:Ontology>
      <owl:Class rdf:about="http://purl.obolibrary.org/obo/CHEBI_24432">
        <rdfs:label>biological role</rdfs:label>
        <rdfs:subClassOf rdf:resource="http://purl.obolibrary.org/obo/CHEBI_50906"/>
      </owl:Class>
      <owl:Class rdf:about="http://purl.obolibrary.org/obo/CHEBI_50906">
        <rdfs:label>role</rdfs:label>
      </owl:Class>
    </rdf:RDF>"""
    owl.write_bytes(selected_bytes)
    db = _make_db(raw, "249")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO entailed_edge VALUES ('CHEBI:24432', 'rdfs:subClassOf', 'CHEBI:50906')")
    hold_semsql_toolchain(monkeypatch)
    monkeypatch.setattr(ontology, "_CHEBI_DB_MIN_SIZE", 1)
    monkeypatch.setattr(module, "ONTOLOGIES_MAP", {"chebi": "chebi.owl.gz"})

    def convert(directory, name):
        """Stand in for external ROBOT on a cold OWL-to-JSON conversion."""
        assert name == "chebi" and (Path(directory) / "chebi.owl").read_bytes() == selected_bytes
        graph = {
            "id": "http://purl.obolibrary.org/obo/chebi.owl",
            "nodes": [
                {"id": "http://purl.obolibrary.org/obo/CHEBI_50906", "type": "CLASS", "lbl": "role"},
                {"id": "http://purl.obolibrary.org/obo/CHEBI_24432", "type": "CLASS", "lbl": "biological role"},
            ],
            "edges": [
                {
                    "sub": "http://purl.obolibrary.org/obo/CHEBI_24432",
                    "pred": "is_a",
                    "obj": "http://purl.obolibrary.org/obo/CHEBI_50906",
                }
            ],
        }
        (raw / "chebi.json").write_text(json.dumps({"graphs": [graph]}))
        if change in {"replace_owl", "prefer_archive"}:
            replacement = selected_bytes.replace(b"/249/", b"/250/")
            if change == "replace_owl":
                owl.write_bytes(replacement)
            else:
                (raw / "chebi.owl.gz").write_bytes(gzip.compress(replacement))
            with sqlite3.connect(db) as conn:
                conn.execute("UPDATE statements SET value='250' WHERE predicate='owl:versionInfo'")

    monkeypatch.setattr(module, "convert_to_json", convert)
    if change in {"replace_after_lookup", "switch_raw_after_lookup"}:
        finalize = module.OntologiesTransform.finalize

        def replace_then_finalize(transform, **kwargs):
            """Change the selected source after category lookup and before publication."""
            assert chebi_input.DB_ROLE in transform.consumed_input_snapshots
            if change == "replace_after_lookup":
                replacement = raw / "other.owl"
                replacement.write_bytes(selected_bytes)
                replacement.replace(owl)
            else:
                alias = tmp_path / "other-raw"
                alias.symlink_to(raw, target_is_directory=True)
                transform.input_base_dir = alias
            return finalize(transform, **kwargs)

        monkeypatch.setattr(module.OntologiesTransform, "finalize", replace_then_finalize)
    directory = tmp_path / "transformed/ontologies"
    name = "chebi_source_finalization.json" if source == "chebi" else "source_finalization.json"
    if change:
        with pytest.raises(SourceFinalizationRequired, match="Merge admitted (file|input resolution) changed"):
            _run_one(source, raw, tmp_path / "transformed", False)
        assert not (directory / name).exists()
        return
    _run_one(source, raw, tmp_path / "transformed", False)
    receipt = json.loads((directory / name).read_bytes())
    assert receipt["consumed_inputs"][chebi_input.OWL_ROLE]["path"] == str(owl.resolve())
    assert receipt["consumed_inputs"][chebi_input.DB_ROLE]["path"] == str((raw / "chebi.db").resolve())
    roles = {row["id"]: row["category"] for row in graph_rows(directory / "chebi_nodes.tsv")}
    assert roles == {"CHEBI:24432": constants.ROLE_CATEGORY, "CHEBI:50906": constants.ROLE_CATEGORY}
