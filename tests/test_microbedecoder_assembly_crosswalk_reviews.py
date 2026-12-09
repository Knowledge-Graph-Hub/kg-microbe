"""Protect the four reviewed literal pre-fold joins in KG-Microbe #2109."""

import hashlib
import io
import json
from pathlib import Path

import pytest

from kg_microbe.transform_utils.microbedecoder.crosswalk_quarantine import (
    ASSEMBLY_REVIEWS,
    ASSEMBLY_REVIEWS_SHA256,
    ASSEMBLY_SOURCE_SHA256,
    FOUR_SOURCE_REVIEWS,
    FOUR_SOURCE_REVIEWS_SHA256,
    CrosswalkQuarantine,
    QuarantinePolicy,
)
from tests.microbedecoder_quarantine_fixtures import write_fixture_quarantine_policy


def test_retained_four_september_occurrences_and_molecular_record_ids():
    """Check both native sources and the two differently sourced JW 200 rows."""
    payload = ASSEMBLY_REVIEWS.read_bytes()
    assert hashlib.sha256(payload).hexdigest() == ASSEMBLY_REVIEWS_SHA256
    reviews = json.loads(payload)
    assert reviews["native_csv_sha256"] == ASSEMBLY_SOURCE_SHA256
    assert {n: case["assembly"]["tax_id"] for n, case in reviews["cases"].items()} == {"19969": 509192, "19976": 880478}
    assert [(row["ordinal"], row["object"], row["original_object"]) for row in reviews["release"]] == [
        (7773541, "NCBITaxon:1773", ""),
        (7773542, "NCBITaxon:868191", ""),
        (7773543, "NCBITaxon:868191", "gold:Go0008086"),
        (7773544, "gold:Go0001640", ""),
    ]
    assert len({row["occurrence_id"] for row in reviews["release"] if row["eligible"]}) == 4


def test_substituted_review_rejected_even_for_an_unrelated_fixture_source(tmp_path: Path):
    """A changed bundled evidence byte is detected before any supplemental decision can run."""
    raw = tmp_path / "database.csv"
    raw.write_text("LPSN_ID,NCBI_Taxonomy_ID,GOLD_Organism_ID,BacDive_ID\n1,42,,1\n")
    path = write_fixture_quarantine_policy(raw, tmp_path / "fixture-policy", selected=())
    policy = QuarantinePolicy.load(path)
    with pytest.raises(ValueError, match="assembly review bytes differ"):
        CrosswalkQuarantine(
            policy,
            path.with_name(policy.decisions_file),
            path.with_name(policy.evidence_file),
            assembly_reviews=io.StringIO(ASSEMBLY_REVIEWS.read_text().replace('"SR4"', '"JW 200"')),
        )


def test_four_source_numeric_and_gold_origins_remain_distinct():
    """Check eight original source occurrences and four separately retained assemblies."""
    data = FOUR_SOURCE_REVIEWS.read_bytes()
    assert hashlib.sha256(data).hexdigest() == FOUR_SOURCE_REVIEWS_SHA256
    cases = json.loads(data)["cases"]
    expected_originals = {
        "15348": (7682711, 7682712, 7682713),
        "15362": (7750708, 7750709, 7750710),
        "20503": (7961830, 7961831, 7961832),
        "20527": (7779193, 7779194, 7779195),
    }
    assert set(cases) == set(expected_originals)
    unique = set()
    for n, (numeric, gold, assembly) in expected_originals.items():
        case = cases[n]
        numeric_row, gold_row, assembly_row = [
            case[k] for k in ("numeric_original", "gold_original", "assembly_original")
        ]
        assert tuple(int(r["row_number"]) for r in (numeric_row, gold_row, assembly_row)) == (numeric, gold, assembly)
        assert (
            numeric_row["target"]
            == case["gold_declaration"]["xref"]
            == "NCBITaxon:" + case["native"]["NCBI_Taxonomy_ID"]
        )
        assert (gold_row["original_object"] or gold_row["target"]) == case["gold_declaration"]["id"]
        assert bool(gold_row["original_object"]) == (n == "15362")
        assert assembly_row["target"] == "ncbi.assembly:" + case["assembly"]["accession"]
        unique.update(r["occurrence_id"] for r in (numeric_row, gold_row, assembly_row))
    assert len(unique) == 12


@pytest.mark.parametrize("group", ["2109", "edge-470"])
def test_supplement_dispatches_both_exact_columns_and_preserves_adjacent_record(tmp_path, monkeypatch, group):
    """Two source tokens dispatch once; the identical neighbor, assembly and BacDive links survive."""
    import csv

    from kg_microbe.transform_utils.microbedecoder import crosswalk_quarantine as guards

    raw = tmp_path / "database.csv"
    raw.write_text("LPSN_ID,NCBI_Taxonomy_ID,GOLD_Organism_ID,BacDive_ID\n1,42,Go77,14\n1,42,Go77,14\n")
    source_sha = hashlib.sha256(raw.read_bytes()).hexdigest()
    policy_path = write_fixture_quarantine_policy(raw, tmp_path / "policy")
    policy = QuarantinePolicy.load(policy_path)
    native = next(csv.DictReader(io.StringIO(raw.read_text())))
    metadata = {
        "cases": {
            "1": {
                "native": native,
                "gss_chain": [{"record_no": "1"}],
                "raw_record_sha256": guards.crosswalk_raw_record_sha256(native),
                "assembly": {"accession": "GCA_000111111.1"},
            }
        }
    }
    payload = json.dumps(metadata)
    empty = '{"cases": {}}'
    old, new = (payload, empty) if group == "2109" else (empty, payload)
    monkeypatch.setattr(guards, "ASSEMBLY_REVIEWS_SHA256", hashlib.sha256(old.encode()).hexdigest())
    monkeypatch.setattr(guards, "FOUR_SOURCE_REVIEWS_SHA256", hashlib.sha256(new.encode()).hexdigest())
    monkeypatch.setattr(guards, "ASSEMBLY_SOURCE_SHA256", source_sha)
    with pytest.raises(ValueError, match="requires its reviewed assembly crosswalks"):
        CrosswalkQuarantine(
            policy,
            policy_path.with_name(policy.decisions_file),
            policy_path.with_name(policy.evidence_file),
            assembly_reviews=io.StringIO(old),
        )
    guard = CrosswalkQuarantine(
        policy,
        policy_path.with_name(policy.decisions_file),
        policy_path.with_name(policy.evidence_file),
        assembly_reviews=io.StringIO(old),
        four_source_reviews=io.StringIO(new),
    )
    with raw.open() as source:
        guard.preflight(source, source_sha, {})
    source_record = f"sha256:{source_sha}#record=1"
    for field, token, target in (("NCBI_Taxonomy_ID", "42", "NCBITaxon:42"), ("GOLD_Organism_ID", "Go77", "gold:Go77")):
        assert guard.match(f"sha256:{source_sha}#record=2", native, "lpsn:1", field, token, target) is None
        matched = guard.match(source_record, native, "lpsn:1", field, token, target)
        assert matched.object == target
        assert matched.witness_id == f"assembly-{group}-1-{field}"
    assert guard.match(source_record, native, "lpsn:1", "BacDive_ID", "14", "kgmicrobe.strain:bacdive_14") is None
    guard.require_complete()
    with pytest.raises(ValueError, match="complete record"):
        guard.match(source_record, dict(native, BacDive_ID="15"), "lpsn:1", "NCBI_Taxonomy_ID", "42", "NCBITaxon:42")
    with pytest.raises(ValueError, match="effective LPSN subject"):
        guard.match(source_record, native, "lpsn:2", "NCBI_Taxonomy_ID", "42", "NCBITaxon:42")


def test_alias_reader_consumes_the_exact_authenticated_bytes(tmp_path, monkeypatch):
    """Changing the public path during replay cannot redirect a retained versioned assembly."""
    from scripts.adhoc import replay_assembly_crosswalk_quarantine_2109 as replay

    nodes = tmp_path / "original.tsv"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    original = b"id\tsame_as\nncbi.assembly:GCA_000192295.2\t\n"
    swapped = original.replace(b"GCA_000192295.2", b"GCA_000262445.1")
    nodes.write_bytes(original)
    monkeypatch.setattr(replay, "GTDB_NODES", hashlib.sha256(original).hexdigest())
    reader = replay.load_assembly_aliases

    def change_original_then_read(verified):
        """Replace the source after authentication, then read the verified copy."""
        nodes.write_bytes(swapped)
        return reader(verified)

    monkeypatch.setattr(replay, "load_assembly_aliases", change_original_then_read)
    declared, _ = replay.checked_assembly_aliases(nodes, scratch)
    assert declared == {"ncbi.assembly:GCA_000192295.2"}
    with pytest.raises(ValueError, match="Changed native source"):
        replay.checked_assembly_aliases(nodes, tmp_path)


def test_four_source_replay_authenticates_the_named_checkout_and_both_live_inputs(tmp_path, monkeypatch):
    """Reject swapped arms and external file mutation, and bind the immutable bytes supplied to the guard."""
    from scripts.adhoc import replay_assembly_crosswalk_quarantine_2109 as replay

    for wrong in ("parent", "candidate", "default-master", "reviewed-2109"):
        with pytest.raises(ValueError, match="explicit arm"):
            replay.inputs_for_arm("four-source-canary", wrong)
    original = tmp_path / "four.json"
    original.write_bytes(FOUR_SOURCE_REVIEWS.read_bytes())
    monkeypatch.setattr(replay.quarantine, "FOUR_SOURCE_REVIEWS", original)
    inputs, identities = replay.inputs_for_arm("four-source-controls", "reviewed-four")
    original.write_bytes(b"{}")
    assert identities == {
        "assembly_reviews": ASSEMBLY_REVIEWS_SHA256,
        "four_source_reviews": FOUR_SOURCE_REVIEWS_SHA256,
    }
    for key, stream in inputs.items():
        assert hashlib.sha256(stream.read().encode()).hexdigest() == identities[key]
    with pytest.raises(ValueError, match="Changed native source"):
        replay.inputs_for_arm("four-source-canary", "reviewed-four")
