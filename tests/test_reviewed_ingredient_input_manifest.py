"""Check that the ordinary manifest profile retains its version, complete roster and original release provenance."""

import json
from importlib.resources import files

import pytest

from kg_microbe.transform import transform
from kg_microbe.transform_utils.mediadive import input_manifest as roster
from kg_microbe.transform_utils.mediadive import material_coordinates as material
from kg_microbe.transform_utils.mediadive import reviewed_ingredient
from kg_microbe.utils.ingredient_bundle_contract import content_sha256
from kg_microbe.utils.source_finalization import SourceFinalizationRequired


def native_bytes():
    """Read the actual release roster included in the Python distribution."""
    return files("kg_microbe").joinpath("profiles", roster.RESOURCE).read_bytes()


def test_registered_native_coordinate_archive_receipts():
    """Verify native and packaged evidence declare the same five physical member digests."""
    spec = roster.document(native_bytes())
    archived = reviewed_ingredient.ingredient_artifacts(roster.PROFILE, "kg")
    assert set(archived) == {*spec["artifacts"], roster.ROLE}
    for role, artifact in spec["artifacts"].items():
        assert archived[role][2]["sha256"] == artifact["sha256"]
        if "claims_sha256" in artifact:
            assert archived[role][2]["consumer_claims_sha256"] == artifact["claims_sha256"]
    assert spec["materials"][0]["held"] == material.MATERIAL.held
    assert len({v["source_archive_sha256"] for v in spec["artifacts"].values() if "claims_sha256" in v}) == 2


def test_reject_changed_manifest_and_missing_member(tmp_path):
    """Reject a replacement roster and a missing member before source initialization."""
    path = tmp_path / roster.RESOURCE
    path.write_bytes(native_bytes())
    with pytest.raises(SourceFinalizationRequired, match="missing member"):
        roster.artifact_paths(path)
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(SourceFinalizationRequired, match="digest"):
        roster.artifact_paths(path)


@pytest.mark.parametrize("profile,snapshots", [(roster.PROFILE, {}), (material.PROFILE, {roster.ROLE: {}})])
def test_manifest_cannot_be_dropped_or_added_to_another_profile(profile, snapshots):
    """Reject either form of profile substitution in a retained source checkpoint."""
    with pytest.raises(SourceFinalizationRequired, match="disagree"):
        roster.selected(profile, snapshots)


def test_no_legacy_or_mixed_selection():
    """Keep the ordinary manifest CLI selection separate from individually supplied inputs."""
    with pytest.raises(ValueError, match="requires its registered input"):
        transform(None, None, ["mediadive"], reviewed_mediadive_ingredient=roster.PROFILE)
    with pytest.raises(ValueError, match="selects its own profile"):
        transform(
            None,
            None,
            ["mediadive"],
            reviewed_ingredient_manifest="manifest",
            reviewed_mediadive_iron_release="release",
        )


def test_roster_detects_member_location_substitution(tmp_path):
    """Require physical file locations to participate in the same source selection."""
    spec = roster.registered()
    snapshots = {roster.ROLE: {"path": str(tmp_path / roster.RESOURCE), "sha256": roster.SHA256}}
    for role, member in spec["artifacts"].items():
        snapshots[role] = {"path": str(tmp_path / member["filename"]), "sha256": member["sha256"]}
    for role, digest in spec["provider_inputs"].items():
        snapshots["mediadive_" + role] = {"sha256": digest}
    roster.validate_snapshots(spec, snapshots)
    snapshots[material.ROLE]["path"] = str(tmp_path / "other")
    with pytest.raises(SourceFinalizationRequired, match="different physical member"):
        roster.validate_snapshots(spec, snapshots)


def test_historical_archive_with_same_mapping_manifest_is_still_distinct(monkeypatch):
    """Preserve each review's original archive even when canonical mapping bytes agree."""
    # Temporary enrolled fixture isolates the semantic check from the outer digest.
    spec = roster.registered()
    release = spec["release"]
    bodies = {}
    shared = release["archive_sha256"]
    replacement = content_sha256(b"registered release")
    for artifact in spec["artifacts"].values():
        if artifact.get("source_archive_sha256") == shared:
            artifact["source_archive_sha256"] = replacement
    for role, artifact in spec["artifacts"].items():
        if "claims_sha256" not in artifact:
            body = b"registered release"
            release["archive_sha256"] = content_sha256(body)
        else:
            expected = {**spec["provider_inputs"], "archive": artifact["source_archive_sha256"]}
            expected.update(
                {k: release[k + "_sha256"] for k in ("registry", "lifecycle", "canonical", "mapping_review")}
            )
            coverage = {
                "source_inputs": {key: {"sha256": value} for key, value in expected.items()},
                "final_mapping": {"manifest_sha256": release["manifest_sha256"], "archive_sha256": expected["archive"]},
            }
            body = json.dumps(coverage).encode()
        bodies[role] = body
        artifact["sha256"] = content_sha256(body)
    bodies[roster.ROLE] = json.dumps(spec).encode()
    monkeypatch.setattr(roster, "SHA256", content_sha256(bodies[roster.ROLE]))
    roster.verify_bodies(bodies)
    first = next(iter(spec["artifacts"]))
    spec["artifacts"][first]["source_archive_sha256"] = release["archive_sha256"]
    bodies[roster.ROLE] = json.dumps(spec).encode()
    monkeypatch.setattr(roster, "SHA256", content_sha256(bodies[roster.ROLE]))
    with pytest.raises(SourceFinalizationRequired, match="different native"):
        roster.verify_bodies(bodies)
