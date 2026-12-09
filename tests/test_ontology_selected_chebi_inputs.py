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
