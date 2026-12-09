"""
Read one actual KG-local exact mapping and its native release-gate classifications.

2026-12-09, KG-Microbe #2075. Inputs are the authenticated registry
source output and original #2071 census. Output is one chemical-identity canary.
"""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path

from kg_microbe import ingredient_release_acceptance as gate
from kg_microbe.transform_utils.mim_registry.graph import external_target
from kg_microbe.utils.stable_ingredient_kgx import stable_graph_id
from scripts.mim_reviewed_release import row_sha256

MARKER = "09b622a65249eabcc789b82190c8c6843b4ef654d1340cf5bf2de7b325a5d030"
CENSUS = "0c3960c01fb0cc2559c7dfdd21461b58ac37f51ff01b886626cced8e92b9fc47"
ROW = "b0cfe4f13d694441c8e29cabf4f3ff279bbb6434ef05c013d6df1edece4acd21"
SUBJECT = "MIM:0000687"
TARGET = "kgmicrobe.ingredient:cholesterol_lipid_concentrate"


def checked(path, expected):
    """Authenticate the same physical bytes used in the canary."""
    body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != expected:
        raise ValueError(f"Different original bytes: {path.name}")
    return body


def canary(directory, census_path):
    """Check one registered local mapping and distinguish conditional from observed status."""
    marker = json.loads(checked(directory / "source_finalization.json", MARKER))
    census = json.loads(checked(census_path, CENSUS))
    projected = stable_graph_id(SUBJECT)

    def rows(name):
        body = checked(directory / name, marker["members"][name]["sha256"])
        return csv.DictReader(io.StringIO(body.decode(), newline=""), delimiter="\t", quoting=csv.QUOTE_NONE)

    owners = [r for r in rows("nodes.tsv") if r["id"] == projected]
    if len(owners) != 1 or owners[0]["ingredient_record_kind"] != "registry_owner":
        raise ValueError("Expected a single native ingredient owner declaration")
    native = []
    for edge in rows("edges.tsv"):
        if (edge["subject"], edge["predicate"], edge["object"]) == (projected, "skos:exactMatch", TARGET):
            raise ValueError("Unexpected active local mapping edge")
        if edge["object"] != projected or edge["predicate"] != "biolink:related_to":
            continue
        evidence = json.loads(edge["ingredient_assertion_json"])
        if evidence["row"]["object_id"] == TARGET:
            native.append(evidence)
    if len(native) != 1:
        raise ValueError("Expected one native local-target evidence row")
    evidence = native[0]
    row, decision = evidence["row"], evidence["decision"]
    if not (
        row_sha256(row) == decision["row_sha256"] == ROW
        and row["subject_id"] == SUBJECT
        and row["predicate_id"] == "skos:exactMatch"
        and decision["disposition"] == "SUPPORTED"
        and evidence["projection"] == "evidence_only"
    ):
        raise ValueError("The physically recorded assertion or its scope differs")
    exact = gate.unambiguous_exact([row], [])
    actual = [r for r in census["curation_rows"] if r["source_id"] == "mediadive.ingredient:1451"]
    if len(actual) != 1 or actual[0] != {
        "source_id": "mediadive.ingredient:1451",
        "endpoint": TARGET,
        "emitted_kind": "kg_local",
        "identity_evidence": "missing_current_source_identity_review",
        "occurrences": 1,
    }:
        raise ValueError("The source occurrence lost its original evidence status")
    return {
        "current_occurrence": actual[0],
        "registry_owner": projected,
        "mapping_sha256": ROW,
        "original_mapping_position": decision["source_position"],
        "projection": evidence["projection"],
        "registered_external_target": external_target(TARGET),
        "actual_gate_without_occurrence_review": gate.identity_status(None, TARGET, exact, {projected}),
        "conditional_gate_if_occurrence_owner_were_reviewed": gate.identity_status(
            projected, TARGET, exact, {projected}
        ),
        "new_source_reviews": 0,
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("registry_output", type=Path)
    cli.add_argument("original_census", type=Path)
    args = cli.parse_args()
    print(json.dumps(canary(args.registry_output, args.original_census), indent=2, sort_keys=True))
