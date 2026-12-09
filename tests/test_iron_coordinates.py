"""Check native material, reviewed external-row and original-coordinate evidence for the iron trial."""

import builtins
import importlib.util
import io
import tarfile

import pytest

from kg_microbe import ingredient_release_acceptance as gate
from kg_microbe.transform import transform
from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired


def test_ordinary_mediadive_iron_import_does_not_require_checkout_scripts(monkeypatch):
    """The wheel installs kg_microbe while the repository scripts directory stays outside the distribution."""
    importing = builtins.__import__

    def installed_only(name, *args, **kwargs):
        """Simulate a distribution with no repository-only scripts namespace."""
        if name.partition(".")[0] == "scripts":
            raise ModuleNotFoundError(name)
        return importing(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", installed_only)
    spec = importlib.util.spec_from_file_location("installed_iron_coordinates", iron.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.EXTERNAL == iron.EXTERNAL


def iron_fixture(monkeypatch):
    """Make a complete position set and an actual supported-row/withheld-row release archive."""
    row = {
        "subject_id": iron.NATIVE_OWNER,
        "predicate_id": "skos:exactMatch",
        "object_id": iron.EXTERNAL,
        "comment": "Species and hydrate retained",
    }
    row_sha = content_sha256(canonical_json(row))
    monkeypatch.setattr(iron, "ROW_SHA", row_sha)
    assertion = {**iron.ASSERTION, "sha256": row_sha}
    monkeypatch.setattr(iron, "ASSERTION", assertion)
    verdict = {
        **{field: row[field] for field in ("subject_id", "predicate_id", "object_id")},
        "source_position": "1213",
        "row_sha256": row_sha,
        "owner_record_sha256": iron.OWNER_SHA,
        "disposition": "SUPPORTED",
    }

    def table(value, *, empty=False):
        """Encode a TSV header and its optional single physical row."""
        header = "\t".join(value) + "\n"
        return (header if empty else header + "\t".join(value.values()) + "\n").encode()

    manifest = canonical_json({"test_release": "iron"})
    monkeypatch.setattr(iron, "MANIFEST_SHA", content_sha256(manifest))
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for name, body in (
            ("manifest.json", manifest),
            ("ingredient_mappings.sssom.tsv", table(row)),
            ("withheld_mappings.sssom.tsv", table(row, empty=True)),
            ("mapping-dispositions.tsv", table(verdict)),
        ):
            entry = tarfile.TarInfo(name)
            entry.size = len(body)
            archive.addfile(entry, io.BytesIO(body))
    release = output.getvalue()
    monkeypatch.setattr(iron, "RELEASE_SHA", content_sha256(release))
    records, coverage, claims = {}, [], []
    for i in range(409):
        key = f"mediadive.solution:{90001 + i}#recipe/1"
        records[key] = {"compound_id": 12, "compound": "FeSO4 heptahydrate"}
        selected = i < 4
        item = {
            "coordinate": key,
            "source_row_sha256": content_sha256(canonical_json(records[key])),
            "source_context_sha256": f"{i:064x}",
            "medium_detail_copies": 1,
            "scope": "SELECTED" if selected else "OPEN",
            "disposition": "SUPPORTED" if selected else "OPEN",
            "owner_id": iron.NATIVE_OWNER if selected else None,
        }
        coverage.append(item)
        if selected:
            claims.append(
                {**item, "source_id": iron.SOURCE, "graph_id": iron.OWNER, "scope": "listed_source_coordinate"}
            )
    source_inputs = {key: {"sha256": f"{i + 500:064x}"} for i, key in enumerate(iron.ORIGINAL_ROLES)}
    source_inputs.update(owner={"sha256": iron.OWNER_SHA}, archive={"sha256": iron.RELEASE_SHA})
    native = canonical_json(
        {
            "source_id": iron.SOURCE,
            "target": {"semantic_digest": {"sha256": iron.TARGET_SHA}},
            "source_inputs": source_inputs,
            "final_mapping": {
                "archive_sha256": iron.RELEASE_SHA,
                "manifest_sha256": iron.MANIFEST_SHA,
                "owner_assertions": [assertion],
            },
            "coverage": coverage,
        }
    )
    monkeypatch.setattr(iron, "COVERAGE_SHA", content_sha256(native))
    monkeypatch.setattr(iron, "CLAIMS_SHA", content_sha256(canonical_json(claims)))
    return native, release, records


def test_only_four_occurrences_gain_identity_despite_409_identical_emitted_ids(monkeypatch):
    """The complete original population can use an external ID while only reviewed positions earn credit."""
    coverage, release, records = iron_fixture(monkeypatch)
    positions = iron.positions(coverage, release)
    actual = dict.fromkeys(records, iron.EXTERNAL)
    exact = {(iron.OWNER, iron.EXTERNAL)}
    before, _ = gate.summarize(records, actual, {}, exact)
    after, _ = gate.summarize(records, actual, {}, exact, iron_positions=positions)
    assert before["occurrences_by_identity_evidence"]["reviewed_exact_same_material"] == 0
    assert after["occurrences_by_identity_evidence"] == {
        "reviewed_permanent_mim": 0,
        "reviewed_exact_same_material": 4,
        "missing_current_source_identity_review": 405,
    }
    assert after["source_ids_fully_accepted"] == 0
    assert before["occurrences_by_emitted_kind"] == after["occurrences_by_emitted_kind"] == {"external": 409}


@pytest.mark.parametrize("substitution", [iron.OWNER, "CHEBI:29034"])
def test_open_iron_positions_retain_the_actual_prior_endpoint_without_new_identity(monkeypatch, substitution):
    """Preserve the authenticated control endpoint even when no occurrence identity has been reviewed."""
    coverage, release, originals = iron_fixture(monkeypatch)
    positions = iron.positions(coverage, release)
    key = next(key for key, (_, reviewed) in positions.items() if not reviewed)
    assert iron.owner_at(positions, key, originals[key], iron.EXTERNAL) is None
    with pytest.raises(SourceFinalizationRequired, match="enrolled ordinary source"):
        iron.owner_at(positions, key, originals[key], substitution)


@pytest.mark.parametrize("mutation", ["wrong_source", "context", "open_owner", "missing", "duplicate", "wrong_claim"])
def test_changed_native_population_is_denied(monkeypatch, mutation):
    """Reject incomplete or modified native coverage even if its top-level digest is supplied anew."""
    coverage, release, _ = iron_fixture(monkeypatch)
    doc = read_json(coverage)
    rows = doc["coverage"]
    if mutation == "wrong_source":
        doc["source_id"] = "mediadive.ingredient:13"
    elif mutation == "context":
        rows[0]["source_context_sha256"] = "0" * 63 + "1"
    elif mutation == "open_owner":
        rows[-1]["owner_id"] = iron.NATIVE_OWNER
    elif mutation == "missing":
        rows.pop()
    elif mutation == "duplicate":
        rows[-1] = rows[-2]
    elif mutation == "wrong_claim":
        rows[0]["owner_id"] = "MIM:0000963"
    tampered = canonical_json(doc)
    monkeypatch.setattr(iron, "COVERAGE_SHA", content_sha256(tampered))
    with pytest.raises(SourceFinalizationRequired):
        iron.positions(tampered, release)


@pytest.mark.parametrize("changed", ["wrong_hash", "held", "other_relation", "duplicate", "owner", "position"])
def test_full_external_pair_required(monkeypatch, changed):
    """Mutating an otherwise identical triple, its review, or any competing assertion loses authority."""
    row = {
        "subject_id": iron.NATIVE_OWNER,
        "object_id": iron.EXTERNAL,
        "predicate_id": "skos:exactMatch",
        "comment": "Full original evidence",
    }
    monkeypatch.setattr(iron, "ROW_SHA", content_sha256(canonical_json(row)))
    decision = {
        **row,
        "disposition": "SUPPORTED",
        "source_position": "1213",
        "row_sha256": iron.ROW_SHA,
        "owner_record_sha256": iron.OWNER_SHA,
    }
    supported, withheld = [row], []
    if changed == "wrong_hash":
        row["comment"] += "!"
    elif changed == "held":
        withheld.append(row.copy())
    elif changed == "other_relation":
        supported.append({**row, "predicate_id": "skos:broadMatch"})
    elif changed == "duplicate":
        supported.append(row.copy())
    elif changed == "owner":
        decision["owner_record_sha256"] = "0" * 64
    elif changed == "position":
        decision["source_position"] = "99"
    with pytest.raises(SourceFinalizationRequired):
        iron.verify_exact(supported, withheld, [decision])


@pytest.mark.parametrize(
    ("profile", "coverage", "release"),
    [
        (iron.PROFILE, None, "archive"),
        (iron.PROFILE, "coverage", None),
        (water.COMBINED_PROFILE, "coverage", "archive"),
        (None, "coverage", None),
    ],
)
def test_new_profile_requires_both_inputs_and_prior_water(profile, coverage, release):
    """The transform operator rejects a missing or stray iron document before opening any source."""
    with pytest.raises(ValueError):
        transform(
            None,
            None,
            ["mediadive"],
            reviewed_mediadive_ingredient=profile,
            reviewed_mediadive_coordinate_coverage="first",
            reviewed_mediadive_additional_coordinate_coverage="second",
            reviewed_mediadive_iron_coverage=coverage,
            reviewed_mediadive_iron_release=release,
        )


def test_checkpoints_and_native_sources_require_both_original_selected_iron_inputs(monkeypatch):
    """Reconstruction fails with a substituted provider source, omitted release, or downgraded profile."""
    native, release, originals = iron_fixture(monkeypatch)
    refs = read_json(native)["source_inputs"]
    snapshots = {role: refs[key] for key, role in iron.ORIGINAL_ROLES.items()}
    snapshots.update({iron.ROLE: {"sha256": iron.COVERAGE_SHA}, iron.RELEASE_ROLE: {"sha256": iron.RELEASE_SHA}})
    assert iron.positions(native, release, snapshots).keys() == originals.keys()
    with pytest.raises(SourceFinalizationRequired):
        iron.selected_roles(water.COMBINED_PROFILE, snapshots)
    without_release = {role: value for role, value in snapshots.items() if role != iron.RELEASE_ROLE}
    with pytest.raises(SourceFinalizationRequired):
        iron.selected_roles(iron.PROFILE, without_release)
    with pytest.raises(SourceFinalizationRequired):
        iron.positions(native, release, without_release)
    with pytest.raises(SourceFinalizationRequired):
        iron.positions(native, release, {**snapshots, "mediadive_solutions": {"sha256": "f" * 64}})
    with pytest.raises(SourceFinalizationRequired):
        iron.positions(native, release + b"changed", snapshots)
