"""
Verify the ordinary MediaDive iron selection for KG-Microbe #1988, 2026-12-09.

Read two native review artifacts, original provider inputs and finalized source graphs.
Emit counts and immutable scientific identities without retaining the source recipes.
"""

import argparse
import csv
import json
from pathlib import Path

from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json


def canary(previous, raw, coverage, release, key, registry_selection=None):
    """Verify one original position through the native parser and finalized graph edge reader."""
    first, second = coverage.read_bytes(), release.read_bytes()
    snapshots = {iron.ROLE: {"sha256": content_sha256(first)}, iron.RELEASE_ROLE: {"sha256": content_sha256(second)}}
    solutions = None
    for name, role in iron.ORIGINAL_ROLES.items():
        body = (raw / (name + ".json")).read_bytes()
        snapshots[role] = {"sha256": content_sha256(body)}
        if name == "solutions":
            solutions = read_json(body)
    positions = iron.positions(first, second, snapshots)
    solution, index = key.split("#recipe/")
    original = solutions[solution.removeprefix("mediadive.solution:")]["recipe"][int(index) - 1]
    marker = read_json((previous / "source_finalization.json").read_bytes())
    edges = previous / "edges.tsv"
    iron.require(
        content_sha256(edges.read_bytes()) == marker["members"]["edges.tsv"]["sha256"], "changed control edges"
    )
    seen = set()
    with edges.open(newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
            if row.get("source_assertion_id") == key:
                iron.require(read_json(row["source_record"].encode()) == original, "different original source record")
                iron.observe_edge(row, positions, seen)
                iron.require(iron.owner_at(positions, key, original, row["object"]) == iron.OWNER, "unselected canary")
    iron.require(seen == {key}, "original graph coordinate absent")
    result = {
        "coordinate": key,
        "source_id": iron.SOURCE,
        "owner": iron.OWNER,
        "endpoint": iron.EXTERNAL,
        "source_row_sha256": content_sha256(canonical_json(original)),
        "native_claims_sha256": iron.CLAIMS_SHA,
        "supported_release_row_sha256": iron.ROW_SHA,
        "verified_inputs": snapshots,
    }
    if registry_selection is not None:
        from kg_microbe.merge_utils.source_admission import SourceAdmission
        from kg_microbe.transform_utils.mim_registry.registry import load_registry_release

        reviewed, owners, receipt, inputs = load_registry_release(registry_selection)
        pair = receipt.get("download_pair")
        owner = owners[iron.NATIVE_OWNER]
        iron.require(
            pair and pair["sssom_sha256"] == snapshots[iron.RELEASE_ROLE]["sha256"]
            and owner["ingredient_node"] and owner["sha256"] == iron.OWNER_SHA,
            "coordinate and MIM download pair identify different source material",
        )
        iron.verify_exact(reviewed.supported_rows, reviewed.withheld_rows, reviewed.disposition_rows)
        guard = SourceAdmission()
        for binding in inputs.values():
            iron.require(guard.capture(Path(binding["path"]))["sha256"] == binding["sha256"], "changed registry input")
        guard.verify()
        result["mim_download_pair"] = pair
        result["registry_selection_sha256"] = receipt["selection_sha256"]
    return result


def compare(previous, selected, coverage, release):
    """Verify both finalized graphs and the complete original iron population before disclosing a coverage delta."""
    from scripts.adhoc.compare_ordinary_jcm_403_graphs import graph

    before, baseline = graph(previous)
    after, candidate = graph(selected)
    prior_marker = read_json((previous / "source_finalization.json").read_bytes())
    marker = read_json((selected / "source_finalization.json").read_bytes())
    iron.require(
        prior_marker["producer_native_inputs"]["reviewed_ingredient_profile"] == water.COMBINED_PROFILE
        and marker["producer_native_inputs"]["reviewed_ingredient_profile"] == iron.PROFILE,
        "different prior or current graph profile",
    )
    iron.require(before == after and baseline["members"] == candidate["members"], "changed graph body or original row")
    positions = iron.positions(coverage.read_bytes(), release.read_bytes(), marker["consumed_inputs"])
    cohort = {key for key, (provider, _, _) in after.items() if provider == 12}
    iron.require(cohort == positions.keys(), "original iron population differs")
    admitted = 0
    for key in cohort:
        _, endpoint, original = after[key]
        admitted += iron.owner_at(positions, key, read_json(original.encode()), endpoint) == iron.OWNER
    iron.require(admitted == 4, "different reviewed exact count")
    return {
        "ordinary_source_occurrences": len(after),
        "source_ids": len({number for number, _, _ in after.values()}),
        "source_iron_positions": len(cohort),
        "reviewed_exact_iron": admitted,
        "other_iron_positions": len(cohort) - admitted,
        "changed_graph_endpoints": 0,
        "baseline": baseline,
        "candidate": candidate,
        "native_claims_sha256": iron.CLAIMS_SHA,
        "supported_release_row_sha256": iron.ROW_SHA,
        "scope_includes_merged_archive": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    one = modes.add_parser("canary")
    full = modes.add_parser("compare")
    for mode in (one, full):
        mode.add_argument("previous", type=Path)
    one.add_argument("raw", type=Path)
    full.add_argument("selected", type=Path)
    for mode in (one, full):
        mode.add_argument("coverage", type=Path)
        mode.add_argument("release", type=Path)
    one.add_argument("--coordinate", default="mediadive.solution:1351#recipe/9")
    one.add_argument("--registry-selection", type=Path, help="verify the owner against both MIM downloads")
    args = parser.parse_args()
    result = (
        canary(args.previous, args.raw, args.coverage, args.release, args.coordinate, args.registry_selection)
        if args.mode == "canary"
        else compare(args.previous, args.selected, args.coverage, args.release)
    )
    print(json.dumps(result, indent=2, sort_keys=True))
