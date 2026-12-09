"""
Package and reread the private finalized MediaDive source for KG-Microbe #2022/#2024, 2026-12-09.

Inputs are the exact M5 source directory, release census and their enrolled original provider files.
The archive carries only MediaDive source evidence. It cannot satisfy the strict KGX merge contract.
"""

import argparse
import csv
import io
import json
import os
import sys
import tarfile
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from kg_microbe import ingredient_release_acceptance as gate
from kg_microbe.merge_utils.artifact_manifest import file_identity, stream_identity, write_graph_archive
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.merge_utils.source_qualifications import package_qualifications, selected_qualifications
from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive import reviewed_ingredient as reviewed
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json

BASE = "mediadive-source"
SCOPE = {
    "kind": "mediadive-source-evidence-v1",
    "sources": ["mediadive"],
    "strict_kgx_merge": False,
    "full_build": False,
}
SHA = {
    "census.json": "c0e0bc8f09e5696f843db11ff07b33f64f1f8b17424092d09039ee22bc8c5163",
    "source_finalization.json": "5493d2bd551d2373461989eaa3ac96c7e3571f34780345436459fd04e8898ee3",
    "source_fingerprint.json": "59d1e817d2923e6d5dec8082d8e862115961ac6f1bfb772953e1159e35783412",
}


def check_manifest(manifest, original_qualifications):
    """Require the ordinary manifest envelope and the complete qualification reconstructed at the source."""
    iron.require(
        set(manifest) == {"manifest_version", "provenance", "members"}
        and type(manifest["manifest_version"]) is int
        and manifest["manifest_version"] == 1,
        "different physical manifest envelope",
    )
    iron.require(
        canonical_json(manifest["provenance"])
        == canonical_json({"source_evidence_scope": SCOPE, "source_qualifications": original_qualifications}),
        "different source scope or original portable qualification",
    )


def readback(path, original_qualifications):
    """Authenticate every package member and compare every archived occurrence to the original provider records."""
    guard = SourceAdmission()
    physical = guard.capture(path, retain=True)
    with tarfile.open(fileobj=io.BytesIO(physical), mode="r:gz") as tar:
        names = tar.getnames()
        iron.require(len(names) == len(set(names)) and all(item.isfile() for item in tar), "unsafe archive population")
        manifest_raw = tar.extractfile("manifest.json").read()
        manifest = read_json(manifest_raw)
        check_manifest(manifest, original_qualifications)
        provenance = manifest["provenance"]
        iron.require(
            set(provenance) == {"source_evidence_scope", "source_qualifications"}
            and provenance["source_evidence_scope"] == SCOPE,
            "different archive scope",
        )
        members = manifest["members"]
        specs = reviewed.ingredient_artifacts(iron.PROFILE, BASE)
        ledger_name = f"{BASE}_reviewed_mediadive_ingredients.tsv"
        audit = f"{BASE}_mediadive_endpoint_outcomes.tsv"
        expected = {
            "nodes.tsv",
            "edges.tsv",
            *SHA,
            ledger_name,
            audit,
            *(spec["file"] for _, _, spec in specs.values()),
        }
        iron.require(expected == set(members) == set(names) - {"manifest.json"}, "incomplete source-evidence members")
        for name in expected:
            with tar.extractfile(name) as stream:
                iron.require(stream_identity(stream) == members[name], "changed physical member " + name)
        for name, digest in SHA.items():
            iron.require(members[name]["sha256"] == digest, "different recorded " + name)
        census = read_json(tar.extractfile("census.json").read())
        marker = read_json(tar.extractfile("source_finalization.json").read())
        fingerprint = read_json(tar.extractfile("source_fingerprint.json").read())
        (qualification,) = provenance["source_qualifications"]
        expected_review = {
            "profile": iron.PROFILE,
            "ledger": ledger_name,
            "input_sha256": reviewed.PINS,
            **{key: spec for _, key, spec in specs.values()},
        }
        iron.require(
            qualification["source"] == "mediadive"
            and qualification["participation"] == "graph_input"
            and qualification["reviewed_ingredient"] == expected_review
            and qualification["audit"] == {"name": audit, **members[audit]},
            "different archived qualification",
        )
        for name in ("nodes.tsv", "edges.tsv"):
            iron.require(
                {k: members[name][k] for k in ("bytes", "sha256")}
                == marker["members"][name]
                == census["source_members"][name],
                "graph differs from the original native source marker",
            )
        iron.require(
            members[ledger_name]["sha256"] == reviewed.PINS[reviewed.LEDGER_ROLE]
            and members[audit]["sha256"] == marker["producer_native_inputs"]["endpoint_coverage"]["audit"]["sha256"],
            "changed source ledger or endpoint audit",
        )
        bodies = {}
        for role, (_, _, spec) in specs.items():
            iron.require(
                members[spec["file"]]["sha256"] == spec["sha256"] == marker["consumed_inputs"][role]["sha256"],
                "coordinate or mapping input differs from the finalized source",
            )
            bodies[role] = tar.extractfile(spec["file"]).read()
        water_positions, iron_positions = reviewed.coordinate_evidence(bodies)
        ledger = reviewed.positions(tar.extractfile(ledger_name).read())
        with (
            io.TextIOWrapper(tar.extractfile("nodes.tsv"), encoding="utf-8", newline="") as nodes,
            io.TextIOWrapper(tar.extractfile("edges.tsv"), encoding="utf-8", newline="") as edges,
        ):
            reviewed.verify_members(
                csv.DictReader(nodes, delimiter="\t", quoting=csv.QUOTE_NONE),
                csv.DictReader(edges, delimiter="\t", quoting=csv.QUOTE_NONE),
                ledger,
                water_positions,
                iron_positions,
            )
        originals = gate.original_occurrences(guard, marker)
        with io.TextIOWrapper(tar.extractfile("edges.tsv"), encoding="utf-8", newline="") as edges:
            endpoints = gate.endpoints(edges, originals)
        endpoint_sha = content_sha256(canonical_json(sorted(endpoints.items())))
        iron.require(endpoint_sha == census["occurrence_endpoint_sha256"], "archived endpoint census differs")
        summary, _ = gate.summarize(
            originals, endpoints, ledger, {(iron.OWNER, iron.EXTERNAL)}, water_positions, iron_positions
        )
        iron.require(summary == census["mediadive"], "archived identity census differs")
    guard.verify()
    return {
        "scope": SCOPE,
        "archive_sha256": content_sha256(physical),
        "manifest_sha256": content_sha256(manifest_raw),
        "members": members,
        "source_code": census["kgm_producer_checkout_revision"],
        "source_schema": fingerprint["schema"],
        "mediadive": summary,
        "iron_total": len(iron_positions),
        "iron_reviewed": sum(yes for _, yes in iron_positions.values()),
        "iron_open": sum(not yes for _, yes in iron_positions.values()),
        "occurrence_endpoint_sha256": endpoint_sha,
    }


def source_qualifications(source, guard):
    """Reopen the exact original marker and native source inputs before deriving the portable claims."""
    marker_path = source / "source_finalization.json"
    raw = guard.capture(marker_path, retain=True)
    iron.require(content_sha256(raw) == SHA[marker_path.name], "different original source marker")
    MediaDiveTransform.verify_recorded_native_inputs(read_json(raw), marker_path, admission=guard)
    claims = selected_qualifications(guard, [source / "nodes.tsv", source / "edges.tsv"])
    reviewed.require_selection(iron.PROFILE, claims)
    return claims


def verify(path, source):
    """Recompute the entire native qualification from authentic source files for a separate archive read."""
    guard = SourceAdmission()
    original = source_qualifications(source, guard)
    with tempfile.TemporaryDirectory() as temporary:
        _, _, portable = package_qualifications(original, Path(temporary), BASE)
        receipt = readback(path, portable)
    guard.verify()
    return receipt


def package(source, census, destination):
    """Write a fresh source-only evidence archive and verify it before it becomes visible at the requested path."""
    iron.require(census.name == "census.json", "expected the original release-gate census.json")
    guard = SourceAdmission()
    paths = [source / "source_finalization.json", source / "source_fingerprint.json", census]
    for path in paths:
        iron.require(guard.capture(path)["sha256"] == SHA[path.name], "different original " + path.name)
    graph = [source / "nodes.tsv", source / "edges.tsv"]
    qualifications = source_qualifications(source, guard)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        stage = Path(temp)
        inputs, expected, portable = package_qualifications(qualifications, stage, BASE)
        for path in graph + paths:
            expected[path.name] = file_identity(path)
        artifact = stage / "source.tar.gz"
        write_graph_archive(
            artifact,
            graph + paths + inputs,
            {"source_evidence_scope": SCOPE, "source_qualifications": portable},
            expected_members=expected,
        )
        receipt = readback(artifact, portable)
        guard.verify()
        os.link(artifact, destination)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    build = modes.add_parser("package")
    build.add_argument("source", type=Path)
    build.add_argument("census", type=Path)
    build.add_argument("destination", type=Path)
    check = modes.add_parser("verify")
    check.add_argument("archive", type=Path)
    check.add_argument("source", type=Path)
    args = parser.parse_args()
    with redirect_stdout(sys.stderr):
        result = (
            package(args.source, args.census, args.destination)
            if args.mode == "package"
            else verify(args.archive, args.source)
        )
    print(json.dumps(result, indent=2, sort_keys=True))
