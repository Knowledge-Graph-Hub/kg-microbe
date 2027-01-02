"""Synthetic checks for the MediaDive source gap audit, #2213, 2027-01-01."""

import io
import json
import os
import stat
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from scripts.adhoc import audit_culturemech_gaps as audit


def sources():
    """Use identical numeric IDs for media and solutions and repeat a missing child."""
    media = {"7": {"medium": {"id": 7}, "solutions": [{"id": 7}]}}
    child = {"solution_id": 2269, "solution": "Stock", "recipe_order": 11, "amount": 3, "unit": "ml"}
    stocks = {"7": {"id": 7, "recipe": [child, {"compound": "Water"}, dict(child, amount=10)]}}
    media["7"]["solutions"][0]["recipe"] = [dict(item) for item in stocks["7"]["recipe"]]
    return media, stocks


def test_parent_does_not_resolve_child_or_medium():
    """Parent links never transfer to a nested occurrence or another namespace."""
    native = audit.inventory(*sources())
    refs = {audit.STOCK + "7": ["CultureMech:000042"]}
    rows = list(audit.gaps(native, refs))
    assert [row["source"] for row in rows] == ["mediadive.medium:7", audit.PILOT]
    gap = rows[1]
    assert gap["definition"] == "missing"
    assert "cm_capture" not in gap
    assert gap["assignment_authorized"] is False
    assert [r["coordinate"] for r in gap["nested"]] == [
        "mediadive.solution:7#recipe/1",
        "mediadive.solution:7#recipe/3",
    ]
    assert [r["item"]["amount"] for r in gap["nested"]] == [3, 10]
    assert all(r["parent_ids"] == refs[audit.STOCK + "7"] for r in gap["nested"])
    assert [gap] == list(audit.gaps(native, refs, pilot=True))


def test_keep_embedded_definitions_separate():
    """Do not promote a child from a second snapshot or embedded source."""
    media, stocks = sources()
    media["7"]["solutions"].append({"id": 2269, "recipe": [{"compound": "Sugar"}]})
    api = audit.index_api({"count": 1, "data": list(media.values())}, {"count": 1, "data": [stocks["7"]]})
    row = next(audit.gaps(audit.inventory(media, stocks), {}, api, pilot=True))
    assert row["definition"] == row["cm_capture"] == "missing"
    assert row["same_payload"] is None
    assert row["cm_embedded"][0]["shape"] == "named_compound"
    assert row["kgm_embedded"][0]["medium_ids"] == []


def test_embedded_positions_and_comparisons():
    """Retain duplicate leaf uses with each original amount, separately per snapshot."""
    media, stocks = sources()
    leaves = [dict(id=2269, volume=v, unit="ml", recipe=[{"compound": "Sugar"}]) for v in (2, 7)]
    media["7"]["solutions"].extend(leaves)
    native = audit.inventory(media, stocks)
    api = audit.index_api({"count": 1, "data": [media["7"]]}, {"count": 1, "data": [stocks["7"]]})
    row = next(audit.gaps(native, {}, api, pilot=True))
    for key in ("kgm_embedded", "cm_embedded"):
        assert [r["coordinate"] for r in row[key]] == [audit.MEDIUM + "7#solutions/2", audit.MEDIUM + "7#solutions/3"]
        assert [r["item"] for r in row[key]] == leaves
        assert all(audit.sha(audit.encode(r["item"])) == r["sha256"] for r in row[key])
    plain = audit.summarize(list(audit.gaps(native, {}, pilot=True)), False)
    assert plain["kgm_embedded_positions"] == 2
    assert "cm_embedded_positions" not in plain and "nested_parent_comparison" not in plain
    changed = next(audit.gaps(native, {}, ({audit.STOCK + "7": {"id": 7}}, {}), pilot=True))
    absent = next(audit.gaps(native, {}, ({}, {}), pilot=True))
    assert audit.summarize([changed], True)["nested_parent_comparison"]["different"] == 2
    assert audit.summarize([absent], True)["nested_parent_comparison"]["missing"] == 2


def test_payload_comparison_preserves_quantity():
    """A shared ID or matching ingredient list alone does not imply an identical record."""
    media, stocks = sources()
    other = {"id": 2269, "recipe": [{"compound": "A", "amount": 10}]}
    stocks["2269"] = other
    api = audit.index_api({"count": 0, "data": []}, {"count": 1, "data": [other]})
    native = audit.inventory(media, stocks)
    assert next(audit.gaps(native, {}, api, True))["same_payload"] is True
    native[0][audit.PILOT] = {"id": 2269, "recipe": [{"compound": "A", "amount": 5}]}
    assert next(audit.gaps(native, {}, api, True))["same_payload"] is False


def test_label_match_is_never_a_source():
    """Keep ingredient-set matches and record references separate."""
    row = {"id": "CM", "kg_microbe_match": "mediadive.medium:7"}
    assert audit.project("x", "CM", audit.encode(row))["source_ref"] == ""
    row["media_term"] = {"term": {"id": "mediadive.medium:9"}}
    output = audit.project("x", "CM", audit.encode(row))
    assert output["source_ref"] == "mediadive.medium:9"
    assert output["ingredient_match"] == "mediadive.medium:7"
    with pytest.raises(ValueError, match="owner"):
        audit.project("x", "other", audit.encode(row))
    with pytest.raises(ValueError, match="source role"):
        audit.project("x", "CM", audit.encode({"id": "CM", "term": {"id": "mediadive.medium:7"}}))


def test_reject_ambiguous_or_drifting_inputs(tmp_path):
    """Fail on changed bytes, count mismatch, duplicate IDs and two component roles."""
    media, stocks = sources()
    stocks["7"]["recipe"][0]["compound_id"] = 1
    with pytest.raises(ValueError, match="Ambiguous"):
        audit.inventory(media, stocks)
    packet = {"count": 0, "data": []}
    with pytest.raises(ValueError, match="Partial"):
        audit.index_api(packet, {"count": 2, "data": [{"id": 4}]})
    with pytest.raises(ValueError, match="Duplicate"):
        audit.index_api(packet, {"count": 2, "data": [{"id": 4}, {"id": 4}]})
    (tmp_path / "input").write_bytes(b"{}")
    with pytest.raises(ValueError, match="Unexpected bytes"):
        audit.captures(tmp_path, {"input": audit.sha(b"{ }")})


def install_batch(monkeypatch, raw, code=0):
    """Emulate Git's batch pipes and retain the object requests for inspection."""
    requests = bytearray()
    batch = SimpleNamespace(
        stdin=SimpleNamespace(write=requests.extend, flush=lambda: None, close=lambda: None),
        stdout=io.BytesIO(raw),
        wait=lambda: code,
    )
    monkeypatch.setattr(audit.subprocess, "Popen", lambda *a, **k: nullcontext(batch))
    return requests


def test_batch_verifies_git_and_projection(monkeypatch):
    """Check ordering, multiple owners and the digest of the verified projection."""
    active = {"b": "CM2", "a": "CM1"}
    blobs = {"b": "oid2", "a": "oid1"}
    raw, projection = b"", b""
    for name, owner in sorted(active.items()):
        data = f"id: {owner}\nterm: {{id: 'mediadive.solution:7'}}\n".encode()
        raw += f"{blobs[name]} blob {len(data)}\n".encode() + data + b"\n"
        item = dict(
            file=name, record_id=owner, sha256=audit.sha(data), source_ref=audit.STOCK + "7", ingredient_match=""
        )
        projection += (json.dumps(item, sort_keys=True) + "\n").encode()
    install_batch(monkeypatch, raw)
    with pytest.raises(ValueError, match="projection"):
        audit.references([], active, blobs)
    monkeypatch.setattr(audit, "LINKED_HASH", audit.sha(projection))
    requests = install_batch(monkeypatch, raw)
    assert audit.references([], active, blobs) == {audit.STOCK + "7": ["CM1", "CM2"]}
    assert requests == b"oid1\noid2\n"
    install_batch(monkeypatch, raw, 1)
    with pytest.raises(ValueError, match="Git failed"):
        audit.references([], active, blobs)


def test_bad_git_response(monkeypatch):
    """Reject broken headers and short or improperly terminated content."""
    for response, reason in [
        (b"oid missing\n", "Unexpected"),
        (b"other blob 1\n", "Unexpected"),
        (b"oid tree 1\n", "Unexpected"),
        (b"oid blob -1\n", "Invalid"),
        (b"oid blob 2\na", "Truncated"),
        (b"oid blob 1\na!", "Truncated"),
    ]:
        install_batch(monkeypatch, response)
        with pytest.raises(ValueError, match=reason):
            audit.references([], {"x": "CM"}, {"x": "oid"})


def test_catalog_binds_revision_paths_and_active_set(tmp_path, monkeypatch):
    """Resolve both paths in the same revision before reading catalog or YAML."""
    catalog = b"file_path\tculturemech_id\tlifecycle_status\n"
    catalog += b"data/normalized_yaml/a.yaml\tCM1\tACTIVE\nold.yaml\tCM2\tDELETED\n"
    listing = b"100644 blob oid\ta.yaml\x00"
    resolved = f"{audit.CATALOG}\n{audit.TREE}\n".encode()
    monkeypatch.setattr(audit, "ACTIVE_COUNT", 1)
    prefix = ["git", "--no-replace-objects", "-C", str(tmp_path)]

    def respond(command):
        """Return the simulated Git response for each expected catalog command."""
        assert command[:4] == prefix
        if command[4] == "rev-parse":
            assert command[5:] == [
                f"{audit.COMMIT}:data/culturemech_recipe_catalog.tsv",
                f"{audit.COMMIT}:data/normalized_yaml",
            ]
            return resolved
        if command[4] == "cat-file":
            assert command[5:] == ["blob", audit.CATALOG]
            return catalog
        assert command[4:] == ["ls-tree", "-rz", audit.TREE]
        return listing

    monkeypatch.setattr(audit.subprocess, "check_output", respond)
    with pytest.raises(ValueError, match="Catalog changed"):
        audit.catalog(tmp_path)
    monkeypatch.setattr(audit, "CATALOG_HASH", audit.sha(catalog))
    path = "data/normalized_yaml/a.yaml"
    assert audit.catalog(tmp_path) == (prefix, {path: "CM1"}, {path: "oid"})
    listing = b"120000 blob oid\ta.yaml\x00"
    with pytest.raises(ValueError, match="member"):
        audit.catalog(tmp_path)
    listing = b"100644 blob oid\tb.yaml\x00"
    with pytest.raises(ValueError, match="paths differ"):
        audit.catalog(tmp_path)
    original = catalog
    for duplicate, reason in [(b"a.yaml\tCM1", "ID"), (b"data/normalized_yaml/a.yaml\tCM3", "path")]:
        catalog = original + duplicate + b"\tACTIVE\n"
        monkeypatch.setattr(audit, "CATALOG_HASH", audit.sha(catalog))
        with pytest.raises(ValueError, match="Duplicate catalog " + reason):
            audit.catalog(tmp_path)
    resolved = b"other\ntree\n"
    with pytest.raises(ValueError, match="revision"):
        audit.catalog(tmp_path)


def test_pilot_persists_only_one_row_and_refuses_overwrite(tmp_path, monkeypatch):
    """Exercise the report boundary with synthetic trusted inputs."""
    monkeypatch.setattr(audit, "catalog", lambda _: ())
    monkeypatch.setattr(audit, "references", lambda: {})
    monkeypatch.setattr(audit, "captures", lambda *a: sources())
    args = SimpleNamespace(generation=None, culturemech=None, capture=None, output=tmp_path / "report", pilot=True)
    previous = os.umask(0o022)
    try:
        receipt = audit.run(args)
    finally:
        os.umask(previous)
    assert stat.S_IMODE(args.output.stat().st_mode) == 0o600
    data = args.output.read_bytes()
    assert receipt["sha256"] == audit.sha(data)
    assert [row["source"] for row in json.loads(data)["rows"]] == [audit.PILOT]
    with pytest.raises(ValueError, match="new output"):
        audit.run(args)
    assert args.output.read_bytes() == data


def test_strict_nested_shape_and_embedded_coverage():
    """Count embedded copies once and refuse unseen children and mixed roles."""
    media, solutions = sources()
    parent = audit.STOCK + "7"
    assert audit.shape(media["7"], audit.MEDIUM + "7") == "medium"
    assert audit.shape({"recipe": []}, parent) == "no_recipe"
    assert audit.shape(solutions["7"], parent) == "named_compound"
    assert audit.shape({"recipe": [{"solution_id": 1}]}, parent) == "nested_only"
    for entry in [{"compound_id": 1}, {"condition": "sample"}]:
        assert audit.shape({"recipe": [{"solution_id": 1}, entry]}, parent) == "no_named_compound"
    assert len(audit.inventory(media, solutions)[2][audit.PILOT]) == 2
    media["7"]["solutions"][0]["recipe"][0]["solution_id"] = 9999
    with pytest.raises(ValueError, match="Embedded recipe"):
        audit.inventory(media, solutions)


def test_recipe_copies_require_same_parent_positions_and_values():
    """A known child alone cannot prove that a copied use has a standalone counterpart."""
    for damage in ("missing_parent", "amount", "position", "dropped_child"):
        media, solutions = sources()
        embedded = media["7"]["solutions"][0]
        if damage == "missing_parent":
            embedded["id"] = 999
        elif damage == "amount":
            embedded["recipe"][0]["amount"] = 2
        elif damage == "position":
            embedded["recipe"].reverse()
        else:
            embedded["recipe"].pop()
        with pytest.raises(ValueError, match="Embedded"):
            audit.inventory(media, solutions)
        with pytest.raises(ValueError, match="Embedded"):
            audit.index_api({"count": 1, "data": list(media.values())}, {"count": 1, "data": [solutions["7"]]})


def test_mixed_role_after_compound_is_rejected_in_optional_capture():
    """Check even a late mixed item in an otherwise unlinked historical recipe."""
    bad = {"id": 9, "recipe": [{"compound": "Water"}, {"solution_id": 7, "compound": "Sugar"}]}
    with pytest.raises(ValueError, match="Ambiguous component"):
        audit.shape(bad, audit.STOCK + "9")
    with pytest.raises(ValueError, match="Ambiguous component"):
        audit.index_api({"count": 0, "data": []}, {"count": 1, "data": [bad]})
    packet = {"medium": {"id": 8}, "solutions": [bad]}
    with pytest.raises(ValueError, match="Ambiguous component"):
        audit.index_api({"count": 1, "data": [packet]}, {"count": 0, "data": []})


def test_source_id_and_record_role():
    """Reject keys that contradict structured IDs or owner roles."""
    media, solutions = sources()
    with pytest.raises(ValueError, match="medium ID"):
        audit.inventory({"8": media["7"]}, solutions)
    with pytest.raises(ValueError, match="solution ID"):
        audit.inventory(media, {"8": solutions["7"]})
    row = {"id": "CM", "term": {"id": audit.PILOT}, "media_term": {"term": {"id": audit.MEDIUM + "7"}}}
    with pytest.raises(ValueError, match="Mixed"):
        audit.project("x", "CM", audit.encode(row))


def test_parent_capture_is_optional_and_independent():
    """A linked parent can be absent or different in the comparison."""
    media, stocks = sources()
    parent = audit.STOCK + "7"
    refs = {parent: ["CM1"]}

    def edge(api):
        """Extract the pilot occurrence under the selected comparison snapshot."""
        row = next(audit.gaps(audit.inventory(media, stocks), refs, api, pilot=True))
        return row["nested"][0]

    assert "parent_cm_sha256" not in edge(None)
    assert edge(({}, {}))["parent_same_payload"] is None
    assert edge(({}, {}))["parent_cm_sha256"] is None
    assert edge(({parent: stocks["7"]}, {}))["parent_same_payload"] is True
    other = {"id": 7, "recipe": []}
    changed = edge(({parent: other}, {}))
    assert changed["parent_same_payload"] is False
    assert changed["parent_cm_sha256"] == audit.sha(audit.encode(other))


def test_plan_capture_full_output_and_preflight(tmp_path, monkeypatch):
    """Check preflight ordering, report provenance and aggregate counts."""
    args = SimpleNamespace(generation=None, culturemech=None, capture=tmp_path, output=None, pilot=True)
    with pytest.raises(ValueError, match="requires --output"):
        audit.run(args)
    args.output = tmp_path / "absent" / "report"
    with pytest.raises(ValueError, match="directory"):
        audit.run(args)
    args.output, args.pilot = None, False
    media, stocks = sources()
    snapshot = ({"count": 1, "data": [media["7"]]}, {"count": 1, "data": [stocks["7"]]})
    monkeypatch.setattr(audit, "captures", lambda folder, pins: snapshot if pins is audit.API else (media, stocks))
    monkeypatch.setattr(audit, "catalog", lambda _: ([], {"x": "CM"}, {}))
    monkeypatch.setattr(audit, "references", lambda *a: {})
    plan = audit.run(args)
    assert plan["mode"] == "plan" and plan["catalog_records"] == 1
    assert plan["cross_audit_lineage_verified"] is False
    assert plan["culturemech_commit"] == audit.COMMIT and plan["catalog_oid"] == audit.CATALOG
    args.output = tmp_path / "report"
    with pytest.raises(ValueError, match="gap set"):
        audit.run(args)
    assert not args.output.exists()
    monkeypatch.setattr(audit, "GAP_COUNTS", {"mediadive.medium": 1, "mediadive.solution": 2})
    result = audit.run(args)
    assert result["summary"] == {
        "solution_shapes": {"missing": 1, "named_compound": 1},
        "nested_positions": {"missing": 2, "named_compound": 0},
        "referenced_children": 1,
        "kgm_embedded_positions": 1,
        "cm_embedded_positions": 1,
        "nested_parent_comparison": {"equal": 2, "different": 0, "missing": 0},
        "different_standalone_solutions": 0,
        "identical_media": 1,
    }
    assert result["summary"] == json.loads(args.output.read_bytes())["summary"]
    assert result["sha256"] == audit.sha(args.output.read_bytes())
