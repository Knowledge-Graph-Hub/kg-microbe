"""Exercise the ordinary parser snapshot on APFS and on the portable stream-copy path."""

import ctypes
import errno
import hashlib
import io
import os
import sqlite3
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kg_microbe.utils import source_finalization as source
from tests.test_consumed_inputs import ROLE, _producer


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin fclonefileat")
def test_real_clone_is_independent_and_sqlite_reads_private_path(tmp_path, monkeypatch):
    """Exercise actual Darwin cloning and the native SQLite file-path reader, including its final receipt."""
    transform = _producer(tmp_path)
    path = tmp_path / "small.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE reference (material TEXT)")
        connection.execute("INSERT INTO reference VALUES ('test')")
    original = path.read_bytes()
    real_clone = source._clone_parser_file
    observed = []

    def observe(*args):
        """Record whether the native snapshot helper completed a clone."""
        cloned = real_clone(*args)
        observed.append(cloned)
        return cloned

    monkeypatch.setattr(source, "_clone_parser_file", observe)
    with source.snapshot_consumed_input(transform, ROLE, path, binary=True) as stream:
        if observed == [False]:
            pytest.skip("the selected temporary volume does not support native file clones")
        assert observed == [True]
        selected = Path(stream.name)
        assert selected.is_relative_to(transform.output_dir)
        assert not selected.samefile(path)
        assert selected.stat().st_nlink == 1 and stat.S_IMODE(selected.stat().st_mode) == 0o400
        assert stat.S_IMODE(selected.parent.stat().st_mode) == 0o700
        assert stream.read() == original and selected.read_bytes() == original
        with pytest.raises(io.UnsupportedOperation):
            stream.write(b"invalid")
        with sqlite3.connect(selected.as_uri() + "?mode=ro&immutable=1", uri=True) as connection:
            assert connection.execute("SELECT material FROM reference").fetchall() == [("test",)]
    assert not selected.exists() and path.read_bytes() == original
    assert transform.consumed_input_snapshots[ROLE] == {
        "path": str(path),
        "sha256": hashlib.sha256(original).hexdigest(),
    }
    transform.verify_consumed_inputs()


def test_stream_fallback_keeps_untranslated_text_and_refuses_insufficient_space(tmp_path, monkeypatch):
    """Portable copies preserve the path contract and refuse a known insufficient destination before writing."""
    transform = _producer(tmp_path)
    path = tmp_path / "input.tsv"
    path.write_bytes(b"original\r\n")
    monkeypatch.setattr(source, "_clone_parser_file", lambda *_: False)
    with transform.consume_input(ROLE, path) as stream:
        assert stream.read() == "original\r\n"
        assert Path(stream.name).read_bytes() == path.read_bytes()
        assert not Path(stream.name).samefile(path)
    usage = source.shutil.disk_usage(tmp_path)
    monkeypatch.setattr(source.shutil, "disk_usage", lambda _: usage._replace(free=0))
    with pytest.raises(OSError) as error, transform.consume_input(ROLE, path):
        pytest.fail("insufficient space must refuse before opening a parser")
    assert error.value.errno == errno.ENOSPC
    with pytest.raises(source.SourceFinalizationRequired, match="read failed"):
        transform.verify_consumed_inputs()
    assert not (transform.output_dir / source.FINALIZATION_FILE).exists()


@pytest.mark.parametrize("change", ["original", "private", "private-name", "source-symlink"])
def test_capture_detects_substitution_and_poisons_finalization(tmp_path, change):
    """A parser error or change to either physical file cannot leave a certifiable generation."""
    transform = _producer(tmp_path)
    original = tmp_path / "original"
    original.write_bytes(b"selected\n")
    locator = tmp_path / "input"
    locator.symlink_to(original)
    with pytest.raises(source.SourceFinalizationRequired, match="changed or missing"):
        with transform.consume_input(ROLE, locator) as reader:
            private = Path(reader.name)
            if change == "original":
                original.write_bytes(b"new input")
                assert reader.read() == "selected\n"
            elif change == "private":
                private.chmod(0o600)
                private.write_bytes(b"different")
                assert original.read_bytes() == b"selected\n"
            elif change == "private-name":
                private.unlink()
                private.symlink_to(original)
            else:
                alternate = tmp_path / "alternate"
                alternate.write_bytes(original.read_bytes())
                locator.unlink()
                locator.symlink_to(alternate)
    with pytest.raises(source.SourceFinalizationRequired, match="read failed"):
        transform.verify_consumed_inputs()
    assert not (transform.output_dir / source.FINALIZATION_FILE).exists()
    assert not list(transform.output_dir.glob(".consumed-*"))


def test_refuses_a_hardlinked_clone_before_changing_its_mode(tmp_path, monkeypatch):
    """Accept only an independent clone inode, including when a primitive reports success."""
    transform = _producer(tmp_path)
    path = tmp_path / "source"
    path.write_bytes(b"input")
    original_mode = path.stat().st_mode

    def wrong_inode(_, directory, name):
        """Return a hard link to exercise refusal of a shared source inode."""
        os.link(path, name, dst_dir_fd=directory)
        return True

    monkeypatch.setattr(source, "_clone_parser_file", wrong_inode)
    with pytest.raises(source.SourceFinalizationRequired, match="independent private inode"):
        with transform.consume_input(ROLE, path):
            pytest.fail("a hardlink must never become a parser snapshot")
    assert path.stat().st_nlink == 1 and path.stat().st_mode == original_mode


@pytest.mark.parametrize("kernel_error", [errno.EXDEV, errno.ENOTSUP, errno.EIO])
def test_kernel_refusal_uses_copy_only_for_unsupported_clone(tmp_path, monkeypatch, kernel_error):
    """Continue from a filesystem clone limitation while leaving actual I/O failures visible to the producer."""
    transform = _producer(tmp_path)
    path = tmp_path / "source"
    path.write_text("original")

    def native(*_):
        """Report the selected kernel error as a failed native clone."""
        ctypes.set_errno(kernel_error)
        return -1

    monkeypatch.setattr(source.sys, "platform", "darwin")
    monkeypatch.setattr(ctypes, "CDLL", lambda *_, **__: SimpleNamespace(fclonefileat=native))
    if kernel_error == errno.EIO:
        with pytest.raises(OSError) as error, transform.consume_input(ROLE, path):
            pytest.fail("native device errors require a failed capture")
        assert error.value.errno == kernel_error
        with pytest.raises(source.SourceFinalizationRequired, match="read failed"):
            transform.verify_consumed_inputs()
    else:
        with transform.consume_input(ROLE, path) as reader:
            assert reader.read() == "original"
            assert not Path(reader.name).samefile(path)
        transform.verify_consumed_inputs()
