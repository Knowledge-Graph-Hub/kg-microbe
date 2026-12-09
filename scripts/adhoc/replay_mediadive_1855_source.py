"""
Replay the full native KG-Microbe candidate and original MediaDive positions for #1986 (2026-12-08).

Inputs are the v2 MIM checkout, native interpreter, generated MIM package,
and original KG-Microbe MediaDive bulk directory. Output is a fresh private
selection, persisted KGM candidate, archived KGX projection and source ledger.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from kg_microbe.utils.ingredient_bundle_contract import canonical_json, read_json
from kg_microbe.utils.stable_source_candidate import (
    REGISTERED_OWNER_CONTRACT,
    StableSourceCandidate,
    _head,
    _Snapshots,
    producer_members,
)
from scripts.check_stable_mim_final_bundle import _graph

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "mediadive.ingredient:1855"
OWNER = "MIM.ingredient:0002625"
MIM_REVISION = "d737979fb5f76fcfca33c81f7add99a5c2aad4d0"
MIM_MANIFEST = "0efac0c2a90d2d8ca38b10746cd342a4f72c45e5e9c4119aec2f61b197d89c03"
REVIEW = "reports/mediadive_1855_source_identity_20261208/source-review.json"


def sha(path):
    """Fingerprint original bytes, including multiline and numeric fields."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(value, message):
    """Refuse changed inputs or an unproved material identity."""
    if not value:
        raise ValueError(message)


def save(path, value):
    """Create a single immutable local artifact."""
    with path.open("xb") as stream:
        stream.write(canonical_json(value) + b"\n")


def make_selection(root, package, python):
    """Bind an independently pinned source package to the actual native runtime and producer."""
    require(_head(root) == MIM_REVISION and sha(package / "manifest.json") == MIM_MANIFEST, "Unreviewed MIM package")
    return {
        "contract": REGISTERED_OWNER_CONTRACT,
        "mode": "candidate_only",
        "companion_mode": "absent/v1",
        "profile_sha256": sha(ROOT / "kg_microbe/profiles/stable_source_kgx_v1.yaml"),
        "mim_root": str(root),
        "mim_revision": MIM_REVISION,
        "producer_root": str(root),
        "producer_revision": MIM_REVISION,
        "producer_files": {name: sha(root / name) for name in producer_members(root)},
        "python": {
            "path": str(python),
            "realpath": str(python.resolve()),
            "sha256": sha(python.resolve()),
            "runtime": json.loads((package / "producer.json").read_bytes())["runtime"],
        },
        "source_review": {"path": REVIEW, "sha256": sha(root / REVIEW)},
        "source_output": {"path": str(package.relative_to(root)), "manifest_sha256": MIM_MANIFEST},
        "companion_review": None,
        "companion_output": None,
        "lineage": None,
    }


def observed_rows(path, expected_sha256):
    """Authenticate the whole frozen dictionary before comparing any original occurrence."""
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected_sha256, "Original full solution dictionary differs")
    result = {}
    for key, solution in read_json(raw).items():
        require(key == str(solution["id"]), "Outer and inner solution identifiers disagree")
        for position, row in enumerate(solution.get("recipe", []), 1):
            if row.get("compound_id") == 1855:
                locator = f"mediadive.solution:{key}#recipe/{position}"
                require(locator not in result, "Duplicate original solution coordinate")
                result[locator] = hashlib.sha256(canonical_json(row)).hexdigest()
    return result


def replay(args):
    """Return the reproducible native graph and ledger readback."""
    args.output = args.output.resolve()
    require(not args.output.exists(), "Use a fresh output directory")
    args.output.mkdir(parents=True)
    selection = args.output / "selection.json"
    save(selection, make_selection(args.mim_root, args.package, args.python))
    candidate = StableSourceCandidate(selection, selection_sha256=sha(selection))
    persisted_pin = candidate.export_candidate(args.output / "candidate")
    graph = _graph(candidate, args.output, _Snapshots())
    payload = candidate.payload()
    (case,) = payload["source_decisions"]
    (claim,) = payload["claims"]
    owner = case["binding"]["object_id"]
    name = claim["object_label"]
    require(
        case["disposition"] == "SUPPORTED"
        and claim["original_subject_id"] == SOURCE
        and claim["object_id"] == OWNER
        and name == "JCM 403 vitamin solution"
        and "subject_label" not in claim
        and candidate.resolve_source(SOURCE) == OWNER,
        "Native consumer identity or label differs",
    )
    withheld = [row for row in payload["external_withheld"] if row["subject_id"] == owner]
    require(
        len(withheld) == 2 and not any(row["subject_id"] == owner for row in payload["external_supported"]),
        "Owner's external dispositions changed",
    )
    evidence_path = Path(REVIEW).with_name("provider-evidence.json")
    manifest_inputs = payload["provenance"]["source_manifest"]["inputs"]
    evidence = (args.mim_root / evidence_path).read_bytes()
    require(
        hashlib.sha256(evidence).hexdigest() == manifest_inputs[evidence_path.as_posix()],
        "Provider evidence differs from the native review",
    )
    solution_pin = read_json(evidence)["upstream_file_sha256"]["solutions.json"]
    original = observed_rows(args.raw / "solutions.json", solution_pin)
    occurrences = case["payload"]["occurrences"]
    ledger = []
    for occurrence in occurrences:
        row = occurrence["row"]
        locator = f"{row['solution_id']}#recipe/{row['recipe_position']}"
        require(
            row["source_id"] == SOURCE and original.get(locator) == row["complete_source_row_sha256"],
            "Original occurrence differs",
        )
        require(
            candidate.resolve_source(SOURCE, occurrence_position=occurrence["position"]) == OWNER,
            "Native position lookup differs",
        )
        ledger.append((locator, SOURCE, OWNER, name, original[locator]))
    require(len(original) == len(ledger) == len({row[0] for row in ledger}) == 11, "Source scope differs")
    with (args.output / "source-ledger.tsv").open("x", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("source_assertion_id", "source_id", "kgm_id", "name", "complete_source_row_sha256"))
        writer.writerows(ledger)
    nodes, edges = candidate.graph_rows()
    names = {node["id"]: node.get("name") for node in nodes if node["id"] in (SOURCE, OWNER)}
    require(set(names) == {SOURCE, OWNER} and not names[SOURCE] and names[OWNER] == name, "KGX display conflict")
    require(
        sum((row["subject"], row["predicate"], row["object"]) == (SOURCE, "skos:exactMatch", OWNER) for row in edges)
        == 1,
        "KGX source edge missing",
    )
    require(
        not any(row["subject"] == OWNER and row["object"] in {x["object_id"] for x in withheld} for row in edges),
        "Withheld external assertion gained an active edge",
    )
    candidate.verify_current()
    save(
        args.output / "readback.json",
        {
            "kgm_revision": _head(ROOT),
            "mim_revision": MIM_REVISION,
            "native_manifest_sha256": MIM_MANIFEST,
            "original_solutions_sha256": solution_pin,
            "persisted_kgm_candidate_sha256": persisted_pin,
            "source_id": SOURCE,
            "owner": OWNER,
            "qualified_name": name,
            "source_node_name": names[SOURCE],
            "reviewed_original_positions": len(ledger),
            "source_ledger_sha256": sha(args.output / "source-ledger.tsv"),
            "withheld_external_for_owner": len(withheld),
            "native_consumer_exit_code": candidate.native_execution["exit_status"],
            "private_kgx": graph,
            "complete_ordinary_graph": False,
            "production_authorized": False,
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("mim-root", "package", "python", "raw", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    replay(parser.parse_args())
