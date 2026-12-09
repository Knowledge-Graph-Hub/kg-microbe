"""
Reopen one ordinary source's ingredient manifest and MIM registry for KG-Microbe #2037, 2026-12-09.

Inputs are the physical source_finalization.json, its registered public manifest SHA and the original
MIM registry selection.json. Output is an aggregate, source-scoped evidence receipt.
"""

import argparse
import json
from pathlib import Path

from kg_microbe import ingredient_release_acceptance as gate


def verify(marker_path, registry_path, expected_manifest):
    """Authenticate actual provider, material and registry inputs through the ordinary census reader."""
    guard = gate.SourceAdmission()
    marker_bytes = guard.capture(marker_path, retain=True)
    marker = gate.read_json(marker_bytes)
    snapshots = marker["consumed_inputs"]
    profile = marker["producer_native_inputs"]["reviewed_ingredient_profile"]
    gate.require(marker["source"] == "mediadive" and profile == gate.input_manifest.PROFILE, "Different source profile")
    gate.require(snapshots[gate.input_manifest.ROLE]["sha256"] == expected_manifest, "Different selected manifest")
    for provider, expected in gate.ORIGINAL.items():
        observed = snapshots[provider]
        gate.require(
            observed["sha256"] == guard.capture(Path(observed["path"]))["sha256"] == expected, "Different provider"
        )
    reviewed, owners, receipt, bindings = gate.load_registry_release(registry_path.resolve(strict=True))
    for role, binding in bindings.items():
        gate.require(
            guard.capture(Path(binding["path"]))["sha256"] == binding["sha256"], "Different registry input " + role
        )
    cohort = gate.material.read_recorded(profile, snapshots, guard)
    evidence = gate.manifest_evidence(profile, snapshots, guard, reviewed, receipt, cohort)["ingredient_input_manifest"]
    exact = gate.unambiguous_exact(reviewed.supported_rows, reviewed.withheld_rows)
    for enrollment in cohort.enrollments():
        gate.verify_material_registry(reviewed, owners, receipt, exact, enrollment)
    guard.verify()
    return {
        "scope": "finalized_source_manifest_and_registry_inputs",
        "source_finalization_sha256": gate.content_sha256(marker_bytes),
        "ingredient_input_manifest": evidence,
        "registered_mim_owners": len(owners),
        "supported_sssom_rows": len(reviewed.supported_rows),
        "withheld_sssom_rows": len(reviewed.withheld_rows),
        "original_material_coordinates": len(cohort.keys()),
    }


def main():
    """Persist and independently parse one fresh receipt after native admission has completed."""
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source_finalization", type=Path)
    cli.add_argument("registry_selection", type=Path)
    cli.add_argument("manifest_sha256")
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    result = verify(args.source_finalization, args.registry_selection, args.manifest_sha256)
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, sort_keys=True, indent=2) + "\n")
    gate.require(gate.read_json(args.output.read_bytes()) == result, "Different physical receipt")


if __name__ == "__main__":
    main()
