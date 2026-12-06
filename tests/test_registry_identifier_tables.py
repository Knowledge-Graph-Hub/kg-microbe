"""Check strict, identifier-only reconstruction and publication of the reviewed registry tables."""

import zipfile
from contextlib import contextmanager
from hashlib import sha256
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
    assert sha256(first.read_bytes()).hexdigest() == "50807a6c30a25af9ab91e6c3c97cb2f5e06c0c25d16d2ab4614f6503ad0887fc"
    with pytest.raises(FileExistsError):
        registry.publish(first, members)
    registry.verify_archive(first, members)
    with pytest.raises(ValueError, match="differs"):
        registry.verify_archive(first, {**members, "manifest.json": b"[]\n"})
    with zipfile.ZipFile(other, "a") as package:
        package.writestr("free-text.tsv", b"unadmitted content")
    with pytest.raises(ValueError, match="members"):
        registry.verify_archive(other, members)


def test_archive_keeps_published_creator_and_closes_file_before_verification(tmp_path, monkeypatch):
    """Windows and Unix ZIP defaults must yield the same bytes with the writer closed before reopening."""
    members = {"ids.tsv": b"id\nMIM:0000001\n"}
    original = tmp_path / "original.zip"
    registry.publish(original, members)
    real_init = zipfile.ZipInfo.__init__
    real_temp = registry.tempfile.NamedTemporaryFile
    real_verify = registry.verify_archive
    writers = []

    def windows_creator(entry, *args, **kwargs):
        """Model the Windows creator default in CPython ZipInfo."""
        real_init(entry, *args, **kwargs)
        entry.create_system = 0

    def track_writer(*args, **kwargs):
        """Retain the staged writer so its closed state is observable."""
        writer = real_temp(*args, **kwargs)
        writers.append(writer)
        return writer

    def verify_closed(path, expected):
        """Require a closed writer before reopening the archive on disk."""
        assert len(writers) == 1 and writers[0].closed
        real_verify(path, expected)

    monkeypatch.setattr(zipfile.ZipInfo, "__init__", windows_creator)
    monkeypatch.setattr(registry.tempfile, "NamedTemporaryFile", track_writer)
    monkeypatch.setattr(registry, "verify_archive", verify_closed)
    second = tmp_path / "second.zip"
    registry.publish(second, members)
    assert second.read_bytes() == original.read_bytes()
    with zipfile.ZipFile(second) as package:
        assert package.getinfo("ids.tsv").create_system == 3


def test_verify_rejects_path_replacement_after_read(tmp_path, monkeypatch):
    """Even replacement by a separately created byte-identical file must invalidate the open-file observation."""
    members = {"ids.tsv": b"id\nMIM:0000001\n"}
    archive, replacement = tmp_path / "selected.zip", tmp_path / "replacement.zip"
    registry.publish(archive, members)
    registry.publish(replacement, members)
    original_open = registry._regular_open

    @contextmanager
    def replace_after_read(path):
        """Swap the selected file after the ZIP stream closes and before the final path check."""
        with original_open(path) as stream:
            yield stream
        replacement.replace(path)

    monkeypatch.setattr(registry, "_regular_open", replace_after_read)
    with pytest.raises(ValueError, match="replaced during verification"):
        registry.verify_archive(archive, members)


def test_verify_allows_different_stable_path_and_handle_timestamps(tmp_path, monkeypatch):
    """Model Windows path and handle observations that agree on the file but differ on a timestamp."""
    members = {"ids.tsv": b"id\nMIM:0000001\n"}
    archive = tmp_path / "selected.zip"
    registry.publish(archive, members)
    original_fstat = registry.os.fstat

    def handle_stat(fd):
        """Return a consistent timestamp offset only for handle metadata."""
        actual = original_fstat(fd)
        return SimpleNamespace(
            st_mode=actual.st_mode,
            st_dev=actual.st_dev,
            st_ino=actual.st_ino,
            st_size=actual.st_size,
            st_mtime_ns=actual.st_mtime_ns + 1,
            st_ctime_ns=actual.st_ctime_ns,
        )

    monkeypatch.setattr(registry.os, "fstat", handle_stat)
    registry.verify_archive(archive, members)
