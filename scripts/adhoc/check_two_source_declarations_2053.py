"""
Check M5's retained MediaDive and ChEBI graph files for the source-closure rehearsal in #2053, 2026-12-09.

Input is four original, pre-merge TSVs. Output is a small aggregate JSON receipt with their enrolled digests.
"""

import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.utils.source_finalization import SourceFinalizationRequired

PINS = {
    "mediadive_nodes": "52b828d951a4be6c7c733c9de2777d21de70240e7a9376102cd1402600d07948",
    "mediadive_edges": "470ff6c8f623be5f3fd21931e1f193e59c1b7f361395b41ad3e5cfbd423196a1",
    "chebi_nodes": "02024ca0a29cafaac16b43a06a786edd0368a8a646b75ab1002b6239c1219f60",
    "chebi_edges": "9a74dd1a3d92a5f82fd7361c58d1ba971abde1f8ebb5c8f2ed0c77990544e1e1",
}
PROTECTED = ("NCBITaxon:", "GO:", "CHEBI:", "MICRO:", "OBI:", "gold:")
BLOCKER = "CHEBI:60004"


def original_rows(guard, path, role):
    """Read KGX rows from the exact captured bytes whose original SHA-256 was checked."""
    payload = guard.capture(path, retain=True)
    if hashlib.sha256(payload).hexdigest() != PINS[role]:
        raise SourceFinalizationRequired("Different original graph bytes for " + role)
    with io.TextIOWrapper(io.BytesIO(payload), encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise SourceFinalizationRequired(f"{path}: missing or duplicate TSV header")
        for line, row in enumerate(reader, 2):
            if None in row or None in row.values():
                raise SourceFinalizationRequired(f"{path}:{line}: malformed TSV field count")
            yield row


def scan(paths):
    """Count referenced IDs and original declarations cumulatively over the two registered contributors."""
    guard = SourceAdmission()
    nodes, informative, referenced = set(), set(), set()
    results = {}
    for source in ("mediadive", "chebi"):
        predicates = Counter()
        detail = []
        nodes_role = source + "_nodes"
        for row in original_rows(guard, paths[nodes_role], nodes_role):
            identifier = row["id"]
            nodes.add(identifier)
            if row.get("name") or row.get("category") not in {None, "", "biolink:NamedThing"}:
                informative.add(identifier)
            if identifier == BLOCKER:
                detail.append({"name": row["name"], "category": row["category"]})
        edges_role = source + "_edges"
        for row in original_rows(guard, paths[edges_role], edges_role):
            endpoints = (row["subject"], row["object"])
            referenced.update(endpoints)
            if BLOCKER in endpoints:
                predicates[row["predicate"]] += 1
        protected = {identifier for identifier in referenced if identifier.startswith(PROTECTED)}
        unresolved = sorted(protected - informative)
        results[source] = {
            "cumulative_referenced_without_a_node": len(referenced - nodes),
            "cumulative_protected_without_a_name_or_type": len(unresolved),
            "cumulative_unresolved_by_namespace": dict(
                Counter(identifier.partition(":")[0] for identifier in unresolved)
            ),
            "first_cumulative_unresolved": unresolved[:1],
            "source_mixture_references_by_predicate": dict(predicates),
            "source_mixture_declarations": detail,
        }
    guard.verify()
    return {"scope": "original_graph_inputs_before_merge", "sha256": PINS, "by_added_graph_source": results}


def main():
    """Write a fresh physical readback after the original member hashes and graph rows are checked."""
    parser = argparse.ArgumentParser(description=__doc__)
    for role in PINS:
        parser.add_argument("--" + role.replace("_", "-"), required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = vars(parser.parse_args())
    output = args.pop("output")
    result = scan(args)
    with output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, sort_keys=True, indent=2) + "\n")
    if json.loads(output.read_bytes()) != result:
        raise ValueError("Saved declaration receipt differs")


if __name__ == "__main__":
    main()
