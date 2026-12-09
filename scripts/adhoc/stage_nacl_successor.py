"""
Stage original private inputs for the NaCl source replay (MIM #1933, 2026-12-09).

Inputs: finalized v5 checkout and a fresh Git checkout of the v6 candidate.
Output: private APFS clones, original mapping verification and a staging receipt.
"""

import argparse
import ctypes
import json
import os
import subprocess
from pathlib import Path

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.mediadive import input_manifest, material_coordinates
from scripts.adhoc.prepare_nacl_successor_inputs import MARKER, ROLE, content_sha256, require, write
from scripts.adhoc.stage_nested_stock_successor import INPUTS, candidate_git, hydrate_mappings


def review_documents(source, target, marker):
    """Hydrate every retained review document from the actual candidate Git tree."""
    git = candidate_git(target)
    verified = {}
    restored = []
    for entry in marker["consumed_inputs"].values():
        original = Path(entry["path"])
        if not original.is_relative_to(source / "docs"):
            continue
        relative = original.relative_to(source)
        body = subprocess.check_output([*git, "show", f"HEAD:{relative.as_posix()}"])  # noqa: S603
        require(content_sha256(body) == entry["sha256"], "candidate review document differs from predecessor")
        destination = target / relative
        if destination.exists():
            require(
                not destination.is_symlink() and destination.read_bytes() == body, "different retained review document"
            )
        else:
            write(destination, body)
            restored.append(relative.as_posix())
        require(content_sha256(destination.read_bytes()) == entry["sha256"], "persisted review document differs")
        verified[relative.as_posix()] = entry["sha256"]
    require(verified, "no predecessor review documents were identified")
    return {"verified": verified, "restored": restored}


def prerequisites(source, target, manifest):
    """Read every actual predecessor input, allowing only the declared NaCl packet and roster delta."""
    guard = SourceAdmission()
    raw = guard.capture(source / "data/transformed/mediadive/source_finalization.json", retain=True)
    require(content_sha256(raw) == MARKER, "different v5 predecessor")
    marker = json.loads(raw)
    manifest = manifest.resolve(strict=True)
    body = guard.capture(manifest, retain=True)
    spec = input_manifest.document(body)
    paths = input_manifest.artifact_paths(manifest)
    bodies = {role: guard.capture(path, retain=True) for role, path in paths.items()}
    bodies[input_manifest.ROLE] = body
    input_manifest.verify_bodies(bodies)
    paths[input_manifest.ROLE] = manifest
    snapshots, changes = {}, []
    for role, previous in marker["consumed_inputs"].items():
        original = Path(previous["path"])
        if role in paths:
            current = paths[role]
        else:
            require(original.is_relative_to(source), "undeclared external predecessor input: " + role)
            current = target / original.relative_to(source)
        identity = guard.capture(current)
        snapshots[role] = {"path": str(current), "sha256": identity["sha256"]}
        if identity["sha256"] != previous["sha256"]:
            changes.append(role)
    require(sorted(changes) == sorted([ROLE, input_manifest.ROLE]), "changed prerequisites outside NaCl selection")
    input_manifest.validate_snapshots(spec, snapshots, content_sha256(body))
    cohort = material_coordinates.selected_positions(spec, bodies, snapshots)
    require(cohort.for_source("mediadive.ingredient:43").enrollment.selected == 1582, "different NaCl scope")
    guard.verify(metadata_only=True)
    return {
        "previous_finalization_sha256": MARKER,
        "manifest_sha256": content_sha256(body),
        "verified_input_count": len(snapshots),
        "unchanged_input_count": len(snapshots) - len(changes),
        "changed_input_roles": sorted(changes),
        "inputs": snapshots,
    }


def stage(source, target):
    """Verify one real clone before staging the exact prior source inputs."""
    candidate_git(target)
    marker = (source / "data/transformed/mediadive/source_finalization.json").read_bytes()
    require(content_sha256(marker) == MARKER, "different v5 predecessor")
    documents = review_documents(source, target, json.loads(marker))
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
        "review_documents": documents,
    }


def main():
    """Stage a fresh checkout and preserve a private receipt."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--review-docs-only", action="store_true")
    modes.add_argument("--verify-prerequisites", action="store_true")
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    target = args.target.resolve(strict=True)
    source = args.source.resolve(strict=True)
    if args.verify_prerequisites:
        require(args.manifest is not None, "a selected manifest is required")
        receipt = prerequisites(source, target, args.manifest)
        name = "verified-prerequisites.json"
    elif args.review_docs_only:
        marker = (source / "data/transformed/mediadive/source_finalization.json").read_bytes()
        require(content_sha256(marker) == MARKER, "different v5 predecessor")
        receipt = review_documents(source, target, json.loads(marker))
        name = "restored-review-docs.json"
    else:
        receipt = stage(source, target)
        name = "receipt.json"
    write(target / ".temp/nacl-staging" / name, (json.dumps(receipt, indent=2) + "\n").encode())
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
