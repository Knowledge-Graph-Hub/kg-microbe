"""
Verify the native water evidence and ordinary graph delta for KG-Microbe #1988, 2026-12-09.

Canary reads the public MIM product and local provider files, and returns an identity-only receipt.
Compare verifies both finalized ordinary MediaDive graphs without exporting their original records.
"""

import argparse
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from kg_microbe.transform_utils.mediadive import reviewed_ingredient as jcm
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.utils.ingredient_bundle_contract import content_sha256, read_json
from scripts.adhoc.compare_ordinary_jcm_403_graphs import graph


def canary(coverage_path, raw, selected):
    """Resolve one authentic original item with the writer after checking all provider inputs."""
    data = coverage_path.read_bytes()
    snapshots = {water.ROLE: {"sha256": content_sha256(data)}}
    solutions = None
    for key, role in water.ORIGINAL_ROLES.items():
        original = (raw / f"{key}.json").read_bytes()
        snapshots[role] = {"sha256": content_sha256(original)}
        if key == "solutions":
            solutions = read_json(original)
    coordinates = water.positions(data, snapshots)
    solution, index = selected.split("#recipe/")
    source = solutions[solution.removeprefix("mediadive.solution:")]["recipe"][int(index) - 1]
    transform = SimpleNamespace(_reviewed_water_positions=coordinates)
    endpoint = MediaDiveTransform.standardize_compound_id(
        transform, str(source["compound_id"]), source["compound"], source_record=source, source_assertion_id=selected
    )
    water.require(endpoint == water.OWNER, "canary must be a supported original position")
    return {
        "source_coordinate": selected,
        "source_id": water.SOURCE,
        "endpoint": endpoint,
        "verified_inputs": snapshots,
        "native_claims_sha256": water.CLAIMS_SHA,
    }


def compare(previous, selected, coverage_path):
    """Compare finalized ordinary sources and require exactly the enrolled endpoint changes."""
    before, old = graph(previous)
    after, new = graph(selected)
    water.require(before.keys() == after.keys(), "different ordinary source occurrence set")
    marker = read_json((selected / "source_finalization.json").read_bytes())
    water.require(
        marker["producer_native_inputs"]["reviewed_ingredient_profile"] == water.PROFILE, "different selected producer"
    )
    coords = water.positions(coverage_path.read_bytes(), marker["consumed_inputs"])
    jcm.verify_directory(selected, jcm.positions(jcm.FILES[jcm.LEDGER_ROLE].read_bytes()), coords)
    changed = set()
    for locator, (provider, endpoint, raw) in after.items():
        old_provider, old_target, old_raw = before[locator]
        water.require((provider, raw) == (old_provider, old_raw), "changed original provider record")
        if endpoint != old_target:
            water.require(
                (provider, old_target, endpoint) == (4, water.SOURCE, water.OWNER), "unexpected endpoint transition"
            )
            changed.add(locator)
    water.require(
        changed == {key for key, (_, target) in coords.items() if target == water.OWNER}, "incorrect change set"
    )
    counts = Counter(target for _, target, _ in after.values())
    return {
        "scope": "ordinary MediaDive source",
        "scope_includes_merged_archive": False,
        "old": old,
        "selected": new,
        "source_ids": len({provider for provider, _, _ in after.values()}),
        "ingredient_occurrences": len(after),
        "changed_occurrences": len(changed),
        "unchanged_occurrences": len(after) - len(changed),
        "open_water_positions": counts[water.SOURCE],
        "reviewed_water_positions": counts[water.OWNER],
        "reviewed_jcm_positions": counts[jcm.OWNER],
        "external_water_disposition": "WITHHOLD",
        "coverage_sha256": water.COVERAGE_SHA,
        "native_claims_sha256": water.CLAIMS_SHA,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    one = modes.add_parser("canary")
    one.add_argument("coverage", type=Path)
    one.add_argument("raw", type=Path)
    one.add_argument("--coordinate", default="mediadive.solution:1176#recipe/8")
    full = modes.add_parser("compare")
    full.add_argument("previous", type=Path)
    full.add_argument("selected", type=Path)
    full.add_argument("coverage", type=Path)
    args = parser.parse_args()
    result = (
        canary(args.coverage, args.raw, args.coordinate)
        if args.mode == "canary"
        else compare(args.previous, args.selected, args.coverage)
    )
    print(json.dumps(result, indent=2, sort_keys=True))
