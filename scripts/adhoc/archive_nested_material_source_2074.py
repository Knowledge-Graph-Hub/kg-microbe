"""Compare finalized v2/v3 MediaDive graphs and package a private source-only stock rehearsal (KG #2074, 2026-12-09)."""

import argparse
import csv
import json
import os
import shutil
import sys
import tempfile
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

from kg_microbe.merge_utils.artifact_manifest import file_identity, write_graph_archive, write_loose_manifest
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.merge_utils.source_qualifications import (
    admitted_ingredient_selection,
    package_qualifications,
    selected_qualifications,
)
from kg_microbe.transform_utils.mediadive import input_manifest, nested_material, reviewed_ingredient
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import verify_finalized_source_files

PREVIOUS = "218599298216017b9ed25b5f31a6e5a969ff76a88373c431e5de604c0e73e149"
VERSION = "053eb2855359a810cefb31f20311f17ccc4e4ae309d11f637a0dc1d9324a5009"
BASE = "mediadive_source"


def delta(before, after, name, stock):
    """Independently reconcile each physical source member and every added row without publishing raw recipes."""
    with before.open(encoding="utf-8", newline="") as stream:
        prior = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        columns = prior.fieldnames
        baseline = Counter(content_sha256(canonical_json(row)) for row in prior)
    count = baseline.total()
    additions = set()
    with after.open(encoding="utf-8", newline="") as stream:
        current = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        input_manifest.require(current.fieldnames == columns, "changed original graph columns")
        for row in current:
            digest = content_sha256(canonical_json(row))
            if baseline[digest]:
                baseline[digest] -= 1
            elif name == "nodes.tsv":
                input_manifest.require(stock.observe_node(row) and digest not in additions, "unreviewed added node")
                additions.add(digest)
            else:
                input_manifest.require(stock.observe_material(row, additions), "unreviewed added edge")
    expected = 1 if name == "nodes.tsv" else len(stock.keys())
    input_manifest.require(not +baseline and len(additions) == expected, "removed native rows or incomplete additions")
    return {"original_rows": count, "retained_rows": count, "added_rows": len(additions), "removed_rows": 0}


def package(args):
    """Reopen the native qualifications, compare source bytes and verify a private archive with authentic provenance."""
    source = args.source.resolve(strict=True)
    previous = args.previous.resolve(strict=True)
    guard = SourceAdmission()
    old_marker = guard.capture(previous / "source_finalization.json", retain=True)
    input_manifest.require(content_sha256(old_marker) == PREVIOUS, "different predecessor graph")
    marker_path = source / "source_finalization.json"
    raw = guard.capture(marker_path, retain=True)
    marker = read_json(raw)
    paths = [source / "nodes.tsv", source / "edges.tsv"]
    verify_finalized_source_files(paths)
    MediaDiveTransform.verify_recorded_native_inputs(marker, marker_path, admission=guard)
    claims = selected_qualifications(guard, paths)
    input_manifest.require(
        admitted_ingredient_selection(claims) == (input_manifest.PROFILE, VERSION),
        "source did not select the registered v3 packet",
    )
    stock = nested_material.read_recorded(input_manifest.PROFILE, marker["consumed_inputs"], guard)
    old = read_json(old_marker)
    comparison = {}
    for path in paths:
        name = path.name
        for original, report in ((previous / name, old), (path, marker)):
            input_manifest.require(
                guard.capture(original)["sha256"] == report["members"][name]["sha256"],
                "graph differs from its real source marker",
            )
        comparison[name] = delta(previous / name, path, name, stock)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as directory:
        stage = Path(directory)
        members, expected, portable = package_qualifications(claims, stage, BASE)
        for src in paths:
            dest = stage / f"{BASE}_{src.name}"
            shutil.copyfile(src, dest)
            expected[dest.name] = file_identity(src)
            input_manifest.require(file_identity(dest) == expected[dest.name], "staged graph differs from source")
            members.append(dest)
        provenance = {
            "scope": "finalized_mediadive_source_only",
            "kgx_merge_performed": False,
            "release_approval": False,
            "source_finalization": {"required": True, "diagnostic_opt_out": False},
            "source_qualifications": portable,
            "original_source_finalization_sha256": content_sha256(raw),
            "reviewed_input_manifest_sha256": VERSION,
        }
        loose, archive = stage / "loose.json", stage / "candidate.tar.gz"
        write_loose_manifest(loose, members, provenance, expected_members=expected)
        reviewed_ingredient.verify_loose(loose, BASE, input_manifest.PROFILE, VERSION)
        write_graph_archive(archive, members, provenance, expected_members=expected)
        reviewed_ingredient.verify_archive(archive, BASE, input_manifest.PROFILE, VERSION)
        receipt = {
            "scope": provenance["scope"],
            "kgx_merge_performed": False,
            "source_finalization_sha256": content_sha256(raw),
            "previous_finalization_sha256": PREVIOUS,
            "v3_sha256": VERSION,
            "physical_comparison": comparison,
            "source_graph": {p.name: expected[f"{BASE}_{p.name}"] for p in paths},
            "physical_source_archive_sha256": guard.capture(archive)["sha256"],
            "loose_manifest_sha256": guard.capture(loose)["sha256"],
        }
        guard.verify()
        os.link(archive, args.output)
    input_manifest.require(
        file_identity(args.output)["sha256"] == receipt["physical_source_archive_sha256"],
        "persisted source archive differs",
    )
    return receipt


def main():
    """Create an exclusive private source archive and emit its aggregate readback receipt."""
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "previous", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    with redirect_stdout(sys.stderr):
        receipt = package(args)
    print(json.dumps(receipt, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
