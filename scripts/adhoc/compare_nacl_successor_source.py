"""
Reopen the actual NaCl-only source replay (MIM #1933, 2026-12-09).

Inputs are the original finalized v5 source and the finalized v6 source.
Output is a material-only aggregate receipt; raw graph rows remain private.
The producer receipt uses the native declaration and actual Git root (#2122).
"""

import argparse
import csv
import inspect
import json
import subprocess
from collections import Counter
from pathlib import Path

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.mediadive import input_manifest, material_coordinates
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import verify_finalized_source_files
from scripts.adhoc.prepare_nacl_successor_inputs import MARKER, ROLE, V5, require, write
from scripts.adhoc.stage_nested_stock_successor import candidate_git

CONTROL = "mediadive.solution:171#recipe/3"


def compare_tables(previous, source, name, positions):
    """Stream every row and allow only newly reviewed NaCl ingredient endpoints to differ."""
    expected = Counter()
    before_seen, after_seen = set(), set()
    changed = 0
    with (previous / name).open(newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        columns = rows.fieldnames
        for row in rows:
            key = row.get("source_assertion_id")
            if name == "edges.tsv" and key in positions.keys():
                require(key not in before_seen, "duplicate original material coordinate")
                before_seen.add(key)
                original = read_json(row["source_record"].encode())
                target = positions.target(key, original)
                baseline = (
                    positions.enrollment.graph_owner if key == CONTROL else positions.enrollment.baseline_endpoint
                )
                require(row["object"] == baseline, "different original NaCl endpoint")
                if row["object"] != target:
                    require(target == positions.enrollment.graph_owner, "unreviewed endpoint change")
                    row["object"] = target
                    changed += 1
            expected[content_sha256(canonical_json(row))] += 1
    original_count = expected.total()
    current_count = 0
    with (source / name).open(newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        require(rows.fieldnames == columns, "different graph columns")
        for row in rows:
            if name == "edges.tsv":
                positions.observe_edge(row, after_seen)
            else:
                positions.observe_node(row)
            digest = content_sha256(canonical_json(row))
            require(expected[digest] > 0, "unexpected graph row or changed field")
            expected[digest] -= 1
            current_count += 1
    require(not +expected and original_count == current_count, "missing original graph row")
    if name == "edges.tsv":
        require(before_seen == after_seen == set(positions.keys()), "incomplete material coordinate readback")
        require(changed == 1581, "different number of authorized NaCl additions")
    return {
        "original_rows": original_count,
        "current_rows": current_count,
        "endpoint_changes": changed,
        "other_row_changes": 0,
        "added_rows": 0,
        "removed_rows": 0,
    }


def compare(args):
    """Use the ordinary source validator, then verify the complete material delta independently."""
    guard = SourceAdmission()
    previous, source = args.previous.resolve(strict=True), args.source.resolve(strict=True)
    old_raw = guard.capture(previous / "source_finalization.json", retain=True)
    require(content_sha256(old_raw) == MARKER, "different original finalized source")
    old = read_json(old_raw)
    marker_path = source / "source_finalization.json"
    raw = guard.capture(marker_path, retain=True)
    marker = read_json(raw)
    producer_root = source.parents[2]
    producer = marker["producer_code"]
    require(
        Path(producer["directory"]) == producer_root / "kg_microbe/transform_utils/mediadive",
        "different physical producer root",
    )
    require(
        Path(inspect.getfile(MediaDiveTransform)).resolve().parent == Path(producer["directory"])
        and Path.cwd().resolve() == producer_root,
        "run comparison from the retained producer checkout with its Python namespace",
    )
    git = candidate_git(producer_root)
    revision = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()  # noqa: S603
    verify_finalized_source_files([source / "nodes.tsv", source / "edges.tsv"])
    MediaDiveTransform.verify_recorded_native_inputs(marker, marker_path, admission=guard)
    profile = marker["producer_native_inputs"]["reviewed_ingredient_profile"]
    snapshots = marker["consumed_inputs"]
    require(profile == input_manifest.PROFILE, "different actual source profile")
    manifest = snapshots[input_manifest.ROLE]
    require(manifest["sha256"] == args.manifest_sha256, "different actual input version")
    require(old["consumed_inputs"][input_manifest.ROLE]["sha256"] == V5, "different preceding input version")
    require(set(snapshots) == set(old["consumed_inputs"]), "changed input roles")
    changed = sorted(role for role in snapshots if snapshots[role]["sha256"] != old["consumed_inputs"][role]["sha256"])
    require(changed == sorted([ROLE, input_manifest.ROLE]), "changed inputs outside the NaCl selection")
    cohort = material_coordinates.read_recorded(profile, snapshots, guard)
    positions = cohort.for_source("mediadive.ingredient:43")
    require(positions is not None and positions.enrollment.selected == 1582, "different actual material scope")
    tables = {}
    for name in ("nodes.tsv", "edges.tsv"):
        for directory, declaration in ((previous, old), (source, marker)):
            require(
                guard.capture(directory / name)["sha256"] == declaration["members"][name]["sha256"],
                "changed physical graph member",
            )
        tables[name] = compare_tables(previous, source, name, positions)
    guard.verify()
    require(
        subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() == revision,  # noqa: S603
        "producer checkout moved during comparison",
    )
    return {
        "scope": "finalized_mediadive_source_only",
        "producer_code": producer,
        "producer_checkout_revision": revision,
        "previous_finalization_sha256": MARKER,
        "source_finalization_sha256": content_sha256(raw),
        "manifest_sha256": args.manifest_sha256,
        "changed_input_roles": changed,
        "unchanged_input_roles": len(snapshots) - len(changed),
        "physical_comparison": tables,
        "material_owner": positions.enrollment.graph_owner,
        "selected": 1582,
        "newly_supported": 1581,
        "retained_control": 1,
        "remaining_open": 72,
        "external_mapping_disposition": positions.enrollment.held["disposition"],
        "production_authorized": False,
    }


def main():
    """Save a complete physical-source comparison without publishing source rows."""
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("previous", "source", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    result = compare(args)
    write(args.output, (json.dumps(result, indent=2, sort_keys=True) + "\n").encode())
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
