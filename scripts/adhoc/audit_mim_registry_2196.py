"""
Audit exact MIM source continuity for KG-Microbe issue #2196 (2026-12-11).

Inputs: two immutable source archives, the exact 55f release pin and loose package.
Output: a portable JSON receipt of native identity/science checks and owner partitions.
This calls existing read-only validators; it does not construct or publish a graph.
Summary mode reads an existing receipt and writes counts and canonical ID roster hashes.
"""

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

OLD_COMMIT = "783620bbf7b891aca8e849891b40f255c98f6e98"
OLD_ARCHIVE = "6d2bd025582b894e0db3bfcadc6ac7a6f8b6c83403daa0ae7a41e46978f04260"
NEW_COMMIT = "55f29309edbf171d7c8c47bb3bb63c5689473a36"
NEW_ARCHIVE = "c2d80ac150ea1f002b330a5ae4d1392fd6982a4e810b61a9a144ce1082dedc26"


def file_sha(path):
    """Stream one exact artifact without loading archive bytes into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def native_inventory(path, commit, expected):
    """Authenticate original bytes and apply the maintained native record validators."""
    from kg_microbe.transform_utils.mim_registry import download_pair, registry

    if path.is_symlink() or file_sha(path) != expected:
        raise ValueError("Different immutable source archive")
    ledgers = {}
    owners, authority = registry.registry_records(path, commit, native_ledgers=ledgers)
    states = download_pair.native_states(
        ledgers,
        authority,
        {
            "registry_sha256": authority[registry.REGISTRY],
            "lifecycle_sha256": authority[registry.LIFECYCLE],
        },
    )
    active = {identifier for identifier, state in states.items() if state[0] == "active"}
    if active != set(owners):
        raise ValueError("Native current owners disagree with complete active registry")
    if file_sha(path) != expected:
        raise ValueError("Source archive changed during audit")
    return owners, authority, states, ledgers


def partition(identifiers, owners):
    """Keep auditable identity lists and native status counts for each disjoint set."""
    selected = sorted(identifiers)
    return {
        "count": len(selected),
        "mapping_status": dict(sorted(Counter(owners[key]["mapping_status"] for key in selected).items())),
        "ids": selected,
    }


def audit(args):
    """Compare all current records, then independently bind the complete released decisions."""
    from kg_microbe.transform_utils.mim_registry import registry
    from scripts import mim_conservative_refresh, mim_reviewed_release, refresh_reviewed_mim

    old, old_authority, old_states, old_ledgers = native_inventory(args.old_archive, OLD_COMMIT, OLD_ARCHIVE)
    new, authority, states, ledgers = native_inventory(args.archive, NEW_COMMIT, NEW_ARCHIVE)
    pin = refresh_reviewed_mim.load_release_pin(args.pin.parent.parent, Path(args.pin.parent.name) / args.pin.name)
    if pin["source_commit"] != NEW_COMMIT or pin["source_archive"]["sha256"] != NEW_ARCHIVE:
        raise ValueError("The selected pin is not the exact reviewed 55f source")
    broad_owners = {}
    refresh_reviewed_mim.validate_immutable_export(pin, args.archive, args.release, owner_documents=broad_owners)
    reviewed = mim_reviewed_release.validate_reviewed_bundle(
        args.release, expected_manifest_sha256=pin["manifest_sha256"], owner_documents=broad_owners
    )
    registry.verify_held_owner(
        new["MIM:0001438"], reviewed, mim_conservative_refresh._downstream_hold_policy(), pin["export_recipe"]["id"]
    )
    for decision in reviewed.disposition_rows:
        owner = new[decision["subject_id"]]
        if (owner["path"], owner["sha256"]) != (decision["owner_record"], decision["owner_record_sha256"]):
            raise ValueError("Released decision disagrees with exact current owner")
    supported = {row["subject_id"] for row in reviewed.supported_rows}
    withheld = {row["subject_id"] for row in reviewed.withheld_rows}
    rowless = set(new) - supported - withheld
    rejected = {key for key, owner in new.items() if owner["mapping_status"] == "REJECTED"}
    if rejected & (supported | withheld):
        raise ValueError("Rejected native owner unexpectedly has released mapping evidence")
    changed = {
        key: {"before": old.get(key), "after": new.get(key)}
        for key in sorted(set(old) | set(new))
        if old.get(key) != new.get(key)
    }
    retired = {key: state for key, state in states.items() if state[0] != "active"}
    return {
        "schema_version": 1,
        "purpose": "Exact source continuity and scientific release audit for KG-Microbe issue 2196",
        "old_source_commit": OLD_COMMIT,
        "old_source_archive_sha256": OLD_ARCHIVE,
        "source_commit": NEW_COMMIT,
        "source_archive_sha256": NEW_ARCHIVE,
        "release_pin_sha256": file_sha(args.pin),
        "release_manifest_sha256": pin["manifest_sha256"],
        "release_file_sha256": pin["files"],
        "native_authority": authority,
        "native_authority_identical": old_authority == authority,
        "identity_ledgers_identical": old_ledgers == ledgers,
        "identity_states_identical": old_states == states,
        "current_owner_records_identical": old == new,
        "changed_current_owners": changed,
        "registered_identities": len(states),
        "registry_status": dict(sorted(Counter(state[0] for state in states.values()).items())),
        "retired_identities": retired,
        "current_owners": len(new),
        "current_owner_mapping_status": dict(
            sorted(Counter(owner["mapping_status"] for owner in new.values()).items())
        ),
        "supported_decisions": len(reviewed.supported_rows),
        "withheld_decisions": len(reviewed.withheld_rows),
        "evidence_decisions": len(reviewed.disposition_rows),
        "partitions": {
            "has_supported_rows": partition(supported, new),
            "withheld_only": partition(withheld - supported, new),
            "no_rows": partition(rowless, new),
            "zero_supported": partition(set(new) - supported, new),
            "rejected": partition(rejected, new),
        },
        "held_owner": {"id": "MIM:0001438", "native_hold_verified": True, **new["MIM:0001438"]},
        "native_registry_validation": "PASS",
        "immutable_export_validation": "PASS",
        "complete_scientific_disposition_validation": "PASS",
        "graph_build_performed": False,
    }


def summarize_receipt(path):
    """Summarize retained evidence without rerunning native validators or changing the receipt."""
    raw = path.read_bytes()
    receipt = json.loads(raw)
    if receipt["schema_version"] != 1 or receipt["source_commit"] != NEW_COMMIT:
        raise ValueError("Expected the exact 55f source audit receipt")
    fields = (
        "old_source_commit old_source_archive_sha256 source_commit source_archive_sha256 "
        "release_pin_sha256 release_manifest_sha256 release_file_sha256 native_authority "
        "native_authority_identical identity_ledgers_identical identity_states_identical "
        "current_owner_records_identical registered_identities registry_status current_owners "
        "current_owner_mapping_status supported_decisions withheld_decisions evidence_decisions "
        "native_registry_validation immutable_export_validation complete_scientific_disposition_validation "
        "graph_build_performed"
    ).split()
    result = {key: receipt[key] for key in fields}
    result.update(
        schema_version=1,
        profile="mim-registry-source-science-summary/v1",
        source_receipt_sha256=hashlib.sha256(raw).hexdigest(),
        changed_current_owner_count=len(receipt["changed_current_owners"]),
        retired_identity_count=len(receipt["retired_identities"]),
        roster_sha256_encoding=(
            "UTF-8 JSON of sorted unique MIM IDs; ensure_ascii=false; separators=(',', ':'); no newline"
        ),
        held_owner={
            key: receipt["held_owner"][key]
            for key in ("id", "native_hold_verified", "sha256", "mapping_status", "ingredient_node")
        },
        partitions={},
    )
    for name, group in sorted(receipt["partitions"].items()):
        identifiers = group["ids"]
        counts = group["mapping_status"]
        if (
            not isinstance(identifiers, list)
            or any(not isinstance(key, str) or not re.fullmatch(r"MIM:[0-9]{7}", key) for key in identifiers)
            or identifiers != sorted(set(identifiers))
            or type(group["count"]) is not int
            or group["count"] != len(identifiers)
            or any(type(value) is not int or value < 0 for value in counts.values())
            or sum(counts.values()) != len(identifiers)
        ):
            raise ValueError("Invalid identity roster or partition counts: " + name)
        encoded = json.dumps(identifiers, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        result["partitions"][name] = {
            "count": group["count"],
            "mapping_status": counts,
            "ids_sha256": hashlib.sha256(encoded).hexdigest(),
        }
    return result


def main():
    """Read explicit input paths and refuse to overwrite an earlier evidence receipt."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summarize-receipt", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    for name in ("old-archive", "archive", "pin", "release"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    native_inputs = (args.old_archive, args.archive, args.pin, args.release)
    if args.summarize_receipt:
        if any(native_inputs):
            parser.error("Summary mode accepts only --summarize-receipt and --output")
        result = summarize_receipt(args.summarize_receipt)
    else:
        if not all(native_inputs):
            parser.error("Native audit requires --old-archive, --archive, --pin and --release")
        result = audit(args)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, sort_keys=True)
        stream.write("\n")
    summary = {key: value for key, value in result.items() if key not in {"partitions", "changed_current_owners"}}
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
