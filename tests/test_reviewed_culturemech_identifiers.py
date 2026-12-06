"""Scope-aware CM identity review must retain actual signed transition evidence and old coordinates."""

import json
from copy import deepcopy

import pytest

from kg_microbe.reviewed_culturemech_identifiers import PROFILE, _scope, build
from kg_microbe.utils.stable_source_transitions import TransitionReconciliation, _digest
from tests.test_stable_source_transitions import _fixture, _Guard


@pytest.mark.parametrize(
    "raw",
    [
        '{"profile":"one","profile":"two"}',
        '{"native_subset":{"directory":"one","directory":"two"}}',
    ],
)
def test_selector_rejects_duplicate_fields_before_using_inputs(tmp_path, raw):
    """Ambiguity in an outer or nested selection is an input error."""
    selector = tmp_path / "selection.json"
    selector.write_text(raw, encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate bundle JSON key"):
        build(selector)


def test_selector_reaches_native_registry_checks(tmp_path):
    """A normal selector still delegates to the original registry validator."""
    registry = tmp_path / "registry.json"
    registry.write_text("{}", encoding="utf-8")
    selector = tmp_path / "selection.json"
    selector.write_text(json.dumps({"profile": PROFILE, "registry": str(registry), "native_subset": {}}))
    with pytest.raises(ValueError, match="Invalid MIM registry selection"):
        build(selector)


def test_original_position_transition_uses_both_unchanged_scientific_gates(tmp_path):
    """A one-case subset retains a nonlocal original ordinal and old whole-ledger proof."""
    f = _fixture(tmp_path, before_status="WITHHOLD", after_status="SUPPORTED")
    request, claim, decision = f["request"], f["claim"], f["native"]
    (case,) = request.pop("cases")
    claim["source_position"] = 42
    decision["payload_sha256"] = _digest(claim)
    f["entry"]["after"].update(source_position=42, payload_sha256=decision["payload_sha256"])
    case.update(source_position=42, source_id=claim["source_id"])
    request.update(capability="reviewed-original-source-subset-v1", reviewed_cases=[case])
    f["refresh"]()
    guard = _Guard(tmp_path, f["inputs"])
    payload = {"provenance": {"source_review": request, "source_manifest": {"inputs": f["inputs"]}}}

    def check():
        """Reconcile the selected transition and return its occurrence counts."""
        transitions = TransitionReconciliation(
            guard, f["selection"], payload, {"case-a": f["binding"]}, original_subset=True
        )
        transitions.check(f["binding"], decision)
        return transitions.finish()

    assert check() == {"reconciled_binding_transitions": 1, "transition_occurrences": 2}
    case["source_id"] = "CM:other"
    with pytest.raises(ValueError, match="position or source differs"):
        check()
    case["source_id"] = claim["source_id"]
    request["reviewed_cases"].append(deepcopy(case))
    with pytest.raises(ValueError, match="position or source differs"):
        check()
    request["reviewed_cases"].pop()

    def omit(role, report):
        """Remove the skeptic's assessment dimensions to exercise the evidence check."""
        if role == "skeptic":
            report["assessments"][0]["dimensions"] = []

    f["refresh"](mutate_reports=omit)
    with pytest.raises(ValueError, match="transition-entry review"):
        transitions = TransitionReconciliation(
            _Guard(tmp_path, f["inputs"]), f["selection"], payload, {"case-a": f["binding"]}, original_subset=True
        )
        transitions.check(f["binding"], decision)


def test_only_enrolled_reports_and_selected_ledger_can_produce_cm_identifiers():
    """An earlier source-only attestation or empty enrolment cannot enter the identifier scope."""
    entry = {
        "source_position": 42,
        "source_id": "MIMCMREFv1:" + "a" * 64,
        "target_sha256": "1" * 64,
        "disposition": "SUPPORTED",
        "occurrences": 1,
        "primary_sha256": "2" * 64,
        "skeptic_sha256": "3" * 64,
    }
    ref = {"path": "cm-ledger.json", "sha256": "4" * 64}
    policy = {"profile": PROFILE, "owner_transitions": ref, "reviewed_positions": [entry]}
    request = {"inputs": {ref["path"]: ref["sha256"]}}
    manifest = {"inputs": {"p": entry["primary_sha256"], "s": entry["skeptic_sha256"]}}
    source = {"source_id": entry["source_id"], "original_case_id": "hist"}
    case = {
        "payload": {
            "source_position": 42,
            "source_id": entry["source_id"],
            "source_row": source,
            "occurrences": [{"row": source}],
        },
        "payload_sha256": entry["target_sha256"],
        "disposition": "SUPPORTED",
        "primary": {"reference": {"path": "p"}},
        "skeptic": {"reference": {"path": "s"}},
    }
    _scope(request, manifest, [case], policy)
    with pytest.raises(ValueError, match="No enrolled"):
        _scope(request, manifest, [case], dict(policy, reviewed_positions=[]))
    for key in ("p", "s"):
        with pytest.raises(ValueError, match="scientific reviewers differ"):
            _scope(request, {"inputs": dict(manifest["inputs"], **{key: "5" * 64})}, [case], policy)
    with pytest.raises(ValueError, match="ledger"):
        _scope({"inputs": {}}, manifest, [case], policy)
