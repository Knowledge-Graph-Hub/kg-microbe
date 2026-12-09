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


def canary(coverage_path, raw, selected, additional_coverage=None):
    """Resolve one authentic original item with the writer after checking all provider inputs."""
    data = coverage_path.read_bytes()
    snapshots = {water.ROLE: {"sha256": content_sha256(data)}}
    additional = additional_coverage.read_bytes() if additional_coverage else None
    if additional is not None:
        snapshots[water.ADDITIONAL_ROLE] = {"sha256": content_sha256(additional)}
    solutions = None
    for key, role in water.ORIGINAL_ROLES.items():
        original = (raw / f"{key}.json").read_bytes()
        snapshots[role] = {"sha256": content_sha256(original)}
        if key == "solutions":
            solutions = read_json(original)
    coordinates = water.positions(data, snapshots, additional_data=additional)
    solution, index = selected.split("#recipe/")
    source = solutions[solution.removeprefix("mediadive.solution:")]["recipe"][int(index) - 1]
    transform = SimpleNamespace(_reviewed_water_positions=coordinates)
    endpoint = MediaDiveTransform.standardize_compound_id(
        transform, str(source["compound_id"]), source["compound"], source_record=source, source_assertion_id=selected
    )
    water.require(endpoint == water.OWNER, "canary must be a supported original position")
    if additional is not None:
        water.require(
            water.target(water.positions(data), selected, source) == water.SOURCE, "expected a newly reviewed position"
        )
    return {
        "source_coordinate": selected,
        "source_id": water.SOURCE,
        "endpoint": endpoint,
        "verified_inputs": snapshots,
        "native_claims_sha256": water.CLAIMS_SHA,
        **({"additional_claims_sha256": water.ADDITIONAL_CLAIMS_SHA} if additional is not None else {}),
    }


def compare(previous, selected, coverage_path, additional_coverage=None):
    """Compare finalized ordinary sources and require exactly the enrolled endpoint changes."""
    before, old = graph(previous)
    after, new = graph(selected)
    water.require(before.keys() == after.keys(), "different ordinary source occurrence set")
    marker = read_json((selected / "source_finalization.json").read_bytes())
    data = coverage_path.read_bytes()
    additional = additional_coverage.read_bytes() if additional_coverage else None
    prior_selected = set()
    expected_profile = water.PROFILE
    if additional is not None:
        expected_profile = water.COMBINED_PROFILE
        control = read_json((previous / "source_finalization.json").read_bytes())
        water.require(
            control["producer_native_inputs"]["reviewed_ingredient_profile"] == water.PROFILE,
            "wrong earlier source profile",
        )
        old_coordinates = water.positions(data, control["consumed_inputs"])
        jcm.verify_directory(previous, jcm.positions(jcm.FILES[jcm.LEDGER_ROLE].read_bytes()), old_coordinates)
        prior_selected = {key for key, (_, endpoint) in old_coordinates.items() if endpoint == water.OWNER}
    water.require(
        marker["producer_native_inputs"]["reviewed_ingredient_profile"] == expected_profile,
        "different selected producer",
    )
    coords = water.positions(data, marker["consumed_inputs"], additional_data=additional)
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
        changed == {key for key, (_, target) in coords.items() if target == water.OWNER} - prior_selected,
        "incorrect change set",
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
        **(
            {
                "additional_coverage_sha256": water.ADDITIONAL_COVERAGE_SHA,
                "additional_claims_sha256": water.ADDITIONAL_CLAIMS_SHA,
            }
            if additional is not None
            else {}
        ),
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
    for mode in (one, full):
        mode.add_argument("--additional-coverage", type=Path)
    args = parser.parse_args()
    result = (
        canary(args.coverage, args.raw, args.coordinate, args.additional_coverage)
        if args.mode == "canary"
        else compare(args.previous, args.selected, args.coverage, args.additional_coverage)
    )
    print(json.dumps(result, indent=2, sort_keys=True))
