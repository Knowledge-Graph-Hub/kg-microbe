"""
Read-only native MIM validation child for the opt-in KG candidate adapter.

Run in the explicitly pinned maintained MIM interpreter. This file has no
third-party imports until the selected producer root has been installed on its
isolated import path. It never generates, saves, adopts or approves a record.
"""

from __future__ import annotations

import contextlib
import csv
import dataclasses
import hashlib
import importlib.machinery
import io
import json
import re
import sys
from pathlib import Path

SOURCE_CAPABILITY = "reviewed-source-bindings-v1"
SOURCE_CAPABILITY_V2 = "reviewed-source-bindings-v2"
CM_REPLAY_CAPABILITY = "culturemech-intake-v3-replay-v1"
CONSERVATION_CAPABILITY = "cm-v3-kgm-source-conservation-v1"
SOURCE_CAPABILITIES = frozenset({SOURCE_CAPABILITY, CM_REPLAY_CAPABILITY, CONSERVATION_CAPABILITY})
CM_REPLAY_INPUTS = frozenset({"source_manifest", "prepared_intake", "reviewed_intake", "binding_review"})
CM_REPLAY_COUNTS = frozenset({"positive_inventory", "context_only", "held", "supported_bindings", "withheld_bindings"})

RETAINED_CAPABILITY = "retained-companion-obligations-v1"
COMPANION_CAPABILITIES = frozenset(
    {
        "ingredient-scope-v1",
        "owner-bound-review-v1",
        "identifier-annotations-v1",
        "ingredient-occurrences-v1",
        "catalog-products-v1",
        "identity-projection-v1",
        RETAINED_CAPABILITY,
    }
)
COMPANION_LANES = {
    "mapping": "mappings",
    "identifier": "identifiers",
    "product": "products",
    "occurrence": "occurrences",
}


def _require(value, message):
    if not value:
        raise ValueError("Stable native bridge: " + message)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def source_capabilities(manifest):
    """Validate negotiated source capabilities and the CM replay envelope."""
    required = manifest.get("required_capabilities")
    _require(
        isinstance(required, list)
        and all(isinstance(value, str) for value in required)
        and len(required) == len(set(required)),
        "invalid source capabilities",
    )
    source_versions = {SOURCE_CAPABILITY, SOURCE_CAPABILITY_V2}.intersection(required)
    _require(len(source_versions) == 1, "exactly one native source capability is required")
    _require(not set(required) - SOURCE_CAPABILITIES - {SOURCE_CAPABILITY_V2}, "unsupported source capabilities")
    if SOURCE_CAPABILITY_V2 in source_versions or "schema_version" in manifest:
        version = manifest.get("schema_version")
        _require(
            type(version) is int and version == (2 if SOURCE_CAPABILITY_V2 in source_versions else 1),
            "source capability and schema version differ",
        )
    _require(
        CONSERVATION_CAPABILITY not in required or CM_REPLAY_CAPABILITY in required,
        "combined conservation requires CM replay capability",
    )
    _require(
        (CM_REPLAY_CAPABILITY in required) == ("culturemech_intake_replay" in manifest),
        "CM replay capability and proof differ",
    )
    if CM_REPLAY_CAPABILITY in required:
        proof = manifest["culturemech_intake_replay"]
        _require(isinstance(proof, dict) and set(proof) == CM_REPLAY_INPUTS | {"counts"}, "invalid CM replay proof")
        inputs = manifest.get("inputs")
        _require(isinstance(inputs, dict), "missing CM replay input closure")
        for name in CM_REPLAY_INPUTS:
            declaration = proof[name]
            _require(
                isinstance(declaration, dict)
                and set(declaration) == {"path", "sha256"}
                and isinstance(declaration["path"], str)
                and declaration["path"]
                and isinstance(declaration["sha256"], str)
                and re.fullmatch("[a-f0-9]{64}", declaration["sha256"]),
                "invalid CM replay input declaration",
            )
            _require(inputs.get(declaration["path"]) == declaration["sha256"], "CM replay input closure differs")
        counts = proof["counts"]
        _require(
            isinstance(counts, dict)
            and set(counts) == CM_REPLAY_COUNTS
            and all(type(value) is int and value >= 0 for value in counts.values()),
            "invalid CM replay counts",
        )
    return set(required)


def require_cm_replay(manifest, selection):
    """Bind integration selection to a proof reconstructed by the native validator."""
    _require(
        CM_REPLAY_CAPABILITY in source_capabilities(manifest),
        "native CM source/prepare/review replay capability required; upstream integration prerequisite unresolved",
    )
    proof = manifest["culturemech_intake_replay"]
    _require(
        {name: proof[name] for name in CM_REPLAY_INPUTS} == selection["culturemech"],
        "selected CM replay inputs differ",
    )
    _require(proof["counts"] == selection["expected_counts"], "selected CM replay counts differ")


def require_combined_conservation(manifest, selection):
    """
    Require all three contracts after native reconstruction and explicit CM selection.

    Capability membership is not a substitute for the native validator's exact
    reconstruction or the integration guard's selected combined input closure.
    """
    require_cm_replay(manifest, selection)
    _require(
        CONSERVATION_CAPABILITY in manifest["required_capabilities"],
        "native CM/KGM source conservation capability required for final combined integration",
    )


def companion_capabilities(manifest):
    """Negotiate KG-owned capabilities independently of the selected MIM version."""
    required = manifest.get("required_capabilities")
    _require(
        isinstance(required, list)
        and all(isinstance(value, str) for value in required)
        and len(required) == len(set(required)),
        "invalid companion capabilities",
    )
    _require(not set(required) - COMPANION_CAPABILITIES, "unsupported companion capabilities")
    return set(required)


def retained_companion(companion):
    """Check complete evidence accounting without granting any retained claim authority."""
    if "retained_obligations" not in companion:
        return None
    ledger = companion["retained_obligations"]
    _require(
        isinstance(ledger, dict)
        and set(ledger)
        == {
            "schema_version",
            "capability",
            "historical_review",
            "claim_count",
            "owner_count",
            "emitted_claim_count",
            "retained_claim_count",
            "entries",
        }
        and type(ledger["schema_version"]) is int
        and ledger["schema_version"] == 1
        and ledger["capability"] == RETAINED_CAPABILITY,
        "invalid retained companion ledger",
    )
    entries = ledger["entries"]
    _require(isinstance(entries, list) and entries, "missing retained companion entries")
    current_ids, previous_ids, owners, held = set(), set(), set(), {}
    emitted = {name: [] for name in COMPANION_LANES.values()}
    retained_count = 0
    for entry in entries:
        _require(
            isinstance(entry, dict)
            and set(entry) == {"previous_claim", "claim", "decision", "partition", "blocked_by"},
            "invalid retained companion entry",
        )
        claim, previous, decision = entry["claim"], entry["previous_claim"], entry["decision"]
        for value in (claim, previous):
            _require(
                isinstance(value, dict)
                and set(value) == {"claim_id", "kind", "owner_record", "payload"}
                and value["kind"] in COMPANION_LANES
                and isinstance(value["payload"], dict),
                "invalid retained claim envelope",
            )
        _require(
            claim["claim_id"] not in current_ids
            and previous["claim_id"] not in previous_ids
            and claim["owner_record"] == previous["owner_record"]
            and claim["kind"] == previous["kind"],
            "duplicate or differently owned retained claim",
        )
        current_ids.add(claim["claim_id"])
        previous_ids.add(previous["claim_id"])
        owners.add(claim["owner_record"])
        _require(
            isinstance(decision, dict)
            and decision.get("claim_id") == claim["claim_id"]
            and decision.get("disposition") in {"SUPPORTED", "WITHHOLD"},
            "retained claim lacks its current scientific decision",
        )
        _require(entry["partition"] in {"emitted", "retained"}, "unknown retained partition")
        if entry["partition"] == "emitted":
            _require(entry["blocked_by"] == [], "emitted claim has a retained dependency")
            emitted[COMPANION_LANES[claim["kind"]]].append(claim["payload"])
        else:
            retained_count += 1
            if claim["kind"] == "mapping":
                payload = claim["payload"]
                _require(
                    claim["owner_record"] not in held
                    and decision["disposition"] == "WITHHOLD"
                    and payload.get("ext_scope_review_status") == "WITHHOLD"
                    and payload.get("ext_identity_authorized") == "false",
                    "retained mapping cannot authorize identity",
                )
                held[claim["owner_record"]] = claim["claim_id"]
    for entry in entries:
        blocker = held.get(entry["claim"]["owner_record"])
        _require(
            entry["partition"] == ("retained" if blocker else "emitted")
            and entry["blocked_by"] == ([blocker] if blocker else []),
            "retained owner dependency closure differs",
        )
    _require(bool(held), "retained ledger has no held owner")
    counts = {
        "claim_count": len(entries),
        "owner_count": len(owners),
        "emitted_claim_count": len(entries) - retained_count,
        "retained_claim_count": retained_count,
    }
    _require(
        all(type(ledger[key]) is int and ledger[key] == value for key, value in counts.items()),
        "retained companion census differs",
    )

    def encoded(value):
        """Compare complete emitted payloads without depending on list ordering."""
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)

    _require(
        all(
            isinstance(companion.get(key), list)
            and sorted(map(encoded, companion[key])) == sorted(map(encoded, values))
            for key, values in emitted.items()
        ),
        "retained claims differ from emitted companion lanes",
    )
    return ledger


def _table(path):
    # Only the leading metadata is outside the TSV stream. Quoted cells may
    # contain CRLF and continuation lines beginning with # (#1828).
    text = path.read_bytes().decode("utf-8")
    lines = text.splitlines(keepends=True)
    header = 0
    while header < len(lines) and lines[header].startswith("#"):
        header += 1
    return list(csv.DictReader(io.StringIO("".join(lines[header:]), newline=""), delimiter="\t"))


def _lineage(root, selection, policy, records, registry):
    """Carry a hold through verified migration, never through a shared external ID."""
    from mediaingredientmech import identity_projection as projection
    from mediaingredientmech.identity_projection_frozen import decode_frozen
    from mediaingredientmech.stable_ids import build_record_index, parse_registry

    legacy = policy["row"]["subject_id"]
    index = build_record_index(records)
    candidates = list(index.aliases.get(legacy, ()))
    # The exact historical record path is a hint requiring conservative review,
    # not authority to infer a stable ID after a rename or record replacement.
    if policy["decision"]["owner_record"] in records:
        candidates.append(policy["decision"]["owner_record"])
    candidates = sorted(set(candidates))
    result = {
        "policy": policy,
        "legacy_subject": legacy,
        "proof": None,
        "current_alias_candidates": candidates,
        "consumer_holds": [],
        "status": "NO_CURRENT_LEGACY_BINDING",
        "limitation": None,
    }
    lineage = selection["lineage"]
    if lineage is None:
        result["limitation"] = (
            "No native historical migration proof selected; absence of a legacy alias is not proof "
            "that a renamed predecessor is absent."
        )
        if candidates:
            result["status"] = "CONSUMER_LINEAGE_UNRESOLVED"
            result["consumer_holds"] = [
                {
                    "owner_id": records[path]["mim_id"],
                    "disposition": "CONSUMER_LINEAGE_UNRESOLVED",
                    "reason": (
                        "Current native owner retains the held legacy identifier or path; "
                        "historical lineage is not proved."
                    ),
                    "owner_record": path,
                    "legacy_subject": legacy,
                    "policy_row_sha256": policy["row_sha256"],
                }
                for path in candidates
            ]
        return result
    manifest_raw = (root / lineage["manifest"]["path"]).read_bytes()
    manifest = projection.document(manifest_raw)
    _require(manifest["source_commit"] == policy["source_commit"], "hold predecessor revision differs")
    names = projection.record_paths(root, historical=True)
    before = projection.git_files(root, [*names, projection.SOURCE])
    after, transition = decode_frozen(manifest_raw, before, (root / lineage["postimages"]["path"]).read_bytes())
    previous = parse_registry(after[projection.REGISTRY], after[projection.LIFECYCLE])
    _require(
        registry.entries[: len(previous.entries)] == previous.entries
        and registry.events[: len(previous.events)] == previous.events,
        "historical registry or lifecycle was rewritten",
    )
    _require(
        _sha(before[policy["decision"]["owner_record"]]) == policy["owner_sha256"], "held predecessor owner differs"
    )
    _require(policy["row"] in transition["old_rows"], "held predecessor full row absent")
    identifier = transition["aliases"][legacy]
    _require(identifier in registry.states, "held predecessor missing from current registry")
    lineage_ids = [identifier]
    while registry.states[identifier][0] != "active":
        identifier = registry.states[identifier][1]
        _require(identifier not in lineage_ids, "cyclic hold lineage")
        lineage_ids.append(identifier)
    path = index.stable_ids[identifier]
    result.update(
        status="DOWNSTREAM_HELD",
        proof={
            "kind": "native_complete_frozen_identity_migration",
            "manifest_sha256": _sha(manifest_raw),
            "predecessor_owner_sha256": policy["owner_sha256"],
            "stable_lineage": lineage_ids,
            "current_owner_record": path,
            "scientific_hold_release": False,
        },
    )
    result["consumer_holds"] = [
        {
            "owner_id": identifier,
            "disposition": "DOWNSTREAM_HELD",
            "reason": policy["reason"],
            "legacy_subject": legacy,
            "policy_row_sha256": policy["row_sha256"],
            "lineage": lineage_ids,
            "owner_record": path,
        }
    ]
    # The full independent old assertion remains in the policy; this overlay
    # does not relabel another owner merely because it shares CHEBI:86658.
    return result


def validate(request):
    """Replay native source, external and companion authorities on their actual inputs."""
    selection = request["selection"]
    producer = Path(selection["producer_root"])
    root = Path(selection["mim_root"])
    sys.path.insert(0, str(producer / "src"))

    # Fresh first-party imports compile the selected source, never a timestamp-
    # compatible stale pyc. Native source_bindings additionally uses its own
    # captured-module implementation and full producer/dependency verification.
    class SourceOnly(importlib.machinery.SourceFileLoader):
        """Load selected first-party source without using bytecode caches."""

        def get_code(self, fullname):
            """Compile the selected source bytes directly."""
            return self.source_to_code(self.get_data(self.path), self.path)

    class NativeFinder:
        """Restrict native MIM imports to the selected producer source tree."""

        @staticmethod
        def find_spec(fullname, path=None, target=None):
            """Bind native imports to source-only loaders after checking their origin."""
            if fullname == "mediaingredientmech" or fullname.startswith("mediaingredientmech."):
                spec = importlib.machinery.PathFinder.find_spec(fullname, path)
                if spec and isinstance(spec.loader, importlib.machinery.SourceFileLoader):
                    _require(
                        Path(spec.origin).is_relative_to(producer / "src"), "native import escaped selected producer"
                    )
                    spec.loader = SourceOnly(fullname, spec.origin)
                return spec
            return None

    sys.meta_path.insert(0, NativeFinder)
    from mediaingredientmech.export import reviewed_sssom as external
    from mediaingredientmech.export import source_bindings as native
    from mediaingredientmech.export import source_producer
    from mediaingredientmech.ingredient_bundle_contract import validate_bundle
    from mediaingredientmech.mapping_scope import _load_yaml
    from mediaingredientmech.stable_ids import MIM_PREFIX, parse_registry, validate_records

    _require(
        Path(native.__file__).absolute() == producer / "src/mediaingredientmech/export/source_bindings.py",
        "executing native source differs",
    )
    output = root / selection["source_output"]["path"]
    review_path = Path(selection["source_review"]["path"])
    # This native entry point performs complete reconstruction, source review
    # admission, all occurrences/owners, producer capture and strict SSSOM checks.
    capabilities = source_capabilities(json.loads((output / "manifest.json").read_bytes()))
    claims = native.consumer_claims(root, review_path, output, capabilities=capabilities)
    # The producer reconstructs CM replay and any advertised combined source
    # conservation during validate_candidate. Locally added markers or proof
    # metadata fail native byte comparison, including on historical producers.
    manifest = json.loads((output / "manifest.json").read_bytes())
    source_capabilities(manifest)
    _require(
        manifest["production_authorized"] is False and manifest["semantic_status"] == "REVIEWED_CANDIDATE_ONLY",
        "native source is not a candidate",
    )
    _require(
        manifest["curie_map"] == {"MIM": MIM_PREFIX, "MIM.ingredient": MIM_PREFIX}, "stable namespace contract differs"
    )
    source_review = json.loads((root / review_path).read_bytes())
    mode = selection["companion_mode"]
    _require(mode in {"required/v1", "absent/v1"}, "explicit companion mode required")
    companion = companion_review = None
    if mode == "absent/v1":
        _require(
            selection["companion_output"] is None and selection["companion_review"] is None,
            "absence cannot replace a supplied companion",
        )
    else:
        companion_root = root / selection["companion_output"]["path"]
        required = companion_capabilities(json.loads((companion_root / "manifest.json").read_bytes()))
        companion = validate_bundle(
            companion_root,
            expected_manifest_sha256=selection["companion_output"]["manifest_sha256"],
            capabilities=COMPANION_CAPABILITIES,
        )
        _require(
            ("retained_obligations" in companion) == (RETAINED_CAPABILITY in required),
            "retained companion capability and validated ledger differ",
        )
        retained_companion(companion)
        for field, name in (
            ("exporter_sha256", "export/ingredient_bundle.py"),
            ("validator_sha256", "ingredient_bundle_contract.py"),
            ("sssom_metadata_sha256", "sssom_metadata.py"),
        ):
            _require(
                companion["manifest"]["provenance"][field]
                == _sha((producer / "src/mediaingredientmech" / name).read_bytes()),
                "companion producer provenance differs",
            )
        companion_review = json.loads((root / selection["companion_review"]["path"]).read_bytes())
        _require(
            (companion_root / "review.json").read_bytes()
            == (root / selection["companion_review"]["path"]).read_bytes(),
            "selected companion review differs",
        )
        _require(
            companion_review["base_review"] == source_review["external_review"]["path"]
            and companion_review["base_review_sha256"] == source_review["external_review"]["sha256"],
            "companion and source external authorities differ",
        )
        # Source validation already replays this exact external authority. Companion
        # archive replay additionally checks every scoped annotation and occurrence.
        for name, declaration in companion["manifest"]["members"].items():
            if name.startswith("sources/"):
                current = (root / name[len("sources/") :]).read_bytes()
                _require(
                    _sha(current) == declaration["sha256"] and current == (companion_root / name).read_bytes(),
                    "companion archived input is not current",
                )
    records = {name: _load_yaml((root / name).read_text()) for name in source_review["record_inputs"]}
    registry = parse_registry((root / native.REGISTRY_PATH).read_bytes(), (root / native.LIFECYCLE_PATH).read_bytes())
    validate_records(registry, records)
    lineage = _lineage(root, selection, request["hold_policy"], records, registry)
    rows = _table(output / "external-ingredient_mappings.sssom.tsv")
    withheld = _table(output / "external-withheld_mappings.sssom.tsv")
    holds = lineage["consumer_holds"]
    held_owners = {hold["owner_id"] for hold in holds}
    payload = {
        "status": "PRIVATE_NOT_KG_ACCEPTED",
        "selection_sha256": request["selection_sha256"],
        "profile_sha256": request["profile_sha256"],
        "production_authorized": False,
        "manifest_sha256": selection["source_output"]["manifest_sha256"],
        "runtime": source_producer.runtime(),
        "curie_map": manifest["curie_map"],
        "claims": claims,
        "source_decisions": json.loads((output / "source-decisions.json").read_bytes()),
        "external_supported": rows,
        "external_withheld": withheld,
        "external_dispositions": _table(output / "external-mapping-dispositions.tsv"),
        "companion_mode": mode,
        "companion": (
            {
                key: companion[key]
                for key in (
                    *COMPANION_LANES.values(),
                    *(("retained_obligations",) if "retained_obligations" in companion else ()),
                )
            }
            if companion is not None
            else None
        ),
        "owners": {
            record["mim_id"]: {
                "path": name,
                "sha256": source_review["record_inputs"][name],
                "record": {
                    key: record.get(key)
                    for key in ("mim_id", "identifier", "preferred_term", "mapping_status", "legacy_identifiers")
                },
                "record_yaml_utf8": (root / name).read_bytes().decode("utf-8"),
            }
            for name, record in records.items()
        },
        "registry": [dataclasses.asdict(value) for value in registry.entries],
        "lifecycle": [dataclasses.asdict(value) for value in registry.events],
        "lineage": lineage,
        "consumer_holds": holds,
        "consumer_admission": {
            "held_owners": sorted(held_owners),
            "held_external_supported_rows": sum(row["subject_id"] in held_owners for row in rows),
            "native_source_status_unchanged": True,
        },
        "provenance": {
            "source_manifest": manifest,
            "source_producer": json.loads((output / "producer.json").read_bytes()),
            "source_review": source_review,
            "companion_manifest": companion["manifest"] if companion is not None else None,
            "companion_review": companion_review,
            "external_review_sha256": source_review["external_review"]["sha256"],
            "native_external_row_hashes": [external.row_sha256(row) for row in [*rows, *withheld]],
        },
    }
    for claim in claims:
        _require(
            native.expand_mim(claim["original_object_id"]) == native.expand_mim(claim["object_id"]),
            "namespace expansion changed identity",
        )
    return payload


def main():
    """Keep genuine diagnostics on stderr and one complete result on stdout."""
    request = json.loads(sys.stdin.buffer.read())
    with contextlib.redirect_stdout(sys.stderr):
        result = validate(request)
    # ASCII transport preserves native-admitted Unicode without locale coupling.
    sys.stdout.write(json.dumps(result, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
