"""Contract tests for literal KG-Microbe history and source-role reconciliation."""

import csv
import hashlib
import json
import os
import stat
import sys

import pytest

from scripts.adhoc import audit_mim_legacy_keys as audit

BUFFER = "kgmicrobe.ingredient:buffer"
PRODUCT = "kgmicrobe.compound:X"
SECOND = "kgmicrobe.compound:x"
OWNER = "MIM:0000001"


def _input(root, source, records):
    path = root / f"{source}.tsv"
    columns = audit.ROLES[source] + audit.DETAILS[source]
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    return path


@pytest.fixture
def inputs(tmp_path):
    """One ambiguous recipe key and distinct case-sensitive product/substrate keys."""
    return {
        "lookup": _input(
            tmp_path,
            "lookup",
            [
                dict(key=BUFFER, trial_id=OWNER, lookup="shared", problem="AMBIGUOUS_ALIAS"),
            ],
        ),
        "prior_build": _input(
            tmp_path,
            "prior_build",
            [
                dict(
                    legacy_key=PRODUCT,
                    direct_evidence="no_current_trial_object",
                    next_review="manual_identity",
                    candidate_mim_id=OWNER,
                ),
            ],
        ),
        "source": _input(
            tmp_path,
            "source",
            [
                dict(
                    source_id=SECOND,
                    producer="MicrobeDecoder",
                    source_scope="candidate_role_only",
                    source_target_ids="[]",
                ),
                dict(
                    source_id="CHEBI:1", producer="Rhea", source_scope="reaction_input", source_target_ids='["CHEBI:1"]'
                ),
            ],
        ),
        "mediadive": _input(
            tmp_path,
            "mediadive",
            [dict(object=BUFFER, predicate="biolink:has_part", source_assertion_id=f"position:{n}") for n in [1, 2]],
        ),
        "metatraits": _input(
            tmp_path,
            "metatraits",
            [
                dict(placeholder_id=PRODUCT, predicate="biolink:produces", edge_count="6"),
            ],
        ),
        "microbedecoder": _input(
            tmp_path,
            "microbedecoder",
            [
                dict(object_curie=SECOND, predicate="biolink:consumes", identity_approved="false"),
            ],
        ),
        "historical_review": _input(
            tmp_path,
            "historical_review",
            [
                dict(kg_microbe_node_id=BUFFER, mim_id=BUFFER, mapping_status=status)
                for status in ["MAPPED", "REJECTED"]
            ],
        ),
    }


def test_roles_retained_without_combining_forms_or_minting_lookups(inputs):
    """Duplicate columns in one row count once, while distinct assertions remain distinct."""
    summary, states, observations = audit.audit(inputs)
    assert states == {BUFFER: "shared", SECOND: "additional", PRODUCT: "earlier_only"}
    assert summary["assignment_authorized"] is False
    assert summary["input_rows"]["source"] == 2
    assert sum(item["rows"] for item in summary["inventory"]) == 2
    assert [r["details"]["mapping_status"] for r in observations[BUFFER] if r["source"] == "historical_review"] == [
        "MAPPED",
        "REJECTED",
    ]
    assert [r["line_end"] for r in observations[BUFFER] if r["source"] == "mediadive"] == [2, 3]
    assert {item["source"] for item in observations[SECOND]} == {"source", "microbedecoder"}
    assert {item["source"] for item in observations[PRODUCT]} == {"metatraits", "prior_build"}


def test_replay_and_private_canary(inputs, tmp_path):
    """Single-key and full audits agree, including output hashes and locators."""
    one = audit.audit(inputs, pilot=BUFFER)
    all_keys = audit.audit(inputs)
    assert one[1] == {BUFFER: "shared"}
    assert one[2][BUFFER] == all_keys[2][BUFFER]
    target = tmp_path / "saved"
    audit.write_audit(target, all_keys)
    with pytest.raises(FileExistsError):
        audit.write_audit(target, all_keys)
    summary = json.loads((target / "summary.json").read_text())
    again = tmp_path / "again"
    audit.write_audit(again, audit.audit(dict(reversed(inputs.items()))))
    for name, digest in summary["output_sha256"].items():
        assert hashlib.sha256((target / name).read_bytes()).hexdigest() == digest
        assert (again / name).read_bytes() == (target / name).read_bytes()
    with (target / "keys.tsv").open() as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        assert len(reader.fieldnames) == len(set(reader.fieldnames))
        assert next(row for row in reader if row["key"] == BUFFER)["mediadive_rows"] == "2"
    with pytest.raises(ValueError, match="unmatched"):
        audit.audit(inputs, pilot="kgmicrobe.compound:absent")


def test_pilot_checks_unselected_candidates(inputs, tmp_path):
    """The pilot restricts output only, even for queued keys with no lookup."""
    _input(
        tmp_path,
        "prior_build",
        [
            dict(
                legacy_key=PRODUCT,
                direct_evidence="no_current_trial_object",
                next_review="manual_identity",
                candidate_mim_id="bad",
            )
        ],
    )
    with pytest.raises(ValueError, match="earlier-only"):
        audit.audit(inputs, pilot=BUFFER)
    _input(
        tmp_path, "prior_build", [dict(legacy_key=BUFFER, candidate_mim_id=OWNER, next_review="resolve_per_occurrence")]
    )
    row = dict(key=PRODUCT, trial_id=OWNER, lookup="missing")
    _input(tmp_path, "lookup", [dict(key=BUFFER, trial_id=OWNER, lookup="shared", problem="AMBIGUOUS_ALIAS"), row, row])
    with pytest.raises(ValueError, match="Duplicate"):
        audit.audit(inputs, pilot=BUFFER)


def test_cli_private_receipt(inputs, tmp_path, monkeypatch, capsys):
    """Under a normal umask even detached files stay private and stdout includes the output hashes."""
    original = audit.audit
    monkeypatch.setattr(audit, "audit", lambda paths, pilot: original(inputs, pilot=pilot))
    argv = ["audit", "--lookup", "a", "--prior-build", "b", "--source", "c", "--mediadive", "d", "--pilot", BUFFER]
    monkeypatch.setattr(sys, "argv", argv)
    audit.main()
    assert "output_sha256" not in json.loads(capsys.readouterr().out)
    out = tmp_path / "new" / "private"
    monkeypatch.setattr(sys, "argv", [*argv, "--output", str(out)])
    previous = os.umask(0o022)
    try:
        audit.main()
    finally:
        os.umask(previous)
    for folder in (out.parent, out):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    for name in ("keys.tsv", "observations.jsonl", "summary.json"):
        assert stat.S_IMODE((out / name).stat().st_mode) == 0o600
    receipt = json.loads(capsys.readouterr().out)
    assert receipt == json.loads((out / "summary.json").read_text())
    assert receipt["cross_audit_lineage_verified"] is False
    assert set(receipt["output_sha256"]) == {"keys.tsv", "observations.jsonl"}


def test_parallel_report_parent(inputs, tmp_path, monkeypatch):
    """A sibling can create the intermediate directory without acquiring our leaf."""
    report = audit.audit(inputs)
    common = tmp_path / "common"
    leaf = common / "first"
    empty = common / "second"
    raced = common / "raced"
    mkdir = audit.Path.mkdir

    def sibling(path, *args, **kwargs):
        """Insert a sibling or a blocking file between the parent check and the real mkdir."""
        if path == common and not path.exists():
            mkdir(common, mode=0o700)
            mkdir(empty, mode=0o700)
        if path == raced and not path.exists():
            raced.write_text("keep")
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(audit.Path, "mkdir", sibling)
    audit.write_audit(leaf, report)
    assert (leaf / "summary.json").is_file()
    assert empty.is_dir() and not list(empty.iterdir())
    with pytest.raises(FileExistsError) as existing:
        audit.write_audit(empty, report)
    assert existing.value.filename == str(empty)
    assert not list(empty.iterdir())
    with pytest.raises(FileExistsError) as collision:
        audit.write_audit(raced / "child", report)
    assert collision.value.filename == str(raced)
    assert raced.read_text() == "keep"
    blocker = common / "file"
    blocker.write_text("retain")
    with pytest.raises((NotADirectoryError, FileExistsError)):
        audit.write_audit(blocker / "child", report)
    assert blocker.read_text() == "retain"


def test_historical_review_roles_are_distinct(inputs, tmp_path):
    """A target-only reference must not count as a legacy node ID."""
    _input(
        tmp_path,
        "historical_review",
        [
            dict(kg_microbe_node_id=BUFFER, mim_id=BUFFER, culturemech_term_id=SECOND),
            dict(kg_microbe_node_id="CHEBI:1", mim_id=SECOND),
        ],
    )
    out = tmp_path / "roles"
    audit.write_audit(out, audit.audit(inputs))
    with (out / "keys.tsv").open() as stream:
        rows = {r["key"]: r for r in csv.DictReader(stream, delimiter="\t")}
    for key, expected in [(BUFFER, ["1", "1", "1", "0"]), (SECOND, ["2", "0", "1", "1"])]:
        assert [
            rows[key][column]
            for column in (
                "historical_review_rows",
                "historical_kg_microbe_node_id_rows",
                "historical_mim_id_rows",
                "historical_culturemech_term_id_rows",
            )
        ] == expected


def test_raw_input_digest_and_lines(inputs, tmp_path):
    """A BOM and a quoted multiline field must retain both digest and physical line numbers."""
    path = _input(tmp_path, "historical_review", [dict(kg_microbe_node_id=BUFFER, ingredient_name="a\nb")])
    data = b"\xef\xbb\xbf" + path.read_bytes().replace(b"\n", b"\r\n")
    path.write_bytes(data)
    summary, _, observations = audit.audit(inputs, pilot=BUFFER)
    assert summary["input_sha256"]["historical_review"] == hashlib.sha256(data).hexdigest()
    (row,) = [item for item in observations[BUFFER] if item["source"] == "historical_review"]
    assert row["details"]["ingredient_name"] == "a\r\nb"
    assert row["line_end"] == 3


def test_temporary_replacement_during_parse(inputs, monkeypatch):
    """Reinstating the initial bytes after parsing must not mask a different observation."""
    original = audit._rows

    def substituted(source, path, *args):
        """Change just the input consumed by the CSV parser."""
        if source != "mediadive":
            yield from original(source, path, *args)
            return
        saved = path.read_bytes()
        try:
            path.write_bytes(saved.replace(b"position:1", b"position:99"))
            yield from original(source, path, *args)
        finally:
            path.write_bytes(saved)

    monkeypatch.setattr(audit, "_rows", substituted)
    with pytest.raises(ValueError, match="changed"):
        audit.audit(inputs)


@pytest.mark.parametrize(
    "lookup,resolved,problem",
    [
        ("proposed", "MIM:0000002", ""),
        ("shared", OWNER, "AMBIGUOUS_ALIAS"),
        ("missing", OWNER, ""),
        ("prior_unique", "", ""),
        ("shared", "", ""),
        ("unsupported", "", ""),
    ],
)
def test_refuse_inconsistent_trial_result(inputs, tmp_path, lookup, resolved, problem):
    """A shared or missing key cannot silently acquire an owner."""
    _input(tmp_path, "lookup", [dict(key=BUFFER, trial_id=OWNER, lookup=lookup, resolved_id=resolved, problem=problem)])
    with pytest.raises(ValueError):
        audit.audit(inputs)


def test_source_drift_and_conflicting_claims(inputs, tmp_path, monkeypatch):
    """Fail if a source changes or a trial key is called absent by the queue."""
    original = audit._rows

    def changing(source, path, *args):
        """Simulate an edit immediately after reading the provider inventory."""
        yield from original(source, path, *args)
        if source == "source":
            with path.open("a") as stream:
                stream.write("\n")

    with monkeypatch.context() as m:
        m.setattr(audit, "_rows", changing)
        with pytest.raises(ValueError, match="changed"):
            audit.audit(inputs)
    _input(tmp_path, "prior_build", [dict(legacy_key=BUFFER, direct_evidence="no_current_trial_object")])
    with pytest.raises(ValueError, match="Overlapping"):
        audit.audit(inputs)
    inputs["source"].write_text("source_id\tsource_id\n")
    with pytest.raises(ValueError, match="Wrong columns"):
        audit.audit(inputs)


def test_distinct_provider_keys_with_same_target(inputs, tmp_path):
    """Preserve source-specific ambiguity without counting a target as a source ID."""
    _input(
        tmp_path,
        "source",
        [
            dict(
                producer="MediaDive",
                source_id=f"provider:{n}",
                source_target_ids=json.dumps([BUFFER]),
                candidate_mim_ids=json.dumps([OWNER]),
                withheld_mim_ids="[]",
            )
            for n in (1, 2)
        ],
    )
    result = audit.audit(inputs)
    entries = [e for e in result[2][BUFFER] if e["source"] == "source"]
    assert [e["details"]["source_id"] for e in entries] == ["provider:1", "provider:2"]
    assert all(e["columns"] == ["source_target_ids"] for e in entries)
    out = tmp_path / "summary"
    audit.write_audit(out, result)
    with (out / "keys.tsv").open() as stream:
        row = next(r for r in csv.DictReader(stream, delimiter="\t") if r["key"] == BUFFER)
    assert (row["lookup"], row["direct_source_id_rows"], row["source_target_rows"]) == ("shared", "0", "2")


def test_keep_distinct_field_evidence(inputs, tmp_path):
    """Source columns and providers remain distinct for shared record and object IDs."""
    _input(
        tmp_path,
        "microbedecoder",
        [
            dict(
                object_curie=SECOND,
                source_column=label,
                source_literal="sugar",
                source_record="row-7",
                primary_knowledge_source=f"infores:{label}",
                identity_approved="false",
            )
            for label in ("field1", "field2")
        ],
    )
    items = [e["details"] for e in audit.audit(inputs)[2][SECOND] if e["source"] == "microbedecoder"]
    assert [r["source_column"] for r in items] == ["field1", "field2"]
    assert [r["primary_knowledge_source"] for r in items] == ["infores:field1", "infores:field2"]
    assert all(r["source_literal"] == "sugar" and r["identity_approved"] == "false" for r in items)


@pytest.mark.parametrize(
    "owner,route",
    [
        ("MIM:0000002", "resolve_per_occurrence"),
        ("wrong", "resolve_per_occurrence"),
        (OWNER, "review_prior_supported"),
        (OWNER, "review_prior_hold"),
    ],
)
def test_require_owner_and_route_agreement(inputs, tmp_path, owner, route):
    """Reject cross-table conflicts even when the lookup table is consistent on its own."""
    _input(tmp_path, "prior_build", [dict(legacy_key=BUFFER, candidate_mim_id=owner, next_review=route)])
    with pytest.raises(ValueError, match="Contradictory"):
        audit.audit(inputs)


@pytest.mark.parametrize("bad", [" x", "two words", "one\nkey", "one\tkey", "end ", ""])
def test_refuse_malformed_literals(inputs, tmp_path, bad):
    """Never coerce invalid slugs into historical identifiers."""
    _input(tmp_path, "metatraits", [dict(placeholder_id="kgmicrobe.ingredient:" + bad)])
    with pytest.raises(ValueError, match="Malformed"):
        audit.audit(inputs)
