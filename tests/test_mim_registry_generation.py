"""Require exact reviewed registry enrollment independently of identical release tables (#2196)."""

import copy
import json
from pathlib import Path

import pytest

from kg_microbe.transform_utils.mim_registry import registry

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = ROOT / "docs/reviews/mim-registry-2196/mappings/mim_reviewed_successor.json"


def select_pin(tmp_path, pin):
    """Write a real selector and strict ordinary pin without mocking their validators."""
    mappings = tmp_path / "mappings"
    mappings.mkdir()
    selected = mappings / "mim_reviewed_successor.json"
    selected.write_text(json.dumps(pin))
    archive = tmp_path / "source.tar.gz"
    archive.touch()
    release = tmp_path / "release"
    release.mkdir()
    selector = tmp_path / "selection.json"
    selector.write_text(
        json.dumps(
            {
                "release_pin": str(selected),
                "release_pin_sha256": registry.sha(selected.read_bytes()),
                "archive": str(archive),
                "release": str(release),
            }
        )
    )
    return selector


@pytest.mark.parametrize(
    "pin_path,native_eligibility",
    [
        (ROOT / "mappings/mim_reviewed_successor.json", False),
        (CANDIDATE, True),
    ],
)
def test_registry_retains_historical_enrollments_and_explicit_successor(tmp_path, pin_path, native_eligibility):
    """An added registry edition cannot replace either historical release or alter its node rule."""
    original = json.loads(pin_path.read_text())
    pin, *_ = registry.selected_inputs(select_pin(tmp_path, original))
    assert pin == original
    assert registry.native_owner_generation(pin) is native_eligibility


def test_historical_stable_generation_remains_admitted(tmp_path):
    """Exercise the older manifest/archive selection independently of its later physical validation."""
    pin = json.loads(CANDIDATE.read_text())
    pin["export_recipe"]["id"] = registry.refresh_reviewed_mim.STABLE_RECIPE
    pin["manifest_sha256"] = registry.RELEASE_SHA256
    pin["source_archive"]["sha256"] = registry.ARCHIVE_SHA256
    admitted, *_ = registry.selected_inputs(select_pin(tmp_path, pin))
    assert admitted == pin
    assert not registry.native_owner_generation(admitted)


def test_original_production_pin_stays_outside_registry_scope(tmp_path):
    """Enrolling the new candidate must not grant registry authority to the original mapping-only pin."""
    pin = json.loads((ROOT / "mappings/mim_reviewed_release.json").read_text())
    with pytest.raises(ValueError, match="Stable withdrawal-aware immutable release required"):
        registry.selected_inputs(select_pin(tmp_path, pin))


@pytest.mark.parametrize("fault", ["source", "archive", "manifest", "recipe"])
def test_equal_sssom_tables_cannot_enroll_an_unreviewed_registry(tmp_path, fault):
    """Changing any registry generation component is refused despite unchanged released file hashes."""
    pin = json.loads(CANDIDATE.read_text())
    original_files = copy.deepcopy(pin["files"])
    if fault == "source":
        pin["source_commit"] = "a" * 40
        pin["source_archive"]["url"] = (
            "https://codeload.github.com/CultureBotAI/MediaIngredientMech/tar.gz/" + pin["source_commit"]
        )
    elif fault == "archive":
        pin["source_archive"]["sha256"] = "b" * 64
    elif fault == "manifest":
        pin["manifest_sha256"] = "c" * 64
    else:
        pin["export_recipe"]["id"] = registry.refresh_reviewed_mim.STABLE_RECIPE
    assert pin["files"] == original_files
    with pytest.raises(ValueError, match="independently reviewed release generation"):
        registry.selected_inputs(select_pin(tmp_path, pin))


@pytest.mark.parametrize("fault", ["changed_pin", "aliased_archive", "aliased_release", "old_pair"])
def test_new_registry_enrollment_preserves_input_and_companion_boundaries(tmp_path, fault):
    """New generation admission neither relaxes path integrity nor authenticates an older companion."""
    pin = json.loads(CANDIDATE.read_text())
    selector = select_pin(tmp_path, pin)
    spec = json.loads(selector.read_text())
    if fault == "changed_pin":
        Path(spec["release_pin"]).write_text(json.dumps(pin) + "\n")
        expected = "release pin changed"
    elif fault.startswith("aliased"):
        name = "archive" if fault == "aliased_archive" else "release"
        link = tmp_path / (name + "-link")
        link.symlink_to(spec[name])
        spec[name] = str(link)
        expected = "Unaliased absolute inputs"
    else:
        from kg_microbe.transform_utils.mim_registry.download_pair import verify_pair

        with pytest.raises(ValueError, match="Different original MIM source edition"):
            verify_pair(None, None, None, None, None, None, pin, native_ledgers={})
        return
    selector.write_text(json.dumps(spec))
    with pytest.raises(ValueError, match=expected):
        registry.selected_inputs(selector)
