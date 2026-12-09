"""Verify one native material lookup or the full source endpoint delta for KG-Microbe #2035, 2026-12-09."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive import material_coordinates as material
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json


def digest(path):
    """Hash a whole source member without retaining its graph in memory."""
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def edges(directory):
    """Reopen one complete original or final MediaDive graph under its source receipt."""
    marker = read_json((directory / "source_finalization.json").read_bytes())
    path = directory / "edges.tsv"
    material.require(digest(path) == marker["members"]["edges.tsv"]["sha256"], "changed finalized edges")
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
            yield row


def readback(args):
    """Read authenticated source files, execute the maintained resolver, and verify the original row ledger."""
    m = material.MATERIAL
    marker = read_json((args.previous / "source_finalization.json").read_bytes())
    material.require(
        marker["producer_native_inputs"]["reviewed_ingredient_profile"] == iron.PROFILE,
        "different preceding source profile",
    )
    coverage, release = args.coverage.read_bytes(), args.release.read_bytes()
    snapshots = dict(marker["consumed_inputs"])
    snapshots[material.ROLE] = {"sha256": content_sha256(coverage)}
    snapshots[iron.RELEASE_ROLE] = {"sha256": content_sha256(release)}
    positions = material.positions(coverage, release, snapshots)
    if args.selected is None:
        raw_path = args.solutions
        solution_bytes = raw_path.read_bytes()
        material.require(
            content_sha256(solution_bytes) == snapshots["mediadive_solutions"]["sha256"],
            "different original solution inventory",
        )
        key = args.coordinate
        parent, n = key.split("#recipe/")
        original = read_json(solution_bytes)[parent.removeprefix("mediadive.solution:")]["recipe"][int(n) - 1]
        # The registered resolver only needs this verified selection for the enrolled compound branch.
        transform = MediaDiveTransform.__new__(MediaDiveTransform)
        transform._reviewed_material_positions = positions
        target = transform.standardize_compound_id(
            str(m.compound_id), original["compound"], source_record=original, source_assertion_id=key
        )
        material.require(target == m.graph_owner, "the canary is outside the reviewed cohort")
        found = [row for row in edges(args.previous) if row.get("source_assertion_id") == key]
        material.require(
            len(found) == 1
            and found[0]["object"] == m.baseline_endpoint
            and read_json(found[0]["source_record"].encode()) == original,
            "different prior occurrence",
        )
        return {
            "scope": "one_coordinate",
            "coordinate": key,
            "native_row_sha256": content_sha256(canonical_json(original)),
            "prior_endpoint": m.baseline_endpoint,
            "target": target,
            "coverage_sha256": material.COVERAGE_SHA,
            "claims_sha256": material.CLAIMS_SHA,
            "held": m.held,
        }
    current = read_json((args.selected / "source_finalization.json").read_bytes())
    material.require(
        current["producer_native_inputs"]["reviewed_ingredient_profile"] == material.PROFILE,
        "different selected profile",
    )
    material.require(
        current["consumed_inputs"][material.ROLE]["sha256"] == material.COVERAGE_SHA, "missing native scope capture"
    )
    expected, actual = Counter(), Counter()
    old_seen, seen = set(), set()
    approved = 0
    for row in edges(args.previous):
        key = row.get("source_assertion_id")
        if key in positions.keys():
            material.require(row["object"] == m.baseline_endpoint, "different enrolled original endpoint")
            target = positions.target(key, read_json(row["source_record"].encode()))
            approved += target == m.graph_owner
            row = {**row, "object": target}
        positions.observe_edge(row, old_seen)
        expected[content_sha256(canonical_json(row))] += 1
    for row in edges(args.selected):
        positions.observe_edge(row, seen)
        actual[content_sha256(canonical_json(row))] += 1
    material.require(
        approved == m.selected and old_seen == seen == positions.keys() and expected == actual,
        "different complete source rows, endpoint or denominator",
    )
    return {
        "scope": "full_physical_source",
        "source_id": m.source_id,
        "source_positions": len(seen),
        "selected": approved,
        "open": len(seen) - approved,
        "all_graph_rows": sum(actual.values()),
        "endpoint_changes": approved,
        "coverage_sha256": material.COVERAGE_SHA,
        "claims_sha256": material.CLAIMS_SHA,
        "held": m.held,
    }


def main():
    """Persist and reread the scoped evidence without distributing any source recipe contents."""
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("previous", "coverage", "release", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--solutions", type=Path)
    source.add_argument("--selected", type=Path)
    parser.add_argument("--coordinate", default="mediadive.solution:1176#recipe/2")
    args = parser.parse_args()
    result = readback(args)
    with args.output.open("x") as stream:
        stream.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    material.require(read_json(args.output.read_bytes()) == result, "failed readback")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
