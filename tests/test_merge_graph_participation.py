"""Compare true KGX participation in strict full and restricted fixture merges, issue #2024."""

import copy
import io
import json
import shutil
import tarfile
from pathlib import Path

import pytest
import yaml

from kg_microbe.ingredient_release_acceptance import final_archive_blockers
from kg_microbe.merge_utils import merge_kg
from kg_microbe.merge_utils import source_participation as participation
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from tests.test_merge_canonical_serialization import offline_kgx  # noqa: F401
from tests.test_merge_upstream_review import _chain, _config


@pytest.mark.usefixtures("local_source_schema")
def test_ordinary_registered_merge_emits_its_own_physical_input_manifest(tmp_path):
    """Run one source then both against the identical physical configuration and completion records."""
    sources = _chain(tmp_path)
    config_file = Path(_config(tmp_path, {key: sources[key] for key in ("bacdive", "mediadive")}))
    config = yaml.safe_load(config_file.read_text())
    config["merged_graph"]["destination"]["tsv"]["compression"] = "tar.gz"
    config_file.write_text(yaml.safe_dump(config))
    configured = config["merged_graph"]["source"]
    archive = tmp_path / "published/fixture.tar.gz"
    sidecar = archive.with_name("fixture" + participation.SUFFIX)
    merge_kg.load_and_merge(str(config_file), sources=["mediadive"])
    subset_archive = tmp_path / "source-only.tar.gz"
    shutil.copyfile(archive, subset_archive)
    subset_manifest = tmp_path / "source-only.inputs.json"
    shutil.copyfile(sidecar, subset_manifest)
    _verify_input_bindings(subset_archive, subset_manifest, sources, configured, subset=True)
    merge_kg.load_and_merge(str(config_file))
    full = _verify_input_bindings(archive, sidecar, sources, configured, subset=False)
    ordered_archive = tmp_path / "full.tar.gz"
    ordered_manifest = tmp_path / "full.inputs.json"
    shutil.copyfile(archive, ordered_archive)
    shutil.copyfile(sidecar, ordered_manifest)
    config["merged_graph"]["source"] = dict(reversed(configured.items()))
    config_file.write_text(yaml.safe_dump(config, sort_keys=False))
    merge_kg.load_and_merge(str(config_file))
    with tarfile.open(archive) as reordered:
        reordered_provenance = read_json(reordered.extractfile("manifest.json").read())["provenance"]
    physical = SourceAdmission().capture(archive)
    reordered_receipt = read_json(sidecar.read_bytes())
    assert reordered_receipt["graph_inputs"]["source_order"] == list(reversed(configured))
    assert reordered_receipt["archive"] == physical
    with pytest.raises(ValueError, match="different source order"):
        participation.archive_scope(reordered_provenance, physical, reordered_receipt, configured)
    forged = tmp_path / "source-only-spliced.tar.gz"
    with tarfile.open(subset_archive) as source_tar, tarfile.open(forged, "w:gz") as result:
        for header in source_tar:
            raw = source_tar.extractfile(header).read()
            if header.name == "manifest.json":
                altered = read_json(raw)
                altered["provenance"]["admitted_graph_inputs"] = full["graph_inputs"]
                raw = canonical_json(altered)
            header.size = len(raw)
            result.addfile(header, io.BytesIO(raw))
    with tarfile.open(forged) as result:
        provenance = read_json(result.extractfile("manifest.json").read())["provenance"]
    with pytest.raises(ValueError, match="caller-selected manifest"):
        participation.archive_scope(provenance, SourceAdmission().capture(forged), full, configured)


def _verify_input_bindings(archive, sidecar, sources, configured, *, subset):
    """Reopen each producer's exact inputs and both independently retained products."""
    with tarfile.open(archive) as tar:
        provenance = json.load(tar.extractfile("manifest.json"))["provenance"]
    physical = SourceAdmission().capture(archive)
    guard = SourceAdmission()
    chosen = {"path": str(sidecar), "sha256": content_sha256(sidecar.read_bytes())}
    expected, pin = participation.selected_manifest(chosen, guard)
    assert pin == chosen["sha256"] and expected == read_json(sidecar.read_bytes())
    admitted = expected["graph_inputs"]["sources"]
    assert set(admitted) == ({"mediadive"} if subset else {"mediadive", "bacdive"})
    assert expected["graph_inputs"]["source_order"] == (["mediadive"] if subset else list(configured))
    for name, members in admitted.items():
        directory = sources[name].output_dir
        for member in members:
            assert member["producer"] == name
            assert member["fingerprint_location"] == "graph_directory"
            assert member["identity"] == guard.capture(directory / member["member"])
            for field in ("completion", "fingerprint"):
                binding = member[field]
                assert binding == {"name": binding["name"], **guard.capture(directory / binding["name"])}
    assert participation.archive_scope(provenance, physical, None, configured) == "independent_build_manifest_missing"
    actual = participation.archive_scope(provenance, physical, expected, configured)
    assert actual == ("verified_different_source_roster" if subset else "verified_complete_build_inputs")
    assert final_archive_blockers(actual, chosen) == (
        ["final_archive_ingredient_occurrences_unverified"] if subset else []
    )
    directory = sources["mediadive"].output_dir
    material = {
        "members": {name: guard.capture(directory / name) for name in ("nodes.tsv", "edges.tsv")},
        "completion": guard.capture(directory / "source_finalization.json")["sha256"],
        "fingerprint": guard.capture(directory / "source_fingerprint.json")["sha256"],
    }
    assert participation.archive_scope(provenance, physical, expected, configured, material) == actual
    for key in ("completion", "fingerprint"):
        with pytest.raises(ValueError, match="independently selected ingredient source"):
            participation.archive_scope(provenance, physical, expected, configured, {**material, key: "0" * 64})
    mutated = copy.deepcopy(provenance)
    mutated["admitted_graph_inputs"]["sources"]["mediadive"][0]["producer"] = "bacdive"
    with pytest.raises(ValueError, match="caller-selected manifest"):
        participation.archive_scope(mutated, physical, expected, configured)
    altered_pair = participation.archive_receipt(physical, mutated["admitted_graph_inputs"])
    with pytest.raises(ValueError, match="different native producer"):
        participation.archive_scope(mutated, physical, altered_pair, configured)
    altered = copy.deepcopy(configured)
    altered["mediadive"]["input"]["format"] = "different-format"
    with pytest.raises(ValueError, match="different source definition"):
        participation.archive_scope(provenance, physical, expected, altered)
    with pytest.raises(ValueError, match="caller-selected manifest"):
        participation.archive_scope(provenance, {**physical, "sha256": "0" * 64}, expected, configured)
    with pytest.raises(ValueError, match="changed caller-selected"):
        participation.selected_manifest({**chosen, "sha256": "0" * 64}, guard)
    guard.verify()
    return expected


@pytest.mark.parametrize("source_label", [{"scope": "finalized_mediadive_source_only"}, {"kgx_merge_performed": False}])
def test_source_package_cannot_clear_the_final_ingredient_archive_blocker(source_label):
    """Original source events can be verified in a package that explicitly did not run KGX."""
    scope = participation.archive_scope(source_label, {}, None, {})
    assert scope == "finalized_source_only"
    assert final_archive_blockers(scope, None) == [
        "final_archive_ingredient_occurrences_unverified",
        "caller_selected_build_input_manifest_required",
    ]
    with pytest.raises(ValueError, match="source-only archive"):
        participation.archive_scope(source_label, {}, {"caller": "selected"}, {})
    with pytest.raises(ValueError, match="source-only archive"):
        participation.archive_scope({**source_label, "admitted_graph_inputs": {}}, {}, None, {})


def test_historical_source_and_live_manifest_selection_are_distinct(tmp_path):
    """Historical absence and a planned-but-unpublished receipt cannot grant complete archive acceptance."""
    historical = {"source_finalization": {"required": True, "diagnostic_opt_out": False}}
    scope = participation.archive_scope(historical, {}, None, {})
    assert scope == "historical_participation_unverified"
    assert "final_archive_ingredient_occurrences_unverified" in final_archive_blockers(scope, None)
    with pytest.raises(ValueError, match="historical archive"):
        participation.archive_scope(historical, {}, {"caller": "selected"}, {})
    staged, published = tmp_path / "stage.json", tmp_path / "published.json"
    staged.write_text('{"test":true}')
    chosen = {"publish_paths": [str(published)]}
    guard = SourceAdmission()
    assert participation.selected_manifest(chosen, guard) == (None, None)
    assert participation.selected_manifest(None, guard, (staged, published)) == (None, None)
    assert participation.selected_manifest(chosen, guard, (staged, published))[0] == {"test": True}
    with pytest.raises(ValueError, match="was not selected"):
        participation.selected_manifest(chosen, guard, (staged, tmp_path / "different.json"))
