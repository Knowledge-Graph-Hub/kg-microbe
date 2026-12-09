"""
Stage original private inputs for the NaCl source replay (MIM #1933, 2026-12-09).

Inputs: finalized v5 checkout and a fresh Git checkout of the v6 candidate.
Output: private APFS clones, original mapping verification and a staging receipt.
"""

import argparse
import ctypes
import json
import os
from pathlib import Path

from scripts.adhoc.prepare_nacl_successor_inputs import MARKER, content_sha256, require, write
from scripts.adhoc.stage_nested_stock_successor import INPUTS, candidate_git, hydrate_mappings


def stage(source, target):
    """Verify one real clone before staging the exact prior source inputs."""
    candidate_git(target)
    marker = (source / "data/transformed/mediadive/source_finalization.json").read_bytes()
    require(content_sha256(marker) == MARKER, "different v5 predecessor")
    for name in INPUTS:
        require(
            (source / name).exists() and not (target / name).exists(), "expected original input and fresh destination"
        )
    clone = ctypes.CDLL(None, use_errno=True).clonefile
    clone.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    clone.restype = ctypes.c_int

    def copy(original, destination):
        """Clone a real file or directory while rejecting shared writable inodes."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        if clone(os.fsencode(original), os.fsencode(destination), 0) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(destination))
        require(not os.path.samefile(original, destination), "shared original inode")

    canary = source / "data/raw/biolink-model.yaml"
    observed = target / ".temp/nacl-staging/biolink-model.yaml"
    copy(canary, observed)
    require(observed.stat().st_nlink == 1 and observed.read_bytes() == canary.read_bytes(), "different clone canary")
    for name in INPUTS:
        copy(source / name, target / name)
    original_db, new_db = source / "data/raw/ncit.db", target / "data/raw/ncit.db"
    require(
        not os.path.samefile(original_db, new_db)
        and new_db.stat().st_nlink == 1
        and new_db.stat().st_size == original_db.stat().st_size,
        "invalid cloned database",
    )
    hydrate_mappings(target, json.loads(marker))
    return {
        "previous_finalization_sha256": MARKER,
        "source_checkout": str(source),
        "target_checkout": str(target),
        "clone_canary_sha256": content_sha256(observed.read_bytes()),
        "staged_roots": list(INPUTS),
        "original_mapping_receipts_verified": True,
    }


def main():
    """Stage a fresh checkout and preserve a private receipt."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    target = args.target.resolve(strict=True)
    receipt = stage(args.source.resolve(strict=True), target)
    write(target / ".temp/nacl-staging/receipt.json", (json.dumps(receipt, indent=2) + "\n").encode())
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
