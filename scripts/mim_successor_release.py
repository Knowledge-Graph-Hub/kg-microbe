"""Authenticate a current MIM mapping and companion review against the December release."""

import json
from itertools import dropwhile

from scripts.mim_reviewed_release import DISPOSITION_FIELDS, _safe_relative, _sha256, _table, _unique_object, row_sha256

RECIPE = "reviewed_sssom_successor_v1"
DIRECTORY = "reports/successor_sssom_20261208/"
SELECTION = DIRECTORY + "release-selection.json"
MAPPING = DIRECTORY + "mapping-review.json"
COMPANION = DIRECTORY + "companion-review.json"
POLICY = DIRECTORY + "policy-review.json"
HISTORY = DIRECTORY + "december-dispositions.tsv"
KIND = "mim-reviewed-successor/v1"
# The official December manifest and reviewed policy fix the independent historical authority.
DECEMBER_SOURCE = "3d9f1ac412209266034319542f225918b78b4e6a8e0658b53ee0689b4fb4dafe"
DECEMBER_REVIEW = "81b015e0757178a3793419205bd2db71c7040a35bab1a14af831c168c004eab7"
DECEMBER_DISPOSITIONS = "f1616e0275447b1906d6f08adecca33570b97422806d674054e1d700b6f9818c"
DECEMBER_WITHDRAWALS = "0cd826da9b60743f6d055988d5ca8ba46d1a2d52b1300f982d1c368dda2486f4"
DECEMBER_SEMANTICS = "ba63481d6d61e011cdc1ae02885c3cf239de5d5932162003165126c0141926d3"


def _require(condition, message):
    if not condition:
        raise ValueError("Invalid MIM successor: " + message)


def _document(documents, name):
    return json.loads(documents[name], object_pairs_hook=_unique_object)


def archived_selection(manifest):
    """Identify the exact current review files and the separately frozen historical decision table."""
    selection = manifest.get("successor_selection")
    _require(
        isinstance(selection, dict)
        and selection.get("kind") == KIND
        and selection.get("mapping_review") == MAPPING
        and selection.get("companion_review") == COMPANION
        and selection.get("policy_review") == POLICY
        and selection.get("mapping_review_sha256") == manifest["review_sha256"]
        and selection.get("source_sha256") == manifest["source_sha256"]
        and selection.get("previous_policy_sha256") == DECEMBER_SEMANTICS
        and manifest.get("withdrawals", {}).get("manifest_sha256") == DECEMBER_WITHDRAWALS,
        "release selection, mapping policy or historical withdrawals differ",
    )
    return {
        SELECTION: selection["selection_sha256"],
        MAPPING: selection["mapping_review_sha256"],
        COMPANION: selection["companion_review_sha256"],
        POLICY: selection["policy_review_sha256"],
        "MAPPING_SEMANTICS.md": selection["current_policy_sha256"],
        HISTORY: DECEMBER_DISPOSITIONS,
    }


def _triple(row):
    return (row["subject_id"], row["predicate_id"], row["object_id"])


def verify_selection(manifest, documents, archive_digests, dispositions):
    """Bind every reviewed source and owner, the paired selector and all historical exclusions."""
    selection = manifest["successor_selection"]
    selector_keys = {
        "kind",
        "source_sha256",
        "mapping_review_sha256",
        "companion_review_sha256",
        "policy_review_sha256",
    }
    _require(
        _document(documents, SELECTION) == {key: selection[key] for key in selector_keys}, "archived selector differs"
    )
    mapping, companion, policy = (_document(documents, name) for name in (MAPPING, COMPANION, POLICY))
    _require(
        mapping.get("source_sssom") == manifest["source_sssom"]
        and mapping.get("source_sha256") == manifest["source_sha256"]
        and mapping.get("owner_resolution") == "registered-permanent-withholds/v1"
        and "identity_projection" not in mapping
        and companion.get("base_review") == MAPPING
        and companion.get("base_review_sha256") == manifest["review_sha256"]
        and policy.get("current_policy_sha256") == selection["current_policy_sha256"]
        and policy.get("previous_policy_sha256") == DECEMBER_SEMANTICS,
        "current source, companion or policy is bound to another review",
    )
    for review in (mapping, companion):
        for group in ("inputs", "record_inputs"):
            _require(isinstance(review.get(group), dict) and review[group], "missing " + group)
            for name, digest in review[group].items():
                _safe_relative(name, group)
                _require(archive_digests.get(name) == _sha256(digest, name), "changed archive input " + name)
    claims = companion["claims_file"]
    _safe_relative(claims, "companion claims")
    _require(archive_digests.get(claims) == _sha256(companion["claims_sha256"], claims), "companion claims differ")
    _require(
        mapping["inputs"].get(POLICY) == selection["policy_review_sha256"], "policy review missing from mapping inputs"
    )
    _require(mapping["inputs"].get("MAPPING_SEMANTICS.md") == policy["current_policy_sha256"], "mapping policy differs")

    source = documents[manifest["source_sssom"]].decode("utf-8")
    body = dropwhile(lambda line: line.startswith("#"), source.splitlines(keepends=True))
    _, rows = _table("".join(body), "source")
    _require(len(rows) == len(dispositions) == len(mapping["decisions"]), "incomplete current dispositions")
    for position, (row, decision, emitted) in enumerate(zip(rows, mapping["decisions"], dispositions, strict=True), 1):
        owner = decision["owner_record"]
        fields = ("row_sha256", "owner_record", "review_reason", "review_evidence", "evidence_key", "disposition")
        _require(
            decision["source_position"] == position
            and emitted["source_position"] == str(position)
            and _triple(row) == _triple(emitted)
            and row_sha256(row) == decision["row_sha256"]
            and all(decision[key] == emitted[key] for key in fields)
            and mapping["record_inputs"].get(owner) == emitted["owner_record_sha256"]
            and decision["review_evidence"] in mapping["inputs"],
            f"current disposition or owner differs at {position}",
        )

    header, history = _table(documents[HISTORY].decode("utf-8"), HISTORY)
    _require(tuple(header) == DISPOSITION_FIELDS, "historical decision columns differ")
    previous = {_triple(row) for row in history if row["disposition"] == "SUPPORTED"}
    positive = [_triple(row) for row in dispositions if row["disposition"] == "SUPPORTED"]
    current = set(positive)
    _require(len(positive) == len(current), "duplicate supported mapping")
    withdrawn = {str(position) for position in manifest["withdrawals"]["positions"]}
    _require(
        not any(_triple(row) in current for row in history if row["source_position"] in withdrawn),
        "a historical withdrawal returned to the supported partition",
    )
    counts = {
        "december_supported": len(previous),
        "kept": len(previous & current),
        "new": len(current - previous),
        "withdrawn_from_supported": len(previous - current),
    }
    _require(
        all(type(selection.get(key)) is int and selection[key] == count for key, count in counts.items()),
        "release transition counts differ",
    )
    return history
