"""Stage private APFS inputs from the selected finalized stock predecessor (KG #2074, 2026-12-09)."""

import argparse
import ctypes
import hashlib
import os
from pathlib import Path

PREDECESSORS = {
    777: "163a8e723fb1784bc036444d53946903d6209d947fba4e28ddd162bfa376a5f7",
    241: "a3a9534d3bc597d6731786a24b3906386b28b35d78e669eda828a103eef87a5d",
}
INPUTS = (
    "data/raw",
    "data/transformed/ontologies",
    "data/transformed/bacdive",
    "mappings",
    "kg_microbe/transform_utils/bacdive/tmp/bacdive.tsv",
)


def stage(source, target, stock=777):
    """Clone inputs into a fresh checkout, refusing byte copies or shared writable inodes."""
    marker = source / "data/transformed/mediadive/source_finalization.json"
    if hashlib.sha256(marker.read_bytes()).hexdigest() != PREDECESSORS[stock]:
        raise ValueError("different finalized stock predecessor")
    clone = ctypes.CDLL(None, use_errno=True).clonefile
    clone.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    clone.restype = ctypes.c_int
    for name in INPUTS:
        src, dst = source / name, target / name
        if not src.exists() or dst.exists() or dst.is_symlink():
            raise ValueError(f"expected original source and fresh destination for {name}")
    for name in INPUTS:
        src, dst = source / name, target / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        if clone(os.fsencode(src), os.fsencode(dst), 0) != 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err), str(dst))
        if os.path.samefile(src, dst):
            raise ValueError(f"shared original inode for {name}")
    first = source / "data/raw/ncit.db"
    new = target / "data/raw/ncit.db"
    if os.path.samefile(first, new) or new.stat().st_nlink != 1 or new.stat().st_size != first.stat().st_size:
        raise ValueError("invalid private database acquisition")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--stock", type=int, choices=tuple(PREDECESSORS), default=777)
    args = parser.parse_args()
    stage(args.source.resolve(strict=True), args.target.resolve(strict=True), args.stock)
