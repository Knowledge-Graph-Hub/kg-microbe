"""Exercise the native ingredient census for registered manifests and independent material cohorts."""

import io
import tarfile
from dataclasses import asdict, replace
from importlib.resources import files
from types import SimpleNamespace

import pytest

from kg_microbe import ingredient_release_acceptance as gate
from kg_microbe.transform_utils.mediadive import input_manifest as roster
from kg_microbe.transform_utils.mediadive import material_coordinates as material
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256


def second_material():
    """Provide a distinct synthetic compound, owner and external hold for routing tests."""
    return replace(
        material.MATERIAL,
        compound_id=17,
        native_owner="MIM:0007777",
        owner_sha="a" * 64,
        baseline_endpoint="TEST:17",
        held={**material.MATERIAL.held, "object": "TEST:17"},
    )


def manifest_case(tmp_path, monkeypatch, enrollments):
    """Write a small, separately enrolled physical archive and native coverage for every lane."""
    spec = roster.registered()
    release = spec["release"]
    artifacts = spec["artifacts"]
    bodies = {roster.SHARED_RELEASE: b"fixture current archive"}
    release["archive_sha256"] = content_sha256(bodies[roster.SHARED_RELEASE])
    for entry in artifacts.values():
        if entry.get("source_archive_sha256") == artifacts[roster.SHARED_RELEASE]["sha256"]:
            entry["source_archive_sha256"] = release["archive_sha256"]
    if len(enrollments) == 2:
        role = material.ROLE + "_second"
        archive = roster.MATERIAL_RELEASE + "second"
        spec["materials"].append({"role": role, "release_role": archive, **asdict(enrollments[1])})
        bodies[archive] = b"fixture independently selected archive"
        artifacts[archive] = {"filename": "second.tar.gz", "sha256": content_sha256(bodies[archive])}
        artifacts[role] = {
            **artifacts[material.ROLE],
            "filename": "second.json",
            "source_archive_sha256": artifacts[archive]["sha256"],
        }
    for role, entry in artifacts.items():
        if role not in bodies:
            expected = {**spec["provider_inputs"], "archive": entry["source_archive_sha256"]}
            expected.update(
                {key: release[key + "_sha256"] for key in ("registry", "lifecycle", "canonical", "mapping_review")}
            )
            bodies[role] = canonical_json(
                {
                    "source_inputs": {key: {"sha256": digest} for key, digest in expected.items()},
                    "final_mapping": {
                        "manifest_sha256": release["manifest_sha256"],
                        "archive_sha256": expected["archive"],
                    },
                }
            )
        entry["sha256"] = content_sha256(bodies[role])
    bodies[roster.ROLE] = canonical_json(spec)
    monkeypatch.setattr(roster, "SHA256", content_sha256(bodies[roster.ROLE]))
    snapshots = {"mediadive_" + k: {"sha256": v} for k, v in spec["provider_inputs"].items()}
    for role, body in bodies.items():
        name = roster.RESOURCE if role == roster.ROLE else artifacts[role]["filename"]
        path = tmp_path / name
        path.write_bytes(body)
        snapshots[role] = {"path": str(path), "sha256": content_sha256(body)}
    reviewed = SimpleNamespace(
        manifest_sha256=release["manifest_sha256"],
        source_sha256=release["canonical_sha256"],
        review_sha256=release["mapping_review_sha256"],
    )
    receipt = {
        "source_commit": release["mim_revision"],
        "archive_sha256": release["source_archive_sha256"],
        "release_sha256": release["manifest_sha256"],
        "native_authority": {gate.REGISTRY: release["registry_sha256"], gate.LIFECYCLE: release["lifecycle_sha256"]},
    }
    return spec, snapshots, reviewed, receipt


@pytest.mark.parametrize("n", [1, 2])
def test_census_reconciles_every_enrolled_native_input(tmp_path, monkeypatch, n):
    """Both numbered rosters retain native release and physical archive identities in the census."""
    enrolled = (material.MATERIAL, second_material())[:n]
    doc, snapshots, reviewed, receipt = manifest_case(tmp_path, monkeypatch, enrolled)
    assert gate.SOURCE_PROFILES[gate.INPUT_MANIFEST_PROFILE] == roster.PROFILE
    selected = material.MaterialCohort(material.Positions(member, {}) for member in enrolled)
    proof = gate.manifest_evidence(roster.PROFILE, snapshots, gate.SourceAdmission(), reviewed, receipt, selected)
    check = proof["ingredient_input_manifest"]
    assert check["sha256"] == snapshots[roster.ROLE]["sha256"]
    assert check["materials"] == doc["materials"]
    assert check["artifacts"] == doc["artifacts"]
    assert check["release"] == doc["release"]
    if n == 2:
        assert doc["artifacts"][roster.MATERIAL_RELEASE + "second"]["sha256"] != doc["release"]["archive_sha256"]


@pytest.mark.parametrize("fault", ["owner", "missing_lane", "registry", "canonical", "provider", "changed_member"])
def test_census_rejects_mismatched_evidence_across_independent_lanes(tmp_path, monkeypatch, fault):
    """A valid first material cannot conceal a damaged registry, physical input or second material."""
    enrolled = (material.MATERIAL, second_material())
    _, snapshots, reviewed, receipt = manifest_case(tmp_path, monkeypatch, enrolled)
    if fault == "owner":
        enrolled = (enrolled[0], replace(enrolled[1], owner_sha="b" * 64))
    elif fault == "missing_lane":
        enrolled = enrolled[:1]
    elif fault == "registry":
        receipt["native_authority"][gate.REGISTRY] = "c" * 64
    elif fault == "canonical":
        reviewed.source_sha256 = "d" * 64
    elif fault == "provider":
        snapshots["mediadive_compounds"]["sha256"] = "e" * 64
    else:
        (tmp_path / "second.json").write_bytes(b"changed")
    with pytest.raises((ValueError, roster.SourceFinalizationRequired), match="disagree|different"):
        gate.manifest_evidence(
            roster.PROFILE,
            snapshots,
            gate.SourceAdmission(),
            reviewed,
            receipt,
            SimpleNamespace(enrollments=lambda: enrolled),
        )


def test_material_census_routes_only_its_own_original_source():
    """Credit one position per source and retain an independently open sibling and unrelated source."""
    a, b = material.MATERIAL, second_material()
    original = {k: {"compound_id": c} for k, c in (("a", 16), ("b", 17), ("c", 17), ("d", 99))}
    actual = {"a": a.graph_owner, "b": b.graph_owner, "c": b.baseline_endpoint, "d": b.graph_owner}
    first = material.Positions(a, {"a": (content_sha256(canonical_json(original["a"])), True)})
    second = material.Positions(b, {k: (content_sha256(canonical_json(original[k])), k == "b") for k in ("b", "c")})
    lanes = material.MaterialCohort([first, second])
    summary, _ = gate.summarize(original, actual, {}, set(), material_positions=lanes)
    assert summary["occurrences_by_identity_evidence"] == {
        "reviewed_permanent_mim": 2,
        "reviewed_exact_same_material": 0,
        "missing_current_source_identity_review": 2,
    }


def test_prior_profile_has_no_manifest_census():
    """Retain the previous material selector without admitting a manifest through that selector."""
    assert gate.manifest_evidence(material.PROFILE, {}, None, None, None, None) == {}
    with pytest.raises(roster.SourceFinalizationRequired, match="disagree"):
        gate.manifest_evidence(material.PROFILE, {roster.ROLE: {}}, None, None, None, None)


@pytest.mark.parametrize("fault", ["substituted_version", "wrong_physical_body", "qualification_from_dependency"])
def test_archive_census_refuses_a_different_manifest_in_the_same_profile(tmp_path, fault):
    """The selected source receipt, direct graph qualification and physical archived roster must agree."""
    enrolled = files("kg_microbe").joinpath("profiles", roster.RESOURCE).read_bytes()
    expected = content_sha256(enrolled)
    observed = b"other registered version" if fault == "wrong_physical_body" else enrolled
    member = "kg_mim_material_input_manifest.json"
    descriptor = {"file": member, "sha256": expected}
    qualification = {
        "source": "mediadive",
        "participation": "dependency" if fault == "qualification_from_dependency" else "graph_input",
        "reviewed_ingredient": {"profile": roster.PROFILE, "ingredient_input_manifest": descriptor},
    }
    manifest = {
        "members": {member: {}, "kg_edges.tsv": {}},
        "provenance": {
            "source_qualifications": [qualification],
            "source_finalization": {"required": True, "diagnostic_opt_out": False},
        },
    }
    archive = tmp_path / "selection.tar.gz"
    with tarfile.open(archive, "w:gz") as out:
        for name, body in (("manifest.json", canonical_json(manifest)), (member, observed), ("kg_edges.tsv", b"")):
            entry = tarfile.TarInfo(name)
            entry.size = len(body)
            out.addfile(entry, io.BytesIO(body))
    caller_selected = "b" * 64 if fault == "substituted_version" else expected
    with pytest.raises(ValueError, match="Expected one archived|selection differs|physical ingredient input manifest"):
        gate.archive_result(archive, {}, {}, roster.PROFILE, caller_selected)
