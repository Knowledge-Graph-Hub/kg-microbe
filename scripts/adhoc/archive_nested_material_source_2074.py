"""Compare finalized v2/v3 MediaDive graphs and package a private source-only stock rehearsal (KG #2074, 2026-12-09)."""

import argparse
import csv
import io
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
from kg_microbe.transform_utils.mim_registry.registry import load_registry_release
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import verify_finalized_source_files

PREVIOUS = "218599298216017b9ed25b5f31a6e5a969ff76a88373c431e5de604c0e73e149"
VERSION = "053eb2855359a810cefb31f20311f17ccc4e4ae309d11f637a0dc1d9324a5009"
V3_MARKER = "163a8e723fb1784bc036444d53946903d6209d947fba4e28ddd162bfa376a5f7"
V4 = "6b50e9e1374aef6f0e5fcaf7db47c3481cb78e04a9eb8b92edb80f8f70d5c63a"
REHEARSALS = {
    5980: (PREVIOUS, VERSION, "v3_sha256"),
    777: (V3_MARKER, V4, "v4_sha256"),
    241: (
        "a3a9534d3bc597d6731786a24b3906386b28b35d78e669eda828a103eef87a5d",
        "18b5119f0f931cad20a355cab334a1a7c8f17cf272145ae091350607e5635305",
        "v5_sha256",
    ),
    4178: (
        "16ee32e192b1b859f356893adeb3371babdb52fabad00b488d0aa1810d66a260",
        "b0e97e45accb33ba6e5f332cedda5e362fe446a580274db435a2bcb11d59eb48",
        "v7_sha256",
    ),
}
BASE = "mediadive_source"
STOCK_4178_CENSUS = "b4970f6ce05dfd89bb6405916b3979383281f33b5a8189ab107af33afee1a1ca"


def delta(before, after, name, stock):
    """Independently reconcile each physical source member and every added row without publishing raw recipes."""
    with io.TextIOWrapper(io.BytesIO(before), encoding="utf-8", newline="") as stream:
        prior = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        columns = prior.fieldnames
        baseline = Counter(content_sha256(canonical_json(row)) for row in prior)
    count = baseline.total()
    additions = set()
    with io.TextIOWrapper(io.BytesIO(after), encoding="utf-8", newline="") as stream:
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


def paired_registry(guard, stock, registry_path, census_path, marker, version, paths):
    """Reopen the original registry or its separately authenticated, source-specific native census."""
    input_manifest.require(registry_path is not None, "stock 4178 requires the selected paired registry")
    registry_path = registry_path.resolve(strict=True)
    if census_path is not None:
        raw = guard.capture(census_path, retain=True)
        input_manifest.require(content_sha256(raw) == STOCK_4178_CENSUS, "different paired source census")
        census = read_json(raw)
        pair = census["mim_download_pair"]
        input_manifest.require(
            census["source_finalization_sha256"] == content_sha256(marker)
            and census["ingredient_input_manifest"]["sha256"] == version
            and census["archive"] == "unverified"
            and census["production_ready"] is False
            and pair["registry_selection_sha256"] == guard.capture(registry_path)["sha256"]
            and all(guard.capture(path) == census["source_members"][path.name] for path in paths)
            and all(s.sssom_sha == pair["sssom_sha256"] and s.companion_sha == pair["companion_sha256"]
                    for s in stock.enrollments()),
            "different physical graph or registry from the original native census",
        )
        return pair

    from kg_microbe.ingredient_release_acceptance import verify_nested_registry

    reviewed, owners, registry, bindings = load_registry_release(registry_path)
    for binding in bindings.values():
        input_manifest.require(
            guard.capture(Path(binding["path"]))["sha256"] == binding["sha256"], "different registered download input"
        )
    verify_nested_registry(stock, reviewed, owners, registry)
    return registry["download_pair"]


def package(args):
    """Reopen the native qualifications, compare source bytes and verify a private archive with authentic provenance."""
    source = args.source.resolve(strict=True)
    previous = args.previous.resolve(strict=True)
    guard = SourceAdmission()
    predecessor, version, version_field = REHEARSALS[args.stock]
    old_marker = guard.capture(previous / "source_finalization.json", retain=True)
    input_manifest.require(content_sha256(old_marker) == predecessor, "different predecessor graph")
    marker_path = source / "source_finalization.json"
    raw = guard.capture(marker_path, retain=True)
    marker = read_json(raw)
    paths = [source / "nodes.tsv", source / "edges.tsv"]
    verify_finalized_source_files(paths)
    MediaDiveTransform.verify_recorded_native_inputs(marker, marker_path, admission=guard)
    claims = selected_qualifications(guard, paths)
    input_manifest.require(
        admitted_ingredient_selection(claims) == (input_manifest.PROFILE, version),
        "source did not select the registered stock profile",
    )
    stock = nested_material.read_recorded(input_manifest.PROFILE, marker["consumed_inputs"], guard)
    newly_selected = stock.for_source(f"mediadive.solution:{args.stock}")
    input_manifest.require(newly_selected is not None, "new stock is missing from source")
    download_pair = None
    if args.stock == 4178:
        download_pair = paired_registry(guard, stock, args.registry, args.verified_census, raw, version, paths)
    old = read_json(old_marker)
    comparison = {}
    for path in paths:
        name = path.name
        tables = []
        for original, report in ((previous / name, old), (path, marker)):
            table = guard.capture(original, retain=True)
            input_manifest.require(
                content_sha256(table) == report["members"][name]["sha256"],
                "graph differs from its real source marker",
            )
            tables.append(table)
        comparison[name] = delta(*tables, name, newly_selected)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as directory:
        stage = Path(directory)
        members, expected, portable = package_qualifications(claims, stage, BASE)
        for src in paths:
            dest = stage / f"{BASE}_{src.name}"
            shutil.copyfile(src, dest)
            expected[dest.name] = file_identity(src)
            input_manifest.require(
                file_identity(dest) == expected[dest.name]
                and expected[dest.name]["sha256"] == marker["members"][src.name]["sha256"],
                "staged graph differs from finalized source",
            )
            members.append(dest)
        provenance = {
            "scope": "finalized_mediadive_source_only",
            "kgx_merge_performed": False,
            "release_approval": False,
            "source_finalization": {"required": True, "diagnostic_opt_out": False},
            "source_qualifications": portable,
            "original_source_finalization_sha256": content_sha256(raw),
            "reviewed_input_manifest_sha256": version,
        }
        if download_pair is not None:
            provenance["mim_download_pair"] = download_pair
        loose, archive = stage / "loose.json", stage / "candidate.tar.gz"
        write_loose_manifest(loose, members, provenance, expected_members=expected)
        reviewed_ingredient.verify_loose(loose, BASE, input_manifest.PROFILE, version)
        write_graph_archive(archive, members, provenance, expected_members=expected)
        reviewed_ingredient.verify_archive(archive, BASE, input_manifest.PROFILE, version)
        receipt = {
            "scope": provenance["scope"],
            "kgx_merge_performed": False,
            "source_finalization_sha256": content_sha256(raw),
            "previous_finalization_sha256": predecessor,
            version_field: version,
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
    parser.add_argument("--stock", type=int, choices=tuple(REHEARSALS), default=5980)
    parser.add_argument("--registry", type=Path, help="Selected native registry whose two downloads accompany stock 4178")
    parser.add_argument("--verified-census", type=Path, help="Original paired-registry census for a sparse v7 producer")
    for key in ("source", "previous", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    with redirect_stdout(sys.stderr):
        receipt = package(args)
    print(json.dumps(receipt, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
