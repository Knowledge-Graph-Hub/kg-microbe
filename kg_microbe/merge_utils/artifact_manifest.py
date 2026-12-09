"""Portable manifests for the exact first-write KGX TSV bytes shipped by a merge."""

import gzip
import hashlib
import io
import json
import os
import re
import sys
import tarfile
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Dict, Iterable, Optional

import yaml

from kg_microbe.merge_utils.progress import merge_phase
from kg_microbe.merge_utils.stats_provenance import git_commit, source_markers
from kg_microbe.utils.atomic_io import atomic_write
from kg_microbe.utils.transform_fingerprint import schema_fingerprint

MANIFEST_MEMBER = "manifest.json"


class _CountedReader:
    """Hash/count a TSV as tarfile reads it, so the manifest describes archived bytes."""

    def __init__(self, handle: BinaryIO, progress=None):
        """Wrap a binary stream without buffering the graph in memory."""
        self.handle = handle
        self.digest = hashlib.sha256()
        self.size = 0
        self.lines = 0
        self.tail = b""
        self.progress = progress

    def read(self, size: int = -1) -> bytes:
        """Consume bytes and count physical KGX TSV lines (fields are newline-sanitized)."""
        chunk = self.handle.read(size)
        self.digest.update(chunk)
        self.size += len(chunk)
        self.lines += chunk.count(b"\n")
        if chunk:
            self.tail = chunk[-1:]
        if self.progress is not None:
            self.progress.advance(len(chunk))
        return chunk

    def summary(self) -> Dict:
        """Return byte identity and header-excluding row count, including an unterminated row."""
        return {
            "sha256": self.digest.hexdigest(),
            "bytes": self.size,
            "rows": max(0, self.lines + int(bool(self.tail) and self.tail != b"\n") - 1),
        }


def build_provenance(config_file: Path, repo_root: Path, ignore: Iterable[Path] = ()) -> Dict:
    """Record config identity and repository inputs without depending on external stats."""
    payload = config_file.read_bytes()
    config = yaml.safe_load(payload) or {}
    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "commit": git_commit(repo_root, ignore=ignore),
        "python": sys.version.split()[0],
        "merge_config": {"name": config_file.name, "sha256": hashlib.sha256(payload).hexdigest()},
        # These identify repository inputs, not a claim that every configured
        # source participated in a --source-limited merge or had a fresh marker.
        "configured_source_markers": source_markers(config, repo_root),
        "repository_schema": schema_fingerprint(repo_root),
    }


def _manifest(members: Dict, provenance: Optional[Dict]) -> Dict:
    """Use member-relative names; neither the archive nor this JSON hashes itself."""
    return {"manifest_version": 1, "members": members, "provenance": provenance or {}}


def file_identity(path: Path) -> Dict:
    """Stream a first-write identity before diagnostics can access a serialized graph."""
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Graph member must be a regular file: {path}")
    with path.open("rb") as handle:
        reader = _CountedReader(handle)
        while reader.read(1024 * 1024):
            pass
    return reader.summary()


def _verify_unchanged(members: Dict, expected_members: Optional[Dict]) -> None:
    """Treat any post-serialization graph edit as a required publication failure."""
    for name, expected in (expected_members or {}).items():
        if members.get(name) != expected:
            raise ValueError(f"Post-serialization graph mutation detected: {name}; fix the upstream transform")


def _archive_epoch() -> Optional[int]:
    """Read an optional UTC build timestamp representable by the gzip header."""
    value = os.environ.get("SOURCE_DATE_EPOCH")
    if value is None:
        return None
    if not re.fullmatch(r"0|[1-9][0-9]{0,9}", value) or int(value) > 0xFFFFFFFF:
        raise ValueError("SOURCE_DATE_EPOCH must be a decimal UTC timestamp from 0 through 4294967295 for gzip")
    return int(value)


def write_graph_archive(
    archive: Path, files: Iterable[Path], provenance: Optional[Dict] = None, *, expected_members: Optional[Dict] = None
) -> None:
    """Atomically ship TSVs and their byte-accurate manifest; retain the old archive on failure."""
    epoch = _archive_epoch()
    members = {}
    with atomic_write(archive, "wb") as output:
        with ExitStack() as stack:
            if epoch is None:
                tar = stack.enter_context(tarfile.open(fileobj=output, mode="w:gz"))
            else:
                compressed = stack.enter_context(
                    gzip.GzipFile(filename="", mode="wb", fileobj=output, mtime=epoch, compresslevel=9)
                )
                tar = stack.enter_context(tarfile.open(fileobj=compressed, mode="w"))
                files = sorted(files, key=lambda path: path.name)
            for path in files:
                if path.name == MANIFEST_MEMBER or path.name in members:
                    raise ValueError(f"Duplicate or reserved archive member: {path.name}")
                with (
                    path.open("rb") as handle,
                    merge_phase(f"archive-member-{path.name}", interval=64 * 1024 * 1024, unit="bytes") as progress,
                ):
                    reader = _CountedReader(handle, progress)
                    info = tar.gettarinfo(str(path), arcname=path.name)
                    if not info.isfile():
                        raise ValueError(f"Graph member must be a regular file: {path}")
                    if epoch is not None:
                        info.mtime = epoch
                        info.mode = 0o644
                        info.uid = info.gid = 0
                        info.uname = info.gname = ""
                    tar.addfile(info, reader)
                    members[path.name] = reader.summary()
            _verify_unchanged(members, expected_members)
            payload = (json.dumps(_manifest(members, provenance), indent=2, sort_keys=True) + "\n").encode("utf-8")
            info = tarfile.TarInfo(MANIFEST_MEMBER)
            info.size = len(payload)
            if epoch is not None:
                info.mtime = epoch
            tar.addfile(info, io.BytesIO(payload))


def write_loose_manifest(
    destination: Path,
    files: Iterable[Path],
    provenance: Optional[Dict] = None,
    *,
    expected_members: Optional[Dict] = None,
) -> None:
    """Describe the matching uncompressed TSV pair using paths relative to the manifest."""
    members = {}
    for path in files:
        members[path.name] = file_identity(path)
    _verify_unchanged(members, expected_members)
    with atomic_write(destination, encoding="utf-8", newline="\n") as output:
        json.dump(_manifest(members, provenance), output, indent=2, sort_keys=True)
        output.write("\n")
