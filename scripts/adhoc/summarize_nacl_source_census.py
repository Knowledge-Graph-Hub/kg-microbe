"""
Summarize the ordinary NaCl source census without provider rows (KG #2121, 2026-12-09).

Inputs are the native check-ingredient-release report and the retained v5 summary.
Output verifies comparable original inputs, counts and the remaining release blockers.
"""

import argparse
import json
from pathlib import Path

from kg_microbe.transform_utils.mediadive import input_manifest
from kg_microbe.utils.ingredient_bundle_contract import content_sha256, read_json
from scripts.adhoc.prepare_nacl_successor_inputs import MARKER, V5, require, write


def summarize(census, previous):
    """Compare the native counts with v5 while retaining the source and registry pins."""
    raw, old_raw = census.read_bytes(), previous.read_bytes()
    report, old = read_json(raw), read_json(old_raw)
    require(old["source_finalization_sha256"] == MARKER, "different preceding source summary")
    require(old["ingredient_input_manifest_sha256"] == V5, "different preceding manifest")
    manifest_sha = report["ingredient_input_manifest"]["sha256"]
    enrolled = input_manifest.registered(manifest_sha)
    require(
        next(row for row in enrolled["materials"] if row["compound_id"] == 43)["selected"] == 1582, "different scope"
    )
    direct = {key: report["mediadive"][key] for key in old["direct"]}
    nested = {key: report["mediadive_nested_solutions"][key] for key in old["nested"]}
    require(direct["occurrences"] == old["direct"]["occurrences"], "changed original direct denominator")
    require(nested == old["nested"], "changed nested material coverage")
    retained_pair = {key: report["mim_download_pair"][key] for key in old["mim_download_pair"]}
    require(retained_pair == old["mim_download_pair"], "different actual MIM download pair")
    before = old["direct"]["occurrences_by_identity_evidence"]
    after = direct["occurrences_by_identity_evidence"]
    expected = dict(before)
    expected["reviewed_permanent_mim"] += 1581
    expected["missing_current_source_identity_review"] -= 1581
    require(after == expected, "unexpected direct ingredient coverage change")
    accepted = sum(after[key] for key in ("reviewed_permanent_mim", "reviewed_exact_same_material"))
    accepted += nested["reviewed_whole_material_occurrences"]
    total = direct["occurrences"] + nested["occurrences"]
    require(report["mediadive_recipe_ingredient_occurrences"] == total, "inconsistent native denominator")
    return {
        "native_census_sha256": content_sha256(raw),
        "previous_summary_sha256": content_sha256(old_raw),
        "source_finalization_sha256": report["source_finalization_sha256"],
        "source_fingerprint_sha256": report["source_fingerprint_sha256"],
        "kgm_gate_revision": report["kgm_gate_revision"],
        "kgm_producer_checkout_revision": report["kgm_producer_checkout_revision"],
        "ingredient_input_manifest_sha256": manifest_sha,
        "mim_download_pair": report["mim_download_pair"],
        "direct": direct,
        "nested": nested,
        "combined": {"occurrences": total, "accepted": accepted, "remaining_open": total - accepted},
        "newly_supported": 1581,
        "nacl_selected": 1582,
        "nacl_retained_control": 1,
        "nacl_remaining_open": 72,
        "source_members": report["source_members"],
        "production_ready": report["production_ready"],
        "archive": report["archive"],
        "blockers": report["blockers"],
    }


def main():
    """Persist the verified aggregate once, without publishing original source rows."""
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("census", "previous", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    result = summarize(args.census, args.previous)
    write(args.output, (json.dumps(result, indent=2, sort_keys=True) + "\n").encode())
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
