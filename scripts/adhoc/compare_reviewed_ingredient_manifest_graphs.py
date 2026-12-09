"""Compare original and successor finalized MediaDive graph rows for KG-Microbe #2037, 2026-12-09."""

import argparse
import csv
import io
import json
from collections import Counter
from pathlib import Path

from kg_microbe.transform_utils.mediadive import input_manifest as roster
from kg_microbe.transform_utils.mediadive import material_coordinates as material
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json


def selected(directory, pinned):
    """Open the exact physical source marker, manifest, coverage and candidate mapping archive."""
    marker = read_json((directory / "source_finalization.json").read_bytes())
    refs = marker["consumed_inputs"]
    body = Path(refs[roster.ROLE]["path"]).read_bytes()
    roster.require(content_sha256(body) == refs[roster.ROLE]["sha256"] == pinned, "different selected manifest")
    spec = roster.document(body)
    roster.validate_snapshots(spec, refs, pinned)
    bodies = {role: Path(refs[role]["path"]).read_bytes() for role in spec["artifacts"]}
    bodies[roster.ROLE] = body
    roster.verify_bodies(bodies)
    return marker, spec, material.selected_positions(spec, bodies, refs)


def graph_rows(directory, marker, name):
    """Compare counted physical TSV bytes to the finalized source member before reading rows."""
    path = directory / name
    body = path.read_bytes()
    roster.require(content_sha256(body) == marker["members"][name]["sha256"], "different physical graph member")
    with io.TextIOWrapper(io.BytesIO(body), encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)


def compare(old, new, old_digest, new_digest):
    """Require the complete graph delta to equal the newly approved original-material positions and owner nodes."""
    left, prior, previous = selected(old, old_digest)
    right, after, current = selected(new, new_digest)
    for key in ("provider_inputs", "release"):
        roster.require(prior[key] == after[key], "different provider or mapping release")
    roster.require(all(after["artifacts"].get(k) == v for k, v in prior["artifacts"].items()), "previous input changed")
    roster.require(all(entry in after["materials"] for entry in prior["materials"]), "previous enrollment changed")
    added = [cur for cur in current.enrollments() if previous.for_source(cur.source_id) is None]
    added_scopes = {cur.graph_owner: current.for_source(cur.source_id) for cur in added}
    locators = {key: scope for scope in added_scopes.values() for key in scope.keys()}
    old_edges, new_edges = Counter(), Counter()
    seen, updates = set(), Counter()
    for row in graph_rows(old, left, "edges.tsv"):
        key = row.get("source_assertion_id")
        scope = locators.get(key)
        if scope is not None:
            roster.require(
                key not in seen and row["object"] == scope.enrollment.baseline_endpoint, "different prior endpoint"
            )
            seen.add(key)
            target = scope.target(key, read_json(row["source_record"].encode()))
            if target != row["object"]:
                updates[target] += 1
                row = {**row, "object": target}
        old_edges[content_sha256(canonical_json(row))] += 1
    for row in graph_rows(new, right, "edges.tsv"):
        new_edges[content_sha256(canonical_json(row))] += 1
    roster.require(seen == set(locators) and old_edges == new_edges, "incomplete original, reviewed or unchanged edge")
    expected = {cur.graph_owner: cur.selected for cur in added}
    roster.require(updates == expected, "different accepted material coordinates")
    old_nodes = Counter(content_sha256(canonical_json(row)) for row in graph_rows(old, left, "nodes.tsv"))
    new_nodes, new_owners = Counter(), Counter()
    for row in graph_rows(new, right, "nodes.tsv"):
        scope = added_scopes.get(row["id"])
        if scope is None:
            new_nodes[content_sha256(canonical_json(row))] += 1
        else:
            new_owners[row["id"]] += scope.observe_node(row)
    roster.require(
        old_nodes == new_nodes and new_owners == dict.fromkeys(expected, 1), "unrelated graph node difference"
    )
    return {
        "old_input_manifest_sha256": old_digest,
        "new_input_manifest_sha256": new_digest,
        "graph_edges": sum(new_edges.values()),
        "previous_graph_nodes": sum(old_nodes.values()),
        "new_graph_nodes": sum(new_nodes.values()) + sum(new_owners.values()),
        "added_owner_nodes": sorted(new_owners),
        "changed_endpoints": dict(updates),
        "additional_source_positions": len(locators),
        "additional_source_open": len(locators) - sum(updates.values()),
        "graph_file_hashes": {name: right["members"][name]["sha256"] for name in ("nodes.tsv", "edges.tsv")},
    }


def main():
    """Write an exclusive, read-back comparison without exposing recipe rows."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("previous", "current", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    for name in ("previous-sha", "current-sha"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    result = compare(args.previous, args.current, args.previous_sha, args.current_sha)
    with args.output.open("x") as stream:
        stream.write(json.dumps(result, sort_keys=True, indent=2) + "\n")
    roster.require(read_json(args.output.read_bytes()) == result, "comparison failed readback")


if __name__ == "__main__":
    main()
