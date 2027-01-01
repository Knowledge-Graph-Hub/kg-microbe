"""Synthetic checks for the MediaDive source gap audit, #2213, 2027-01-01."""

import io
import json
from types import SimpleNamespace

import pytest

from scripts.adhoc import audit_culturemech_gaps as audit


def sources():
    """Use identical numeric IDs for media and solutions and repeat a missing child."""
    media = {"7": {"medium": {"id": 7}, "solutions": [{"id": 7}]}}
    child = {"solution_id": 2269, "solution": "Stock", "recipe_order": 11, "amount": 3, "unit": "ml"}
    stocks = {"7": {"id": 7, "recipe": [child, {"compound": "Water"}, dict(child, amount=10)]}}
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
    api = audit.index_api({"count": 1, "data": list(media.values())}, {"count": 0, "data": []})
    row = next(audit.gaps(audit.inventory(media, stocks), {}, api, pilot=True))
    assert row["definition"] == row["cm_capture"] == "missing"
    assert row["same_payload"] is None
    assert row["cm_embedded"][0]["shape"] == "named_compound"
    assert row["kgm_embedded"][0]["medium_ids"] == []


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


def test_batch_verifies_git_and_projection(monkeypatch):
    """Simulate the read-only Git response including an altered catalog projection."""
    data = b"id: CM\nterm: {id: 'mediadive.solution:7'}\n"
    header = f"oid blob {len(data)}\n".encode()
    batch = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(header + data + b"\n"), wait=lambda: 0)
    from contextlib import nullcontext

    monkeypatch.setattr(audit.subprocess, "Popen", lambda *a, **k: nullcontext(batch))
    with pytest.raises(ValueError, match="projection"):
        audit.references([], {"x": "CM"}, {"x": "oid"})


def test_pilot_persists_only_one_row_and_refuses_overwrite(tmp_path, monkeypatch):
    """Exercise the report boundary with synthetic trusted inputs."""
    monkeypatch.setattr(audit, "catalog", lambda _: ())
    monkeypatch.setattr(audit, "references", lambda: {})
    monkeypatch.setattr(audit, "captures", lambda *a: sources())
    args = SimpleNamespace(generation=None, culturemech=None, capture=None, output=tmp_path / "report", pilot=True)
    receipt = audit.run(args)
    data = args.output.read_bytes()
    assert receipt["sha256"] == audit.sha(data)
    assert [row["source"] for row in json.loads(data)["rows"]] == [audit.PILOT]
    with pytest.raises(ValueError, match="new output"):
        audit.run(args)
    assert args.output.read_bytes() == data
