"""Check opt-in physical archive identity and preservation of the first-write guards for KG #2091."""

import json
import os
import tarfile

import pytest

from kg_microbe.merge_utils.artifact_manifest import file_identity, write_graph_archive


def test_reproducible_archive_uses_one_epoch_and_discards_staging_metadata(tmp_path, monkeypatch):
    """Different basenames, order, timestamps and permissions preserve the complete archive bytes."""
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "0")
    a, b = tmp_path / "a.tsv", tmp_path / "b.tsv"
    for path in (a, b):
        path.write_text(f"id\n{path.stem}\n")
    expected = {path.name: file_identity(path) for path in (a, b)}
    provenance = {"source_commit": "fixture", "generated_at": "retained-source-value"}
    first, second = tmp_path / "first.gz", tmp_path / "second.gz"
    write_graph_archive(first, [b, a], provenance, expected_members=expected)
    for path in (a, b):
        os.utime(path, (1000, 1000))
        path.chmod(0o600)
    write_graph_archive(second, [a, b], provenance, expected_members=expected)
    assert first.read_bytes() == second.read_bytes()
    assert first.read_bytes()[3:8] == bytes(5)  # No original filename and UTC epoch zero.
    with tarfile.open(second, "r:gz") as archive:
        assert archive.getnames() == ["a.tsv", "b.tsv", "manifest.json"]
        for member in archive.getmembers():
            assert (member.mtime, member.mode, member.uid, member.gid, member.uname, member.gname) == (
                0,
                0o644,
                0,
                0,
                "",
                "",
            )
        assert json.load(archive.extractfile("manifest.json")) == {
            "manifest_version": 1,
            "members": expected,
            "provenance": provenance,
        }
    a.write_text("id\nchanged\n")
    with pytest.raises(ValueError, match="mutation"):
        write_graph_archive(second, [a, b], provenance, expected_members=expected)
    assert second.read_bytes() == first.read_bytes()


@pytest.mark.parametrize("invalid", ["", " 1", "1.2", "-1", "01", "１２", "4294967296"])
def test_invalid_gzip_epoch_preserves_archive(tmp_path, monkeypatch, invalid):
    """Refuse invalid or unrepresentable gzip time before touching existing output."""
    target = tmp_path / "graph.tar.gz"
    target.write_bytes(b"retained")
    monkeypatch.setenv("SOURCE_DATE_EPOCH", invalid)
    with pytest.raises(ValueError, match="SOURCE_DATE_EPOCH"):
        write_graph_archive(target, ())
    assert target.read_bytes() == b"retained"
