"""Stage private APFS inputs from the selected finalized stock predecessor (KG #2074, 2026-12-09)."""

import argparse
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

PREDECESSORS = {
    777: "163a8e723fb1784bc036444d53946903d6209d947fba4e28ddd162bfa376a5f7",
    241: "a3a9534d3bc597d6731786a24b3906386b28b35d78e669eda828a103eef87a5d",
    4178: "16ee32e192b1b859f356893adeb3371babdb52fabad00b488d0aa1810d66a260",
}
INPUTS = (
    "data/raw",
    "data/transformed/ontologies",
    "data/transformed/bacdive",
    "mappings",
    "kg_microbe/transform_utils/bacdive/tmp/bacdive.tsv",
)


def candidate_git(target):
    """Select the candidate checkout itself; Git also accepts ordinary nested directories."""
    git = shutil.which("git")
    if git is None:
        raise FileNotFoundError("git is required to hydrate the candidate checkout")
    command = [git, "--no-replace-objects", "-C", target]
    root = subprocess.check_output([*command, "rev-parse", "--show-toplevel"], text=True).strip()  # noqa: S603
    if Path(root) != target.resolve(strict=True):
        raise ValueError("target must be the root of the candidate Git checkout")
    return command


def hydrate_mappings(target, marker):
    """Fill missing tracked mappings from the target Git revision and verify every original mapping receipt."""
    git = candidate_git(target)
    revision = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()  # noqa: S603
    listing = subprocess.check_output([*git, "ls-tree", "-rz", revision, "--", "mappings"])  # noqa: S603
    for member in listing.split(b"\0"):
        if not member:
            continue
        header, name = member.split(b"\t", 1)
        mode, kind, blob = header.split()
        if mode != b"100644" or kind != b"blob":
            raise ValueError("expected a regular tracked mapping file")
        path = target / os.fsdecode(name)
        if path.is_symlink() or path.parent.resolve() != path.parent:
            raise ValueError(f"unexpected linked mapping path: {path}")
        if path.is_file():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            subprocess.run([*git, "cat-file", "blob", blob], stdout=stream, check=True)  # noqa: S603
    inputs = marker["consumed_inputs"]
    root = Path(inputs["material_scope_supported"]["path"]).parent
    unified = Path(inputs["material_scope_unified"]["path"])
    if root.name != "mappings" or unified.parent != root:
        raise ValueError("inconsistent predecessor mapping roots")
    for item in inputs.values():
        original = Path(item["path"])
        if original.is_relative_to(root):
            physical = target / "mappings" / original.relative_to(root)
            if hashlib.sha256(physical.read_bytes()).hexdigest() != item["sha256"]:
                raise ValueError(f"staged mapping differs from predecessor: {physical.name}")


def stage(source, target, stock=777):
    """Clone inputs into a fresh checkout, refusing byte copies or shared writable inodes."""
    candidate_git(target)
    marker = source / "data/transformed/mediadive/source_finalization.json"
    marker_bytes = marker.read_bytes()
    if hashlib.sha256(marker_bytes).hexdigest() != PREDECESSORS[stock]:
        raise ValueError("different finalized stock predecessor")
    if stock == 4178:
        from scripts.adhoc.stage_nacl_successor import review_documents

        review_documents(source, target, json.loads(marker_bytes))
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
    hydrate_mappings(target, json.loads(marker_bytes))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--stock", type=int, choices=tuple(PREDECESSORS), default=777)
    args = parser.parse_args()
    stage(args.source.resolve(strict=True), args.target.resolve(strict=True), args.stock)
