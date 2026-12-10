"""Distinct source spellings, encoded delimiters and noncanonical identifiers for KG #2002."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from kg_microbe.transform_utils.bacdive import material_namespace as namespace
from kg_microbe.transform_utils.bacdive import material_occurrences as material


def test_ordinary_readback_adds_only_the_requested_source_iri(tmp_path, monkeypatch):
    """Exercise the ordinary command with the same source key under both report modes."""
    from kg_microbe import bacdive_material_review
    from kg_microbe.run import main

    path = tmp_path / "archive"
    path.touch()
    record = {"source_key": material.SOURCE_KEY, "native_chemical_id": material.TARGET}
    monkeypatch.setattr(bacdive_material_review, "inspect_materials", lambda *args: {"materials": [dict(record)]})
    args = [
        "inspect-bacdive-materials",
        "--kg-input",
        str(tmp_path),
        "--inventory",
        str(tmp_path),
        "--mim-input",
        str(tmp_path),
        "--archive",
        str(path),
    ]
    ordinary = CliRunner().invoke(main, args)
    selected = CliRunner().invoke(main, args + ["--source-iris"])
    assert ordinary.exit_code == selected.exit_code == 0
    assert json.loads(ordinary.output)["materials"] == [record]
    assert json.loads(selected.output)["materials"] == [{**record, "source_iri": namespace.expand(material.SOURCE_KEY)}]


@pytest.mark.parametrize(
    ("label", "local"),
    [
        ("(-)-quinic acid", "%28-%29-quinic%20acid"),
        ("Salicin", "Salicin"),
        ("salicin", "salicin"),
        ("é", "%C3%A9"),
        ("e\u0301", "e%CC%81"),
        (" +/%#? ", "%20%2B%2F%25%23%3F%20"),
        ("%2F", "%252F"),
    ],
)
def test_exact_source_label(label, local):
    """Encode precisely once and recover every source character."""
    key = namespace.source_key(label)
    assert key == namespace.PREFIX + ":" + local
    iri = namespace.expand(key)
    assert iri == namespace.BASE + local
    assert namespace.contract(iri) == key
    assert namespace.decode_key(key) == label


@pytest.mark.parametrize("local", ["", "%", "%FF", "%c3%a9", "%61", "%C0%AF", "é", "a+b", "a/b", "#alias"])
def test_reject_noncanonical_identifiers(local):
    """Do not silently replace malformed or noncanonical input."""
    with pytest.raises(ValueError):
        namespace.expand(namespace.PREFIX + ":" + local)
    with pytest.raises(ValueError):
        namespace.contract(namespace.BASE + local)


def test_provenance_binding_and_prefix_registration():
    """Keep the vocabulary namespace separate from record accessions and resolved chemical endpoints."""
    registered = Path(__file__).parents[1] / "kg_microbe" / "transform_utils" / "prefixmap.json"
    assert json.loads(registered.read_bytes())[namespace.PREFIX] == namespace.BASE
    with pytest.raises(ValueError):
        namespace.expand("bacdive:123")
    with pytest.raises(ValueError):
        namespace.contract("https://bacdive.dsmz.de/strain/123")
    with pytest.raises(ValueError):
        material.Material("salicin", "CHEBI:17814", namespace.source_key("Salicin"))
    previous = material.writer_report([], material.QUINIC)
    report = material.writer_report([], material.QUINIC, include_source_iri=True)
    assert report["source_iri"] == namespace.expand(material.SOURCE_KEY)
    assert report["native_chemical_id"] == "CHEBI:17521"
    assert {key: value for key, value in report.items() if key != "source_iri"} == previous
