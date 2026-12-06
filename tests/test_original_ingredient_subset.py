"""Check selected original-position KGM identity review policy independently of the scientific producer."""

from copy import deepcopy

import pytest

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.original_ingredient_subset import (
    CAPABILITIES,
    FIELDS,
    INVENTORY,
    _coverage,
    _enrolled_producer,
    parse_position_policy,
    reviewed_positions,
)
from kg_microbe.original_ingredient_subset import (
    _selected as provider_scope,
)


def _selected(science, manifest, decisions):
    """Exercise both the mandatory shared coverage and the versioned provider policy."""
    _coverage(science, manifest, decisions)
    provider_scope(manifest, decisions, reviewed_positions(SourceAdmission()))


def example(position=5368):
    """Prepare signed metadata and a selected original coordinate without any provider content."""
    source, target, primary, skeptic, disposition, count = reviewed_positions(SourceAdmission())[position]
    science = {
        "capability": "reviewed-original-source-subset-v1",
        "source": {"nodes_sha256": INVENTORY[0], "occurrences_sha256": INVENTORY[1]},
    }
    manifest = {
        "semantic_status": "REVIEWED_SUBSET_CANDIDATE_ONLY",
        "production_authorized": False,
        "required_capabilities": sorted(CAPABILITIES),
        "coverage": {
            "source_entities": 5514,
            "source_occurrences": 215825,
            "reviewed_positions": [position],
            "reviewed_entities": 1,
            "reviewed_occurrences": count,
        },
        "inputs": {"p": primary, "s": skeptic},
    }
    occurrence = {"row": {"assembly_original_table": "kg", "provider": "mediadive", "kind": "raw_solution_recipe"}}
    case = {
        "payload": {"source_position": position, "source_id": source, "occurrences": [occurrence] * count},
        "disposition": disposition,
        "payload_sha256": target,
        "primary": {"reference": {"path": "p"}},
        "skeptic": {"reference": {"path": "s"}},
    }
    return science, manifest, [case]


def test_withheld_position_preserves_all_35_observations_without_an_identity():
    """A signed withholding remains required even if someone proposes its reviewed candidate as an owner."""
    science, manifest, cases = example(5512)
    _selected(science, manifest, cases)
    cases[0]["disposition"] = "SUPPORTED"
    with pytest.raises(ValueError):
        _selected(science, manifest, cases)


def test_explicit_signed_scope():
    """Require the exact original source, native target, individually reviewed report pair and conservation."""
    science, manifest, decisions = example()
    _selected(science, manifest, decisions)
    for key, value in (
        ("production_authorized", True),
        ("semantic_status", "REVIEWED_CANDIDATE_ONLY"),
        ("required_capabilities", sorted(CAPABILITIES)[:-1]),
    ):
        with pytest.raises(ValueError):
            _selected(science, {**manifest, key: value}, decisions)
    for key, value in (("source_entities", 1), ("reviewed_occurrences", 2), ("reviewed_positions", [1])):
        with pytest.raises(ValueError):
            _selected(science, {**manifest, "coverage": {**manifest["coverage"], key: value}}, decisions)
    altered = deepcopy(decisions)
    altered[0]["payload"]["source_id"] = "culturemech.medium:1"
    with pytest.raises(ValueError):
        _selected(science, manifest, altered)
    altered = deepcopy(decisions)
    altered[0]["payload"]["occurrences"][0]["row"]["provider"] = "culturemech"
    with pytest.raises(ValueError):
        _selected(science, manifest, altered)
    for key in ("p", "s"):
        with pytest.raises(ValueError):
            _selected(science, {**manifest, "inputs": {**manifest["inputs"], key: "0" * 64}}, decisions)


def test_same_executable_different_venv_is_refused(tmp_path, monkeypatch):
    """Bind the environment's original path even when another venv uses the exact same interpreter."""
    import os

    from kg_microbe import original_ingredient_subset as subset

    executable = tmp_path / "binary"
    executable.write_bytes(b"same Python binary")
    primary = tmp_path / "original_python"
    other = tmp_path / "other_python"
    primary.symlink_to(executable)
    other.symlink_to(executable)
    monkeypatch.setattr(subset, "REVIEWED_RUNTIME_LOCATOR", subset.digest(os.fsencode(primary)))
    monkeypatch.setattr(subset, "PYTHON", subset.digest(executable.read_bytes()))
    assert subset.reviewed_interpreter(str(primary), SourceAdmission()) == primary
    with pytest.raises(ValueError, match="deployment"):
        subset.reviewed_interpreter(str(other), SourceAdmission())


def test_native_imports_bind_only_the_original_verified_package(tmp_path, monkeypatch):
    """An inert package retains its original path without exposing its parent as an import root."""
    import sys

    from kg_microbe.original_ingredient_subset import _native_import_inventory
    from kg_microbe.reviewed_subset_native import bind_native_package

    source = tmp_path / "src"
    package = source / "mediaingredientmech"
    (package / "export").mkdir(parents=True)
    initializer = package / "__init__.py"
    initializer.touch()
    (package / "export/source_producer.py").touch()
    audit = SourceAdmission()
    assert "src/mediaingredientmech/__init__.py" in audit.capture_resolution(_native_import_inventory, tmp_path)
    monkeypatch.setattr(sys, "path", [str(source), *sys.path])
    monkeypatch.setitem(sys.modules, "mediaingredientmech", None)
    bind_native_package(tmp_path)
    assert sys.modules["mediaingredientmech"].__file__ == str(initializer)
    assert sys.modules["mediaingredientmech"].__path__ == [str(package)]
    assert str(source) not in sys.path
    audit.verify()
    (source / "unused_sibling.py").touch()
    with pytest.raises(ValueError, match="Unexpected native import root"):
        audit.verify()


def test_native_source_rejects_importable_artifacts_outside_the_verified_members(tmp_path):
    """Reject inert standalone bytecode and unexpected content in otherwise redirectable caches."""
    from kg_microbe.original_ingredient_subset import _native_import_inventory

    package = tmp_path / "src/mediaingredientmech"
    (package / "export").mkdir(parents=True)
    (package / "export/source_producer.py").touch()
    (package / "__pycache__").mkdir()
    (package / "__pycache__/unused.cpython-313.pyc").touch()
    _native_import_inventory(tmp_path)
    standalone = package / "unused.pyc"
    standalone.touch()
    with pytest.raises(ValueError, match="Unexpected standalone native bytecode"):
        _native_import_inventory(tmp_path)
    standalone.unlink()
    (package / "__pycache__/unused.py").touch()
    with pytest.raises(ValueError, match="Unexpected native cache member"):
        _native_import_inventory(tmp_path)


def test_position_policy_is_versioned_and_rejects_invalid_scopes():
    """Unrelated namespaces, duplicate positions, malformed evidence and free text cannot become review entries."""
    header = "\t".join(FIELDS)
    values = ["5368", "mediadive.ingredient:2439", "1" * 64, "2" * 64, "3" * 64, "SUPPORTED", "1"]
    row = "\t".join(values)
    assert 5368 in parse_position_policy((header + "\n" + row + "\n").encode())
    for extra in (row, row.replace("5368", "5369"), row.replace("2439", "free text"), row.replace("3" * 64, "2" * 64)):
        with pytest.raises(ValueError):
            parse_position_policy((header + "\n" + row + "\n" + extra + "\n").encode())
    with pytest.raises(ValueError):
        parse_position_policy((header + "\tprivate\n" + row + "\n").encode())


def test_original_and_successor_products_check_their_own_producer():
    """Two enrolled revisions cannot exchange an entry-point hash, origin or selected checkout."""
    keys = [
        "source_bindings_sha256",
        "qualification_native_manifest_sha256",
        "qualification_receipt_sha256",
    ]
    old, new = "1" * 40, "2" * 40
    catalog = {
        "profile": "kg-microbe-native-source-subset-producers/v1",
        "producers": {rev: dict.fromkeys(keys, pin * 64) for rev, pin in ((old, "a"), (new, "b"))},
    }
    for revision in (old, new):
        generation = {
            "selected_context": {"git_revision": revision},
            "generation_origin": {"git_context": {"git_revision": revision}},
            "source_sha256": catalog["producers"][revision]["source_bindings_sha256"],
        }
        assert _enrolled_producer(catalog, revision, generation) == revision
        for modified in (
            {"selected_context": {"git_revision": "0" * 40}},
            {"generation_origin": {"git_context": {"git_revision": "0" * 40}}},
            {"source_sha256": "0" * 64},
        ):
            with pytest.raises(ValueError, match="originally qualified"):
                _enrolled_producer(catalog, revision, {**generation, **modified})
        with pytest.raises(ValueError, match="Different native producer revision"):
            _enrolled_producer(catalog, "3" * 40, generation)
    catalog["producers"][old]["qualification_receipt_sha256"] = ""
    with pytest.raises(ValueError, match="Invalid native producer qualification"):
        _enrolled_producer(catalog, new, generation)
