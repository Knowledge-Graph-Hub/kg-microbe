"""Verify a scoped CM owner-transition ledger and emit only ingredient identity evidence."""

import argparse
import re
from pathlib import Path

from kg_microbe.ingredient_identifier_sources import digest, safe_root
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.original_ingredient_subset import load_native_subset
from kg_microbe.transform_utils.mim_registry.registry import load_registry_release, require
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, read_json
from kg_microbe.utils.stable_ingredient_kgx import stable_graph_id
from kg_microbe.utils.stable_source_candidate import _git, _head, _path
from kg_microbe.utils.stable_source_integration import NativeIntegrationInputs, _culturemech
from kg_microbe.utils.stable_source_transitions import TransitionReconciliation

PROFILE = "kg-microbe-reviewed-culturemech-ingredient-identifiers/v1"
POLICY = "kg_microbe/profiles/reviewed_cm_ingredient_transitions_v1.json"
CM_CONTROLS = ("source_manifest", "prepared_intake", "reviewed_intake", "binding_review")


def transition_policy(audit):
    """Load only the enrolled transition ledger and review identities from the current commit."""
    root = Path(__file__).resolve().parents[1]
    revision = audit.capture_resolution(_head, root)
    raw = audit.capture(_path(root, POLICY), retain=True)
    require(raw == _git(root, "show", revision + ":" + POLICY), "Changed CM transition policy")
    return read_json(raw)


def _scope(science, manifest, decisions, policy):
    """Bind the externally enrolled original targets, decisions and both signed report bytes."""
    require(policy["profile"] == PROFILE, "Unexpected CM transition policy")
    enrolled = policy["reviewed_positions"]
    require(isinstance(enrolled, list) and enrolled, "No enrolled CM transition report pairs")
    require(len(enrolled) == len(decisions), "Different selected CM transition scope")
    for expected, decision in zip(enrolled, decisions, strict=True):
        p = decision["payload"]
        roles = [manifest["inputs"][decision[r]["reference"]["path"]] for r in ("primary", "skeptic")]
        require(
            re.fullmatch(r"MIMCMREFv1:[0-9a-f]{64}", p["source_id"])
            and p["source_row"]["source_id"] == p["source_id"]
            and type(p["source_position"]) is int
            and [
                p["source_position"],
                p["source_id"],
                decision["payload_sha256"],
                decision["disposition"],
                len(p["occurrences"]),
                *roles,
            ]
            == [
                expected[k]
                for k in (
                    "source_position",
                    "source_id",
                    "target_sha256",
                    "disposition",
                    "occurrences",
                    "primary_sha256",
                    "skeptic_sha256",
                )
            ],
            "CM target, decision or scientific reviewers differ",
        )
        require(
            all(
                o["row"]["original_case_id"] == p["source_row"]["original_case_id"]
                and o["row"]["source_id"] == p["source_id"]
                for o in p["occurrences"]
            ),
            "CM observations have a different original source",
        )
    ledger = policy["owner_transitions"]
    require(
        science["inputs"].get(ledger["path"]) == ledger["sha256"],
        "Native reviews did not select the enrolled transition ledger",
    )


def reconcile(science, manifest, decisions, native_root, policy, owners):
    """Replay complete historical partitions; require the exact transitioned subset and preserve other holds."""
    guard = NativeIntegrationInputs(native_root, manifest["inputs"])
    proof = manifest["culturemech_intake_replay"]
    selection = {
        "culturemech": {k: proof[k] for k in CM_CONTROLS},
        "expected_counts": proof["counts"],
        "owner_transitions": policy["owner_transitions"],
        "combined_source_scope": {"authorities": {"culturemech_package": science["culturemech_intake_replay"]}},
    }
    _, bindings, _ = _culturemech(guard, selection)
    provenance = {"source_review": science, "source_manifest": manifest}
    transitions = TransitionReconciliation(guard, selection, {"provenance": provenance}, bindings, original_subset=True)
    rows, edges = [], []
    for decision in decisions:
        p = decision["payload"]
        case = p["source_row"]["original_case_id"]
        require(case in bindings, "Missing original CM binding")
        binding = bindings[case]
        count = sum(int(binding[k]) for k in ("positive_occurrences", "context_only_mentions", "held_source_mentions"))
        require(count == len(p["occurrences"]), "Changed original CM observation count")
        key = case, p["source_id"], p["source_position"]
        require(key in transitions.entries, "CM case lacks its enrolled before/after entry")
        transitions.check(binding, decision)
        owner = None
        if decision["disposition"] == "SUPPORTED":
            record = owners.get(p["mim_id"])
            require(
                record
                and (record["path"], record["sha256"], record["mapping_status"])
                == (p["owner_record"], p["owner_record_sha256"], p["mapping_status"]),
                "Different currently registered CM ingredient",
            )
            require(
                decision["binding"]["subject_id"] == p["source_id"]
                and decision["binding"]["predicate_id"] == "skos:exactMatch"
                and decision["binding"]["object_id"] == p["mim_id"],
                "Different native CM source binding",
            )
            owner = stable_graph_id(p["mim_id"])
            edges.append({"subject": p["source_id"], "predicate": "skos:exactMatch", "object": owner})
        rows.append(
            {
                "source_id": p["source_id"],
                "source_position": p["source_position"],
                "owner": owner,
                "disposition": decision["disposition"],
                "historical_disposition": binding["disposition"],
                "target_sha256": decision["payload_sha256"],
                "entry_sha256": digest(canonical_json(transitions.entries[key])),
                "primary_sha256": manifest["inputs"][decision["primary"]["reference"]["path"]],
                "skeptic_sha256": manifest["inputs"][decision["skeptic"]["reference"]["path"]],
                "observation_count": count,
                "observation_hashes": [digest(canonical_json(o)) for o in p["occurrences"]],
            }
        )
    counts = transitions.finish()
    require(counts["reconciled_binding_transitions"] == len(rows), "Unsupported or unchanged CM transition selection")
    guard.verify()
    return rows, edges, counts


def build(selector):
    """Validate an explicitly selected private native source and return only identifier-level facts."""
    audit = SourceAdmission()
    selector = Path(selector).absolute()
    require(selector.resolve(strict=True) == selector, "Aliased CM identifier selector")
    selected = read_json(audit.capture(selector, retain=True))
    require(
        set(selected) == {"profile", "registry", "native_subset"} and selected["profile"] == PROFILE,
        "Unexpected CM identifier request",
    )
    registry_selection = Path(selected["registry"])
    require(
        registry_selection.is_absolute() and registry_selection.resolve(strict=True) == registry_selection,
        "Aliased registry",
    )
    _, owners, receipt, registry = load_registry_release(registry_selection)
    for value in registry.values():
        require(audit.capture(value["path"])["sha256"] == value["sha256"], "Registry changed")
    policy = transition_policy(audit)
    option = selected["native_subset"]
    science, manifest, decisions = load_native_subset(
        option, registry, audit, lambda req, m, c: _scope(req, m, c, policy)
    )
    rows, edges, counts = reconcile(science, manifest, decisions, safe_root(option["native_root"]), policy, owners)
    audit.verify()
    return {
        "profile": PROFILE,
        "production_authorized": False,
        "native_manifest_sha256": option["manifest_sha256"],
        "registry_release_sha256": receipt["release_sha256"],
        "transition_ledger_sha256": policy["owner_transitions"]["sha256"],
        "counts": counts,
        "decisions": rows,
        "edges": edges,
    }


def main():
    """Write the validated identifier-only result as JSON on stdout."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selection", type=Path, required=True)
    print(canonical_json(build(parser.parse_args().selection)).decode())


if __name__ == "__main__":
    main()
