"""Exercise the native permanent-material enrollment, its held row and original graph coordinates."""

import csv
import io
import tarfile
from dataclasses import replace

import pytest

from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive import material_coordinates as material
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from tests.test_iron_coordinates import iron_fixture


def material_fixture(monkeypatch, iron_coverage_bytes, iron_release_bytes):
    """Compose a genuine synthetic source archive with one supported iron and one withheld material assertion."""
    with tarfile.open(fileobj=io.BytesIO(iron_release_bytes), mode="r:gz") as archive:
        files = {member.name: archive.extractfile(member).read() for member in archive}
    enrollment = material.MATERIAL
    held = enrollment.held
    row = {
        "subject_id": enrollment.native_owner,
        "predicate_id": held["predicate"],
        "object_id": held["object"],
        "comment": "synthetic held full-row evidence",
    }
    row_sha = content_sha256(canonical_json(row))
    held = {**held, "sha256": row_sha}
    monkeypatch.setattr(material, "MATERIAL", replace(enrollment, held=held))
    verdict = {
        **row,
        "source_position": str(held["position"]),
        "row_sha256": row_sha,
        "owner_record_sha256": enrollment.owner_sha,
        "disposition": "WITHHOLD",
    }
    for key, extra in (("withheld_mappings.sssom.tsv", row), ("mapping-dispositions.tsv", verdict)):
        fields = next(csv.reader(io.StringIO(files[key].decode()), delimiter="\t"))
        line = io.StringIO(newline="")
        csv.DictWriter(line, fieldnames=fields, extrasaction="ignore", delimiter="\t", lineterminator="\n").writerow(
            extra
        )
        files[key] += line.getvalue().encode()
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for name, data in files.items():
            spec = tarfile.TarInfo(name)
            spec.size = len(data)
            archive.addfile(spec, io.BytesIO(data))
    release = stream.getvalue()
    release_sha = content_sha256(release)
    monkeypatch.setattr(iron, "RELEASE_SHA", release_sha)
    iron_doc = read_json(iron_coverage_bytes)
    iron_doc["source_inputs"]["archive"] = {"sha256": release_sha}
    for role in ("canonical", "mapping_review", "lifecycle", "registry"):
        iron_doc["source_inputs"].setdefault(role, {"sha256": content_sha256(role.encode())})
    iron_doc["final_mapping"]["archive_sha256"] = release_sha
    updated_iron = canonical_json(iron_doc)
    monkeypatch.setattr(iron, "COVERAGE_SHA", content_sha256(updated_iron))
    records, coverage, claims = {}, [], []
    for i in range(enrollment.total):
        key = f"mediadive.solution:{110001 + i}#recipe/1"
        original = {"compound_id": enrollment.compound_id, "compound": enrollment.name}
        records[key] = original
        approved = i < enrollment.selected
        row = {
            "coordinate": key,
            "source_row_sha256": content_sha256(canonical_json(original)),
            "source_context_sha256": f"{i:064x}",
            "medium_detail_copies": 1,
            "scope": "SELECTED" if approved else "OPEN",
            "disposition": "SUPPORTED" if approved else "OPEN",
            "owner_id": enrollment.native_owner if approved else None,
        }
        coverage.append(row)
        if approved:
            claims.append(
                {
                    **row,
                    "source_id": enrollment.source_id,
                    "graph_id": enrollment.graph_owner,
                    "scope": "listed_source_coordinate",
                }
            )
    doc = {
        "source_id": enrollment.source_id,
        "target": {"semantic_digest": {"sha256": enrollment.target_sha}},
        "source_inputs": {**iron_doc["source_inputs"], "owner": {"sha256": enrollment.owner_sha}},
        "native_reviews": {
            k: {"path": f"{k}/review.yaml", "sha256": content_sha256(k.encode())} for k in ("primary", "skeptic")
        },
        "final_mapping": {**iron_doc["final_mapping"], "owner_assertions": [held]},
        "coverage": coverage,
    }
    native = canonical_json(doc)
    monkeypatch.setattr(material, "COVERAGE_SHA", content_sha256(native))
    monkeypatch.setattr(material, "CLAIMS_SHA", content_sha256(canonical_json(claims)))
    return updated_iron, release, native, records


@pytest.fixture
def inputs(monkeypatch):
    """Build one end-to-end enrollment over the archive used by the preceding source profile."""
    native, release, _ = iron_fixture(monkeypatch)
    return material_fixture(monkeypatch, native, release)


def test_canary_and_complete_original_material_inventory(inputs):
    """Read the first approved original end to end, then prove every graph endpoint and OPEN row."""
    _, release, native, originals = inputs
    positions = material.positions(native, release)
    first = next(iter(originals))
    assert positions.target(first, originals[first]) == material.MATERIAL.graph_owner
    accepted = 0
    seen = set()
    for key, original in originals.items():
        target = positions.target(key, original)
        owner = positions.owner_at(key, original, target)
        accepted += owner is not None
        positions.observe_edge(
            {
                "source_assertion_id": key,
                "subject": key.split("#")[0],
                "predicate": "biolink:has_part",
                "object": target,
                "source_record": canonical_json(original).decode(),
            },
            seen,
        )
    assert seen == positions.keys()
    assert (accepted, len(seen) - accepted) == (27, 1849)
    last = next(reversed(originals))
    with pytest.raises(SourceFinalizationRequired, match="different endpoint"):
        positions.owner_at(last, originals[last], material.MATERIAL.graph_owner)
    with pytest.raises(SourceFinalizationRequired, match="different original"):
        positions.target(first, {**originals[first], "qualifier": "different"})


@pytest.mark.parametrize(
    "fault", ["proposal", "single-review", "shared-review", "extra", "open-owner", "withheld-target", "wrong-owner"]
)
def test_native_product_refuses_substituted_scope(inputs, monkeypatch, fault):
    """An authenticated native coverage still needs two independent reviews, the full denominator and exact held row."""
    _, release, native, _ = inputs
    doc = read_json(native)
    if fault == "proposal":
        doc["native_reviews"] = {}
    elif fault == "single-review":
        del doc["native_reviews"]["skeptic"]
    elif fault == "shared-review":
        doc["native_reviews"]["skeptic"] = doc["native_reviews"]["primary"]
    elif fault == "extra":
        doc["coverage"].append(doc["coverage"][0])
    elif fault == "open-owner":
        doc["coverage"][-1]["owner_id"] = material.MATERIAL.native_owner
    elif fault == "withheld-target":
        doc["final_mapping"]["owner_assertions"][0]["disposition"] = "SUPPORTED"
    else:
        doc["source_inputs"]["owner"]["sha256"] = "f" * 64
    body = canonical_json(doc)
    monkeypatch.setattr(material, "COVERAGE_SHA", content_sha256(body))
    with pytest.raises(SourceFinalizationRequired):
        material.positions(body, release)


def test_material_profile_requires_its_own_coordinate_artifact_and_saved_role():
    """Do not silently run an older source selection or drop its recorded supplementary input."""
    from kg_microbe.transform import transform

    prior = dict(
        reviewed_mediadive_coordinate_coverage="water",
        reviewed_mediadive_additional_coordinate_coverage="additional water",
        reviewed_mediadive_iron_coverage="iron",
        reviewed_mediadive_iron_release="shared mapping release",
    )
    with pytest.raises(ValueError, match="material profile"):
        transform(None, None, ["mediadive"], reviewed_mediadive_ingredient=material.PROFILE, **prior)
    with pytest.raises(ValueError, match="material profile"):
        transform(
            None,
            None,
            ["mediadive"],
            reviewed_mediadive_ingredient=iron.PROFILE,
            reviewed_mediadive_material_coverage="material",
            **prior,
        )
    with pytest.raises(SourceFinalizationRequired):
        material.selected(iron.PROFILE, {material.ROLE: {}})
    with pytest.raises(SourceFinalizationRequired):
        material.selected(material.PROFILE, {})
