"""Reread the selected NCIt authority through the ordinary local native snapshot (KG #2083, 2026-12-09)."""

import argparse
import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from kg_microbe.utils.ingredient_bundle_contract import content_sha256
from kg_microbe.utils.source_finalization import snapshot_consumed_input

ROLE = "category_authority_ncit"
EXPECTED = "7d1245d10a80ab29ba02e7eab03b37dd9940cdd18f92855d44c95578584f6eb5"


def main():
    """Verify one genuine large native input while insufficient disk precludes byte-copy fallback."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    source = args.input.resolve(strict=True)
    outdir = args.output.parent
    before = shutil.disk_usage(outdir).free
    if source.stat().st_size <= before:
        raise ValueError("This resource-limited control requires less free space than the input size")
    producer = SimpleNamespace(output_dir=outdir, _consumed_input_snapshots={})
    with snapshot_consumed_input(producer, ROLE, source, binary=True) as stream:
        private = Path(stream.name)
        info = os.fstat(stream.fileno())
        if private.samefile(source) or info.st_nlink != 1 or info.st_mode & 0o222:
            raise ValueError("SQLite received a shared or writable snapshot")
        with closing(sqlite3.connect(private.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
            schema_version = connection.execute("PRAGMA schema_version").fetchone()[0]
        if producer._consumed_input_snapshots[ROLE]["sha256"] != EXPECTED or schema_version <= 0:
            raise ValueError("Different original authority or invalid schema")
    if private.exists():
        raise ValueError("Private snapshot survived native parser completion")
    receipt = {
        "source_sha256": EXPECTED,
        "input_bytes": info.st_size,
        "free_before_bytes": before,
        "private_single_link_readonly": True,
        "distinct_inode": True,
        "sqlite_schema_version": schema_version,
    }
    raw = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode()
    with args.output.open("xb") as stream:
        stream.write(raw)
    if args.output.read_bytes() != raw:
        raise ValueError("Persisted readback differs")
    print(content_sha256(raw))


if __name__ == "__main__":
    main()
