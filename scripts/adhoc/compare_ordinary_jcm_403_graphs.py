"""
Compare both finalized ordinary MediaDive source graphs for #1993 (2026-12-08).

Read the prior and selected source directories with their two physical graph
members. Print an identifier-only denominator, the exact number of changed
positions, and per-member hashes. Every other ingredient endpoint and each
complete original source record must agree.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from kg_microbe.transform_utils.mediadive import reviewed_ingredient as review
from kg_microbe.utils.ingredient_bundle_contract import read_json
from scripts.adhoc.check_ordinary_mediadive_1855 import sha, tsv


def graph(directory):
    """Verify both finalized graph files and index their original ingredient assertions by locator."""
    marker = directory / "source_finalization.json"
    report = read_json(marker.read_bytes())
    for member in ("nodes.tsv", "edges.tsv"):
        path = directory / member
        review.require(
            report["members"][member] == {"sha256": sha(path), "bytes": path.stat().st_size}, "changed " + member
        )
    rows = {}
    for edge in tsv(directory / "edges.tsv"):
        if edge["predicate"] != "biolink:has_part" or not edge.get("source_record"):
            continue
        original = read_json(edge["source_record"].encode())
        if original.get("compound_id") is None:
            continue
        locator = edge["source_assertion_id"]
        review.require(locator not in rows, "repeated ingredient position")
        rows[locator] = (original["compound_id"], edge["object"], edge["source_record"])
    return rows, {"source_finalization_sha256": sha(marker), "members": report["members"]}


def compare(previous, selected):
    """Check the whole population for unexpected endpoint or source-row substitutions."""
    left, old = graph(previous)
    right, new = graph(selected)
    review.require(left.keys() == right.keys(), "changed ingredient occurrence set")
    ledger = review.positions(review.FILES[review.LEDGER_ROLE].read_bytes())
    review.verify_directory(selected, ledger)
    changes = set()
    by_source = {}
    for locator, (provider, endpoint, raw) in right.items():
        old_provider, old_endpoint, old_raw = left[locator]
        review.require((provider, raw) == (old_provider, old_raw), "changed source record")
        by_source.setdefault(provider, set()).add(endpoint)
        if old_endpoint != endpoint:
            review.require(
                (provider, old_endpoint, endpoint) == (1855, review.SOURCE, review.OWNER), "unexpected endpoint change"
            )
            changes.add(locator)
    review.require(changes == set(ledger), "changed positions differ from reviewed source ledger")
    status = Counter()
    for provider, endpoints in by_source.items():
        if endpoints == {f"mediadive.ingredient:{provider}"}:
            status["provider_only"] += 1
        elif endpoints == {review.OWNER}:
            status["reviewed_jcm_stock"] += 1
        else:
            status["other_existing_endpoint"] += 1
    return {
        "scope": "ordinary MediaDive source",
        "complete_kg_microbe_archive": False,
        "ingredient_occurrences": len(right),
        "ingredient_source_ids": len(by_source),
        "selected_source_id_outcomes": dict(status),
        "changed_source_ids": 1,
        "changed_occurrences": len(changes),
        "unchanged_occurrences": len(right) - len(changes),
        "source_id": review.SOURCE,
        "new_endpoint": review.OWNER,
        "previous": old,
        "selected": new,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("selected", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.previous, args.selected), indent=2, sort_keys=True))
