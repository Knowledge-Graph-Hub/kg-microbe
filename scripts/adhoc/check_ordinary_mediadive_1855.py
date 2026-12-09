"""
Check the actual ordinary M5 graph against the native v2 source ledger for KGM #1986 (2026-12-08).

Inputs are the finalized MediaDive transform directory, the exact ordinary
successor graph receipt and the v2 replay's receipt and 11-row ledger.
Print the ordinary baseline and which exact positions still need projection.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from kg_microbe.utils.ingredient_bundle_contract import canonical_json, read_json
from scripts.adhoc.replay_mediadive_1855_source import OWNER, SOURCE, require, sha


def tsv(path):
    """Stream literal finalized KGX or an ordinary TSV ledger, retaining embedded JSON evidence."""
    with path.open(encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)


def check(directory, receipt, candidate):
    """Validate original inputs and all referenced graph and ledger members before the comparison."""
    replay = read_json((candidate / "readback.json").read_bytes())
    readback = read_json(receipt.read_bytes())
    finalized = directory / "source_finalization.json"
    require(sha(finalized) == readback["native_finalization_sha256"], "Ordinary finalization receipt differs")
    report = read_json(finalized.read_bytes())
    require(
        report["source"] == "mediadive" and report["members"] == readback["graph_files"],
        "Wrong ordinary MediaDive member list",
    )
    for name in ("nodes.tsv", "edges.tsv"):
        path = directory / name
        require(
            report["members"][name] == {"bytes": path.stat().st_size, "sha256": sha(path)},
            "Ordinary graph member differs",
        )
    require(
        report["consumed_inputs"]["mediadive_solutions"]["sha256"] == replay["original_solutions_sha256"],
        "The graph and review used different original solutions",
    )
    ledger_path = candidate / "source-ledger.tsv"
    require(sha(ledger_path) == replay["source_ledger_sha256"], "The candidate ledger changed")
    ledger = {row["source_assertion_id"]: row for row in tsv(ledger_path)}
    require(len(ledger) == replay["reviewed_original_positions"] == 11, "Unexpected selected scope")
    endpoints = {}
    for row in tsv(directory / "edges.tsv"):
        locator = row.get("source_assertion_id")
        if row["predicate"] != "biolink:has_part" or not row.get("source_record"):
            continue
        original = read_json(row["source_record"].encode())
        if original.get("compound_id") != 1855:
            require(locator not in ledger, "Reviewed coordinate has another original compound")
            continue
        require(locator in ledger and locator not in endpoints, "Extra or repeated ordinary coordinate")
        require(row["subject"] + "#recipe/" == locator.rsplit("/", 1)[0] + "/", "Wrong ordinary solution subject")
        reviewed = ledger[locator]
        require(
            reviewed["source_id"] == SOURCE
            and reviewed["kgm_id"] == OWNER
            and hashlib.sha256(canonical_json(original)).hexdigest() == reviewed["complete_source_row_sha256"],
            "Ordinary assertion differs from the full reviewed source row",
        )
        endpoints[locator] = row["object"]
    require(set(endpoints) == set(ledger), "Missing ordinary reviewed coordinate")
    declarations = [row for row in tsv(directory / "nodes.tsv") if row["id"] in {SOURCE, OWNER}]
    return {
        "ordinary_revision": readback["kgm_commit"],
        "native_finalization_sha256": sha(finalized),
        "ordinary_graph_readback_sha256": sha(receipt),
        "source_ledger_sha256": sha(ledger_path),
        "source_id": SOURCE,
        "reviewed_owner": OWNER,
        "reviewed_positions": len(endpoints),
        "ordinary_endpoint_counts": {
            target: list(endpoints.values()).count(target) for target in sorted(set(endpoints.values()))
        },
        "ordinary_declarations": [
            {key: row.get(key, "") for key in ("id", "name", "synonym", "xref")} for row in declarations
        ],
        "ordinary_positions_at_reviewed_owner": sum(value == OWNER for value in endpoints.values()),
        "complete_ordinary_graph": False,
        "production_authorized": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("directory", "ordinary_receipt", "candidate"):
        parser.add_argument(field, type=Path)
    args = parser.parse_args()
    print(json.dumps(check(args.directory, args.ordinary_receipt, args.candidate), indent=2, sort_keys=True))
