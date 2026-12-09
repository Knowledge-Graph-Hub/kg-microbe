"""Exercise the complete-input and original coordinate checks of the MediaDive v2 replay."""

import hashlib

import pytest

from kg_microbe.utils.ingredient_bundle_contract import canonical_json
from scripts.adhoc.replay_mediadive_1855_source import observed_rows


def test_original_dictionary_must_be_complete(tmp_path):
    """A source-preserving truncation must fail before position matching (#1990)."""
    original = {"1": {"id": 1, "recipe": [{"compound_id": 1855}]}, "2": {"id": 2, "recipe": []}}
    path = tmp_path / "solutions.json"
    raw = canonical_json(original)
    path.write_bytes(raw)
    pin = hashlib.sha256(raw).hexdigest()
    assert set(observed_rows(path, pin)) == {"mediadive.solution:1#recipe/1"}
    del original["2"]
    path.write_bytes(canonical_json(original))
    with pytest.raises(ValueError, match="full solution dictionary"):
        observed_rows(path, pin)


def test_two_outer_records_cannot_claim_one_solution_id(tmp_path):
    """An inner identifier cannot overwrite another record's coordinate."""
    path = tmp_path / "solutions.json"
    raw = canonical_json({"1": {"id": 1}, "2": {"id": 1}})
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="identifiers disagree"):
        observed_rows(path, hashlib.sha256(raw).hexdigest())
