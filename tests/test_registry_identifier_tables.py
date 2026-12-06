"""Check strict, identifier-only reconstruction and publication of the reviewed registry tables."""

import zipfile
from types import SimpleNamespace

import pytest

from kg_microbe import registry_identifier_tables as registry


def test_projection_discloses_only_identity_and_disposition_fields(tmp_path, monkeypatch):
    """A supported and a withheld row with the same triple retain their independent dispositions."""
    key, stable = "MIM:0000001", "MIM.ingredient:0000001"
    annotation = "example-free-text-that-must-not-be-exported"
    records = {key: {"path": "one.yaml", "sha256": "1" * 64, "mapping_status": "MAPPED", "label": annotation}}
    decision = {
        "subject_id": key,
        "predicate_id": "skos:exactMatch",
        "object_id": "CHEBI:1234",
        "row_sha256": "2" * 64,
        "owner_record_sha256": "1" * 64,
        "review_evidence": annotation,
    }
    decisions = [
        dict(decision, disposition=disposition, source_position=position)
        for position, disposition in enumerate(("SUPPORTED", "WITHHOLD"), 1)
    ]
    review = SimpleNamespace(disposition_rows=decisions, manifest_sha256="3" * 64, manifest={"files": {}})
    receipt = {
        "native_micro_declarations": {},
        "native_authority": {},
        "source_commit": "4" * 40,
        "supported": 1,
        "withheld": 1,
    }
    monkeypatch.setattr(registry, "load_registry_release", lambda _: (review, records, receipt, {}))
    monkeypatch.setattr(
        registry, "RegistryGraph", lambda *args: SimpleNamespace(edges={(stable, "skos:exactMatch", "CHEBI:1234"): {}})
    )
    migration = tmp_path / "migration.tsv"
    migration.write_bytes(b"old_subject_id\tnew_subject_id\towner_record\nMIM:old\tMIM:0000001\tone.yaml\n")
    monkeypatch.setattr(registry, "MIGRATION_SHA256", registry.sha(migration.read_bytes()))
    members = registry.archive_members(tmp_path / "selection.json", migration)
    assert all(annotation.encode() not in raw for raw in members.values())
    assert len(members["external-mappings.tsv"].splitlines()) == 2
    assert b"WITHHOLD\tevidence_only" in members["mapping-decisions.tsv"]


def test_migration_reads_exact_rows_and_preserves_identifiers(monkeypatch):
    """Share the owner registry while refusing an ambiguous or reassigned legacy key."""
    rows = b"old_subject_id\tnew_subject_id\towner_record\nMIM:old\tMIM:0000001\towner.yaml\n"
    monkeypatch.setattr(registry, "MIGRATION_SHA256", registry.sha(rows))
    owners = {"MIM:0000001": {"path": "owner.yaml"}}
    assert registry.migrations(rows, owners).splitlines()[1] == b"MIM:old\tMIM:0000001\tMIM.ingredient:0000001"
    with pytest.raises(ValueError, match="migration table"):
        registry.migrations(rows + b"\n", owners)
    with pytest.raises(ValueError, match="unambiguous"):
        registry.migrations(rows, {"MIM:0000002": {"path": "owner.yaml"}})
    with pytest.raises(ValueError, match="Incomplete"):
        registry.migrations(rows, {**owners, "MIM:0000002": {"path": "other.yaml"}})


def test_reproducible_closed_archive(tmp_path):
    """An alternate archive name produces identical bytes and no existing destination can be replaced."""
    members = {"identifiers.tsv": b"id\nMIM:0000001\n", "manifest.json": b"{}\n"}
    first, other = tmp_path / "first.zip", tmp_path / "second.zip"
    registry.publish(first, members)
    registry.publish(other, members)
    assert first.read_bytes() == other.read_bytes()
    with pytest.raises(FileExistsError):
        registry.publish(first, members)
    registry.verify_archive(first, members)
    with pytest.raises(ValueError, match="differs"):
        registry.verify_archive(first, {**members, "manifest.json": b"[]\n"})
    with zipfile.ZipFile(other, "a") as package:
        package.writestr("free-text.tsv", b"unadmitted content")
    with pytest.raises(ValueError, match="members"):
        registry.verify_archive(other, members)
