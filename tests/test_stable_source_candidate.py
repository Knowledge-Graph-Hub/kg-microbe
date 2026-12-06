"""Native runtime admission and lossless persistence for stable MIM candidates."""

import csv
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from kg_microbe.utils import stable_source_candidate
from kg_microbe.utils.ingredient_bundle_contract import canonical_json
from kg_microbe.utils.stable_source_candidate import (
    CONTRACT,
    REGISTERED_OWNER_CONTRACT,
    StableSourceCandidate,
    _Snapshots,
    producer_members,
)


def sha(path):
    """Fingerprint actual fixture bytes without changing them."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def put(path, value):
    """Write synthetic control metadata inside the test's private directory."""
    path.write_bytes(canonical_json(value) + b"\n")


def select(root, producer, executable, output, *, companion_mode="required/v1"):
    """Select genuine existing native products; hashes do not replace validation."""
    source = root / "candidate"
    companion = root / "companion-output"

    def head(folder):
        """Read the actual fixture or producer Git revision."""
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=folder).decode().strip()  # noqa: S607

    receipt = json.loads((source / "producer.json").read_bytes())
    selection = {
        "contract": CONTRACT,
        "mode": "candidate_only",
        "companion_mode": companion_mode,
        "profile_sha256": sha(Path(__file__).parents[1] / "kg_microbe/profiles/stable_source_kgx_v1.yaml"),
        "mim_root": str(root),
        "mim_revision": head(root),
        "producer_root": str(producer),
        "producer_revision": head(producer),
        "producer_files": {name: sha(producer / name) for name in producer_members(producer)},
        "python": {
            "path": str(executable),
            "realpath": str(executable.resolve()),
            "sha256": sha(executable.resolve()),
            "runtime": receipt["runtime"],
        },
        "source_review": {"path": "source-review.json", "sha256": sha(root / "source-review.json")},
        "source_output": {"path": "candidate", "manifest_sha256": sha(source / "manifest.json")},
        "companion_review": (
            {"path": "companion-review.json", "sha256": sha(root / "companion-review.json")}
            if companion_mode == "required/v1"
            else None
        ),
        "companion_output": (
            {"path": "companion-output", "manifest_sha256": sha(companion / "manifest.json")}
            if companion_mode == "required/v1"
            else None
        ),
        "lineage": None,
    }
    put(output, selection)
    return selection


@pytest.fixture
def native_selection(tmp_path):
    """Use explicitly selected real native fixtures, with no network or campaign writes."""
    names = ("MIM_STABLE_TEST_PRODUCTS", "MIM_STABLE_TEST_PRODUCER", "MIM_STABLE_TEST_PYTHON")
    if any(not os.environ.get(name) for name in names):
        pytest.skip("Explicit native MIM 3.13 runtime, code and genuine product fixture required")
    original, producer, executable = (Path(os.environ[name]).absolute() for name in names)
    root = tmp_path / "native-fixture"
    shutil.copytree(original, root, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    path = tmp_path / "selection.json"
    value = select(root, producer, executable, path)
    return root, path, value


def test_registered_owner_selection_round_trip(native_selection, tmp_path):
    """Replay the selected graph version and account for every active native owner."""
    _, path, selection = native_selection
    selection["contract"] = REGISTERED_OWNER_CONTRACT
    put(path, selection)
    candidate = StableSourceCandidate(path, selection_sha256=sha(path))
    output = tmp_path / "registered-owners"
    pin = candidate.export_candidate(output)
    restored = StableSourceCandidate.reload(output, manifest_sha256=pin)
    nodes, edges = restored.graph_rows()
    owners = {owner.replace("MIM:", "MIM.ingredient:", 1) for owner in restored.payload()["owners"]}
    assert {row["id"] for row in nodes if row["ingredient_record_kind"] == "stable_concept"} == owners
    restored.verify_graph_rows(nodes, edges)
    next(row for row in nodes if row["id"] in owners)["name"] = "altered name"
    with pytest.raises(ValueError, match="graph rows differ"):
        restored.verify_graph_rows(nodes, edges)
    manifest_path = output / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    assert manifest["contract"] == REGISTERED_OWNER_CONTRACT
    manifest["contract"] = CONTRACT
    put(manifest_path, manifest)
    with pytest.raises(ValueError, match="persisted candidate mode"):
        StableSourceCandidate.reload(output, manifest_sha256=sha(manifest_path))


def test_snapshot_same_bytes_replacement_refused(tmp_path):
    """A changed inode is refused even when replacement bytes match exactly."""
    original = tmp_path / "input"
    original.write_bytes(b"same")
    snapshot = _Snapshots()
    snapshot.add(original)
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"same")
    assert replacement.stat().st_ino != original.stat().st_ino
    replacement.replace(original)
    with pytest.raises(ValueError, match="input changed between reads"):
        snapshot.verify()


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "extra"])
def test_snapshot_alias_and_inventory_refused(tmp_path, kind):
    """A complete product may not gain an aliased or undeclared member."""
    original = tmp_path / "input"
    original.write_bytes(b"data")
    snapshot = _Snapshots()
    snapshot.add(original)
    snapshot.directory(tmp_path, ["input"])
    other = tmp_path / "other"
    if kind == "symlink":
        other.symlink_to(original)
    elif kind == "hardlink":
        os.link(original, other)
    else:
        other.write_bytes(b"data")
    with pytest.raises(ValueError, match="aliased|inventory|input changed"):
        snapshot.verify()
    if kind == "hardlink":
        with pytest.raises(ValueError, match="physical input alias"):
            snapshot.add(other)


def test_real_native_admission_persistence_and_reload(native_selection, tmp_path, local_source_schema):
    """Actual native validators and fresh reload retain both authorities and evidence."""
    root, path, _ = native_selection
    candidate = StableSourceCandidate(path, selection_sha256=sha(path))
    payload = candidate.payload()
    assert payload["status"] == "PRIVATE_NOT_KG_ACCEPTED"
    assert payload["production_authorized"] is False
    assert candidate.native_execution["exit_status"] == 0
    execution_copy = candidate.native_execution
    execution_copy["exit_status"] = 7
    selection_copy = candidate.selection
    selection_copy["companion_mode"] = "absent/v1"
    assert candidate.native_execution["exit_status"] == 0
    assert candidate.selection["companion_mode"] == "required/v1"
    for owner in payload["owners"].values():
        assert hashlib.sha256(owner["record_yaml_utf8"].encode()).hexdigest() == owner["sha256"]
    assert candidate.resolve_source("SOURCE:1") == "MIM.ingredient:0000001"
    assert candidate.resolve_source("SOURCE:4") == "MIM.ingredient:0000004"
    assert candidate.resolve_source("raw exact") is None
    assert candidate.resolve_source("CHEBI:1") is None
    with pytest.raises(ValueError, match="occurrence"):
        candidate.resolve_source("SOURCE:1", occurrence_position=99)
    assert payload["owners"]["MIM:0000004"]["record"]["mapping_status"] == "UNMAPPED"
    assert (
        payload["owners"]["MIM:0000001"]["record"]["identifier"]
        == payload["owners"]["MIM:0000005"]["record"]["identifier"]
    )
    assert len(payload["owners"]) == 5
    assert candidate.legacy_identifier_owners("CHEBI:1") == ["MIM:0000001", "MIM:0000005"]
    assert candidate.audit()["native_bound_owner_counts"] == {
        "exact_external": 1,
        "stable_mim_plus_inexact": 2,
        "stable_mim_only": 1,
    }
    assert {row["predicate_id"] for row in payload["external_supported"]} == {
        "skos:exactMatch",
        "skos:broadMatch",
        "skos:closeMatch",
    }
    assert len(payload["companion"]["mappings"]) == 1
    assert payload["source_decisions"][1]["payload"]["occurrences"]
    nodes, edges = candidate.graph_rows()
    assert all(edge["predicate"] != "biolink:subclass_of" for edge in edges)
    assert any(node["id"] == "MIM.ingredient:0000004" for node in nodes)
    payload["claims"].clear()
    assert candidate.payload()["claims"]
    output = tmp_path / "persisted"
    pin = candidate.export_candidate(output)
    loaded = StableSourceCandidate.reload(output, manifest_sha256=pin)
    assert loaded.payload() == candidate.payload()
    assert (output / "native-source/producer.json").read_bytes() == (root / "candidate/producer.json").read_bytes()
    assert loaded.native_execution["exit_status"] == 0
    finalize_and_reload(candidate, tmp_path)
    # A rehashed mode switch cannot silently strip a persisted companion lane.
    altered = json.loads((output / "selection.json").read_bytes())
    altered.update(companion_mode="absent/v1", companion_review=None, companion_output=None)
    put(output / "selection.json", altered)
    manifest = json.loads((output / "manifest.json").read_bytes())
    manifest["selection_sha256"] = manifest["files"]["selection.json"] = sha(output / "selection.json")
    put(output / "manifest.json", manifest)
    with pytest.raises(ValueError, match="persisted candidate mode"):
        StableSourceCandidate.reload(output, manifest_sha256=sha(output / "manifest.json"))


def finalize_and_reload(candidate, tmp_path):
    """Exercise actual native KG finalization/archive on actual native MIM assertions."""
    from kg_microbe.merge_utils.artifact_manifest import file_identity, write_graph_archive
    from kg_microbe.transform_utils.transform import Transform
    from kg_microbe.utils.graph_schema import canonical_header
    from kg_microbe.utils.source_finalization import graph_rows, verify_finalized_source_files
    from kg_microbe.utils.tsv_io import tsv_dict_writer

    raw = tmp_path / "graph-raw"
    raw.mkdir()
    if (candidate.payload()["companion"] or {}).get("retained_obligations") is not None:
        # #1859 reuses native primary-source statements, not invented categories
        # or a change to production authority inputs, policy or finalization.
        native = Path(__file__).parent / "resources/ingredient_bundle/native"
        foodon = json.loads((native / "foodon-origin.json").read_bytes())
        origin = json.loads((native / "acceptance-native-origin.json").read_bytes())
        for name, target, expected in (
            ("foodon-authority.json", "foodon.json", foodon["fixture_sha256"]),
            ("micro-authority.owl", "micro.owl", origin["members"]["micro-authority.owl"]["sha256"]),
        ):
            assert sha(native / name) == expected
            shutil.copyfile(native / name, raw / target)
    transform = Transform("stable_mim_native_candidate_fixture", raw, tmp_path / "graph")
    transform.TSV_QUOTING = csv.QUOTE_NONE
    candidate.bind_to_transform(transform)
    nodes, edges = candidate.graph_rows()
    for path, rows, is_node in ((transform.output_node_file, nodes, True), (transform.output_edge_file, edges, False)):
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = tsv_dict_writer(
                stream, fieldnames=canonical_header(rows[0], is_node), quoting=csv.QUOTE_NONE, quotechar=None
            )
            writer.writeheader()
            writer.writerows(rows)
    transform.finalize(fresh_run=True)
    paths = [transform.output_node_file, transform.output_edge_file]
    verify_finalized_source_files(paths)
    identities = {path.name: file_identity(path) for path in paths}
    finalized_nodes, finalized_edges = (list(graph_rows(path)) for path in paths)
    candidate.verify_graph_rows(finalized_nodes, finalized_edges)
    archive_path = tmp_path / "native-stable-candidate.tar.gz"
    provenance = {
        "mode": "candidate_only",
        "status": "PRIVATE_NOT_KG_ACCEPTED",
        "production_authorized": False,
        "selection_sha256": candidate.fingerprint,
        "source_manifest_sha256": candidate.selection["source_output"]["manifest_sha256"],
        "companion_mode": candidate.selection["companion_mode"],
        "profile_sha256": candidate.selection["profile_sha256"],
    }
    write_graph_archive(archive_path, paths, provenance, expected_members=identities)
    with tarfile.open(archive_path) as archive:
        manifest = json.load(archive.extractfile("manifest.json"))
        assert manifest["members"] == identities and manifest["provenance"] == provenance
        reloaded = []
        for name in ("nodes.tsv", "edges.tsv"):
            content = archive.extractfile(name).read()
            assert hashlib.sha256(content).hexdigest() == identities[name]["sha256"]
            reloaded.append(list(csv.DictReader(io.StringIO(content.decode()), delimiter="\t", quoting=csv.QUOTE_NONE)))
    candidate.verify_graph_rows(*reloaded)
    retained = (candidate.payload()["companion"] or {}).get("retained_obligations")
    if retained is not None:
        from tests.test_stable_retained_companion import reconstruct_retained_ledger

        assert reconstruct_retained_ledger(reloaded[1]) == retained
        assert reconstruct_retained_ledger(list(reversed(reloaded[1]))) == retained
        for control in ("missing", "duplicate", "wrong_index", "ledger_hash"):
            altered = deepcopy(reloaded[1])
            target = next(
                i
                for i, row in enumerate(altered)
                if json.loads(row["ingredient_assertion_json"]).get("kind") == "retained_obligation"
            )
            if control == "missing":
                altered.pop(target)
            elif control == "duplicate":
                altered.append(deepcopy(altered[target]))
            else:
                value = json.loads(altered[target]["ingredient_assertion_json"])
                if control == "wrong_index":
                    value["entry_position"] += 1
                else:
                    value["ledger_sha256"] = "0" * 64
                altered[target]["ingredient_assertion_json"] = canonical_json(value).decode()
            with pytest.raises((ValueError, AssertionError)):
                reconstruct_retained_ledger(altered)
            with pytest.raises(ValueError, match="graph rows"):
                candidate.verify_graph_rows(reloaded[0], altered)
    for control in ("profile", "fingerprint", "lost", "endpoint"):
        altered_nodes, altered_edges = deepcopy(reloaded)
        if control == "profile":
            altered_edges[0]["ingredient_profile"] = "mimprofile:ingredient-kgx/v1"
        elif control == "fingerprint":
            altered_edges[0]["ingredient_bundle_sha256"] = "0" * 64
        elif control == "lost":
            altered_edges.pop()
        else:
            altered_edges[0]["subject"] = "MIM.ingredient:0000005"
        with pytest.raises(ValueError, match="profile|fingerprint|graph rows"):
            candidate.verify_graph_rows(altered_nodes, altered_edges)


@pytest.mark.parametrize(
    "control",
    ["producer", "runtime", "revision", "missing_product", "extra_product", "source_review", "companion_review"],
)
def test_bad_selection_or_current_product_refused(native_selection, control):
    """Pins and complete current products fail before any consumer identity is exposed."""
    root, path, value = native_selection
    if control == "producer":
        value["producer_files"]["src/mediaingredientmech/export/source_bindings.py"] = "0" * 64
    elif control == "runtime":
        value["python"]["sha256"] = "0" * 64
    elif control == "revision":
        value["mim_revision"] = "0" * 40
    elif control == "missing_product":
        (root / "candidate/withheld-source-bindings.sssom.tsv").unlink()
    elif control == "extra_product":
        (root / "candidate/extra").write_bytes(b"unexpected")
    else:
        value[control]["sha256"] = "0" * 64
    put(path, value)
    with pytest.raises(ValueError, match="pin|inventory|revision"):
        StableSourceCandidate(path, selection_sha256=sha(path))


def test_rehashed_external_row_still_requires_native_reconstruction(native_selection):
    """Rehashing changed output cannot replace the native review/replay authority."""
    root, path, value = native_selection
    output = root / "candidate"
    member = output / "external-ingredient_mappings.sssom.tsv"
    member.write_bytes(member.read_bytes().replace(b"skos:broadMatch", b"skos:exactMatch"))
    manifest = json.loads((output / "manifest.json").read_bytes())
    manifest["files"][member.name] = sha(member)
    put(output / "manifest.json", manifest)
    value["source_output"]["manifest_sha256"] = sha(output / "manifest.json")
    put(path, value)
    with pytest.raises(
        ValueError,
        match="native validation failed.*",
    ):
        StableSourceCandidate(path, selection_sha256=sha(path))


def test_mutation_after_native_validation_refused(native_selection, monkeypatch):
    """Late input drift prevents a success object even after real native validation."""
    root, path, _ = native_selection
    original = subprocess.run

    def change_after_native(argv, **kwargs):
        """Inject source drift only after the genuine native validation succeeds."""
        result = original(argv, **kwargs)
        if any(str(value).endswith("stable_source_native_bridge.py") for value in argv):
            assert result.returncode == 0, result.stderr.decode()
            with (root / "primary-source.txt").open("ab") as stream:
                stream.write(b"late fixture drift")
        return result

    monkeypatch.setattr(subprocess, "run", change_after_native)
    with pytest.raises(ValueError, match="input changed between reads"):
        StableSourceCandidate(path, selection_sha256=sha(path))


@pytest.mark.parametrize(
    "variant",
    [
        "narrow",
        "held",
        "empty",
        "rename",
        "terminal-invalid",
        "legacy-held",
        "all-withheld",
        "multiline",
        "multiline-withheld",
        "retained",
    ],
)
def test_actual_native_variant_through_consumer(tmp_path, local_source_schema, variant):
    """Keep genuine native synthetic science distinct through the actual KG boundary."""
    if not os.environ.get("MIM_STABLE_TEST_PRODUCER") or not os.environ.get("MIM_STABLE_TEST_PYTHON"):
        pytest.skip("Explicit native MIM 3.13 runtime and pinned code required")
    producer = Path(os.environ["MIM_STABLE_TEST_PRODUCER"])
    executable = Path(os.environ["MIM_STABLE_TEST_PYTHON"])
    helper = Path(__file__).parent / "resources/stable_mim_native_fixture.py"
    root = tmp_path / "new-native-fixture"
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=producer).decode().strip()  # noqa: S607
    argv = [
        str(executable),
        "-I",
        "-B",
        str(helper),
        "--mim-root",
        str(producer),
        "--mim-head",
        head,
        "--fixture-sha256",
        sha(producer / "tests/test_source_bindings.py"),
        "--python",
        str(executable),
        "--python-sha256",
        sha(executable.resolve()),
        "--output",
        str(root),
        "--variant",
        variant,
    ]
    completed = subprocess.run(argv, cwd=tmp_path, capture_output=True, check=False)  # noqa: S603 - selected test runtime
    (tmp_path / "constructor-stdout.txt").write_bytes(completed.stdout)
    (tmp_path / "constructor-stderr.txt").write_bytes(completed.stderr)
    put(
        tmp_path / "constructor-command.json",
        {"argv": argv, "exit_status": completed.returncode, "helper_sha256": sha(helper), "synthetic_only": True},
    )
    assert completed.returncode == 0, completed.stderr.decode()
    result = json.loads(completed.stdout)
    if variant == "terminal-invalid":
        assert result["status"] == "EXPECTED_NATIVE_REFUSAL"
        assert "retired MIM ID" in result["refusal"]["message"]
        assert not (root / "candidate").exists()
        return
    assert result["status"] == "SYNTHETIC_NATIVE_PRODUCTS_COMPLETE"
    selection_path = tmp_path / "selection.json"
    select(root, producer, executable, selection_path, companion_mode=result["companion_mode"])
    candidate = StableSourceCandidate(selection_path, selection_sha256=sha(selection_path))
    payload = candidate.payload()
    if variant == "narrow":
        assert candidate.resolve_source("SOURCE:1") == "MIM.ingredient:0000001"
        assert candidate.resolve_source("SOURCE:5") == "MIM.ingredient:0000005"
        assert (
            sum(
                row["object_id"] == "CHEBI:1" and row["predicate_id"] == "skos:exactMatch"
                for row in payload["external_supported"]
            )
            == 2
        )
        assert any(row["predicate_id"] == "skos:narrowMatch" for row in payload["external_supported"])
    elif variant == "held":
        assert candidate.resolve_source("SOURCE:1") is None
        assert candidate.resolve_source("SOURCE:4") is None
        assert payload["source_decisions"][0]["payload"]["holds"]
        assert payload["source_decisions"][3]["payload"]["owner_record"] is None
        # Independent external/companion authority does not clear either source hold.
        assert any(row["subject_id"] == "MIM:0000001" for row in payload["external_supported"])
        assert payload["companion"]["mappings"][0]["ext_identity_authorized"] == "true"
    elif variant == "empty":
        assert payload["external_supported"] == payload["external_withheld"] == []
        assert payload["companion"] is None and payload["companion_mode"] == "absent/v1"
        assert not (root / "companion-output").exists()
        assert not (root / "companion-review.json").exists()
        assert len(payload["claims"]) == 4
        assert candidate.audit()["native_bound_owner_counts"] == {
            "exact_external": 0,
            "stable_mim_plus_inexact": 0,
            "stable_mim_only": 4,
        }
    elif variant == "rename":
        assert candidate.resolve_source("SOURCE:4") == "MIM.ingredient:0000004"
        assert payload["owners"]["MIM:0000004"]["path"].endswith("Renamed_material.yaml")
        assert {"MIM:Ungrounded", "MIM:Another_old_name"} <= set(
            payload["owners"]["MIM:0000004"]["record"]["legacy_identifiers"]
        )
        assert candidate.legacy_identifier_owners("MIM:Ungrounded") == ["MIM:0000004"]
    elif variant == "legacy-held":
        assert candidate.resolve_source("SOURCE:1") == "MIM.ingredient:0000001"
        assert candidate.resolve_source("SOURCE:5") == "MIM.ingredient:0000005"
        assert payload["lineage"]["status"] == "CONSUMER_LINEAGE_UNRESOLVED"
        assert payload["consumer_admission"]["held_owners"] == ["MIM:0000001"]
        assert payload["consumer_admission"]["held_external_supported_rows"] == 1
        assert payload["consumer_holds"][0]["legacy_subject"] == "MIM:L-alpha-Phosphatidylcholine"
        assert sum(row["object_id"] == "CHEBI:1" for row in payload["external_supported"]) == 2
        _, graph_edges = candidate.graph_rows()
        assert not any(row["subject"] == "MIM.ingredient:0000001" and row["object"] == "CHEBI:1" for row in graph_edges)
        assert any(row["subject"] == "MIM.ingredient:0000005" and row["object"] == "CHEBI:1" for row in graph_edges)
    elif variant in {"multiline", "multiline-withheld"}:
        lane = "external_supported" if variant == "multiline" else "external_withheld"
        row = payload[lane][0]
        assert row["comment"] == "Synthetic first line\r\n# literal quoted annotation line\r\nSynthetic last line"
        assert payload["external_dispositions"][0]["row_sha256"] == hashlib.sha256(canonical_json(row)).hexdigest()
        assert payload["external_dispositions"][0]["disposition"] == (
            "SUPPORTED" if variant == "multiline" else "WITHHOLD"
        )
    elif variant == "all-withheld":
        assert payload["external_supported"] == []
        assert len(payload["external_withheld"]) == 4
        assert {row["disposition"] for row in payload["external_dispositions"]} == {"WITHHOLD"}
        assert len(payload["claims"]) == 4
        assert payload["companion"] is None and payload["companion_mode"] == "absent/v1"
        assert candidate.audit()["external_withheld_rows"] == 4
    elif variant == "retained":
        from kg_microbe.utils.ingredient_bundle_contract import validate_bundle as legacy_validate_bundle
        from kg_microbe.utils.stable_ingredient_kgx import stable_identifier_uri
        from tests.test_stable_retained_companion import reconstruct_retained_ledger

        # The unchanged older portable consumer must refuse the new capability.
        with pytest.raises(ValueError, match="capabilities"):
            legacy_validate_bundle(root / "companion-output")
        ledger = payload["companion"]["retained_obligations"]
        assert candidate.audit()["retained_companion_counts"] == {
            "claim_count": 51,
            "owner_count": 20,
            "emitted_claim_count": 37,
            "retained_claim_count": 14,
        }
        retained = [entry for entry in ledger["entries"] if entry["partition"] == "retained"]
        assert len(retained) == 14
        assert {entry["claim"]["owner_record"] for entry in retained} == {
            "data/ingredients/mapped/Bovine_Serum_Albumin.yaml"
        }
        assert candidate.resolve_source("SOURCE:BSA") is None
        assert candidate.resolve_source("SOURCE:retained-control").startswith("MIM.ingredient:")
        assert candidate.resolve_source("NCIT:C85253") is None
        assert any(entry["decision"]["disposition"] == "SUPPORTED" for entry in retained)
        assert payload["companion"]["products"] == []
        assert candidate.audit()["companion_counts"] == {
            "mappings": 19,
            "identifiers": 16,
            "products": 0,
            "occurrences": 2,
        }
        nodes, edges = candidate.graph_rows()
        envelopes = [json.loads(edge["ingredient_assertion_json"]) for edge in edges]
        assert reconstruct_retained_ledger(edges) == ledger
        for claim in payload["claims"]:
            assert stable_identifier_uri(claim["original_object_id"]) == stable_identifier_uri(claim["object_id"])
            assert claim["original_object_id"].startswith("MIM:")
            assert claim["object_id"].startswith("MIM.ingredient:")
        assert all(edge["predicate"] != "biolink:subclass_of" for edge in edges)
        assert not any(
            entry.get("representation") == "active_mapping"
            and (
                entry["payload"].get("subject_id") in {"SOURCE:BSA", "MIM:0000522"}
                or entry["payload"].get("object_id") == "MIM.ingredient:0000522"
            )
            for entry in envelopes
        )
        pin = candidate.export_candidate(tmp_path / "retained-persisted")
        restored = StableSourceCandidate.reload(tmp_path / "retained-persisted", manifest_sha256=pin)
        assert restored.payload() == payload
        assert restored.payload()["companion"]["retained_obligations"] == ledger
        assert restored.graph_rows() == (nodes, edges)
    finalize_and_reload(candidate, tmp_path)
    if variant in {"empty", "all-withheld", "multiline-withheld"}:
        output = tmp_path / "persisted-source-only"
        pin = candidate.export_candidate(output)
        assert not (output / "native-companion").exists()
        restored = StableSourceCandidate.reload(output, manifest_sha256=pin)
        assert restored.payload() == payload
        assert restored.audit()["companion_counts"] is None
        assert not any(
            json.loads(edge["ingredient_assertion_json"])["lane"] == "companion" for edge in restored.graph_rows()[1]
        )
        if variant == "empty":
            # A rehashed fabricated companion member is still outside the
            # explicit absent-mode inventory; it cannot add annotation authority.
            invented = output / "native-companion/invented.json"
            invented.parent.mkdir()
            invented.write_bytes(b"{}\n")
            manifest = json.loads((output / "manifest.json").read_bytes())
            manifest["files"]["native-companion/invented.json"] = sha(invented)
            put(output / "manifest.json", manifest)
            with pytest.raises(ValueError, match="member inventory"):
                StableSourceCandidate.reload(output, manifest_sha256=sha(output / "manifest.json"))


@pytest.mark.parametrize(
    "control", ["missing_required", "absent_supplied", "unversioned", "invalid_supplied", "source_dependency"]
)
def test_companion_mode_is_explicit_and_never_a_fallback(native_selection, control):
    """Missing required evidence never becomes a source-only admission."""
    root, path, value = native_selection
    if control == "missing_required":
        value["companion_review"] = value["companion_output"] = None
    elif control == "absent_supplied":
        value["companion_mode"] = "absent/v1"
    elif control == "unversioned":
        value["companion_mode"] = "absent"
    elif control == "source_dependency":
        value.update(companion_mode="absent/v1", companion_review=None, companion_output=None)
        # This source-required review evidence is still mandatory in absent mode.
        (root / "primary-source.txt").unlink()
    else:
        (root / "companion-output/review.json").write_bytes(b"{}\n")
        manifest = json.loads((root / "companion-output/manifest.json").read_bytes())
        manifest["members"]["review.json"] = {"sha256": sha(root / "companion-output/review.json"), "bytes": 3}
        put(root / "companion-output/manifest.json", manifest)
        value["companion_output"]["manifest_sha256"] = sha(root / "companion-output/manifest.json")
    put(path, value)
    with pytest.raises(
        (ValueError, FileNotFoundError), match="fields|companion mode|native validation failed|primary-source"
    ):
        StableSourceCandidate(path, selection_sha256=sha(path))


def test_late_candidate_write_drift_preserves_failure(native_selection, tmp_path, monkeypatch):
    """A late output edit cannot produce a successful candidate installation."""
    root, path, _ = native_selection
    original_source = sha(root / "candidate/manifest.json")
    candidate = StableSourceCandidate(path, selection_sha256=sha(path))
    output = tmp_path / "failed-installation"
    original = _Snapshots.add

    def drift(snapshot, file, digest=None):
        """Change installed assertion bytes after their manifest has been captured."""
        result = original(snapshot, file, digest)
        if Path(file) == output / "manifest.json":
            with (output / "assertions.json").open("ab") as stream:
                stream.write(b"changed after publication")
        return result

    monkeypatch.setattr(_Snapshots, "add", drift)
    with pytest.raises(ValueError, match="input changed between reads"):
        candidate.export_candidate(output)
    assert (output / "FAILED.json").exists()
    assert json.loads((output / "FAILED.json").read_bytes())["status"] == "FAILED_CANDIDATE"
    assert sha(root / "candidate/manifest.json") == original_source


@pytest.mark.parametrize("product", ["source_output", "companion_output"])
@pytest.mark.parametrize("spelling", ["exact", "case-alias", "symlink", "dot-parent"])
def test_native_output_descendant_refused_before_writes(native_selection, tmp_path, product, spelling):
    """Reject #1829 overlap before changing any admitted product membership."""
    root, path, selection = native_selection
    candidate = StableSourceCandidate(path, selection_sha256=sha(path))
    directory = root / selection[product]["path"]
    before = {p.relative_to(directory).as_posix(): sha(p) for p in directory.rglob("*") if p.is_file()}
    if spelling == "case-alias":
        destination = directory.with_name(directory.name.upper()) / "new-child"
    elif spelling == "symlink":
        alias = tmp_path / "product-alias"
        alias.symlink_to(directory, target_is_directory=True)
        destination = alias / "new-child"
    elif spelling == "dot-parent":
        destination = directory / ".." / directory.name / "new-child"
    else:
        destination = directory / "new-child"
    with pytest.raises(ValueError, match="overlaps|aliased"):
        candidate.export_candidate(destination)
    assert not destination.exists()
    assert not (directory / "new-child").exists()
    assert {p.relative_to(directory).as_posix(): sha(p) for p in directory.rglob("*") if p.is_file()} == before
    candidate.verify_current()


@pytest.mark.parametrize("mutation", ["add", "remove", "case-alias", "symlink", "hardlink", "directory-alias"])
def test_native_owner_membership_drift_refused(native_selection, tmp_path, mutation):
    """Keep #1830 complete owner membership live after genuine native admission."""
    root, path, _ = native_selection
    candidate = StableSourceCandidate(path, selection_sha256=sha(path))
    directory = root / "data/ingredients/unmapped"
    original = next(directory.glob("*.yaml"))
    added = directory / "Unexpected_owner.yaml"
    if mutation == "add":
        added.write_bytes(original.read_bytes())
    elif mutation == "remove":
        original.unlink()
    elif mutation == "case-alias":
        original.rename(original.with_name(original.name.swapcase()))
    elif mutation == "symlink":
        added.symlink_to(original)
    elif mutation == "hardlink":
        os.link(original, added)
    else:
        moved = directory.with_name("moved-unmapped")
        directory.rename(moved)
        directory.symlink_to(moved, target_is_directory=True)
    # No replacement scientific vote, native revalidation, output or admission.
    for use in (candidate.verify_current, candidate.payload, candidate.graph_rows):
        with pytest.raises((ValueError, FileNotFoundError), match="owner|aliased|changed|No such file"):
            use()
    destination = tmp_path / "refused-candidate"
    with pytest.raises((ValueError, FileNotFoundError), match="owner|aliased|changed|No such file"):
        candidate.export_candidate(destination)
    assert not destination.exists()


@pytest.mark.parametrize("product", ["source_output", "companion_output"])
def test_native_unicode_physical_output_alias_refused(native_selection, tmp_path, product):
    """Check #1829 actual filesystem identity, and retain a genuinely disjoint export."""
    root, path, selection = native_selection
    composed = tmp_path / "café-native-fixture"
    decomposed = tmp_path / "cafe\u0301-native-fixture"
    root.rename(composed)
    selection["mim_root"] = str(composed)
    put(path, selection)
    candidate = StableSourceCandidate(path, selection_sha256=sha(path))
    directory = composed / selection[product]["path"]
    alias = decomposed / selection[product]["path"]
    destination = alias / "new-child" / "nested"
    before = {p.relative_to(directory).as_posix(): sha(p) for p in directory.rglob("*") if p.is_file()}
    physically_same = alias.exists() and alias.samefile(directory)
    put(
        tmp_path / "unicode-filesystem-observation.json",
        {
            "product": product,
            "composed": str(directory),
            "decomposed": str(alias),
            "physical_alias": physically_same,
            "composed_identity": [directory.stat().st_dev, directory.stat().st_ino],
            "alias_identity": [alias.stat().st_dev, alias.stat().st_ino] if alias.exists() else None,
        },
    )
    if physically_same:
        # This is the actual APFS regression. On non-normalizing filesystems,
        # these Unicode spellings denote disjoint paths and are safe to export.
        with pytest.raises(ValueError, match="physically overlaps"):
            candidate.export_candidate(destination)
        assert not (alias / "new-child").exists()
        destination = tmp_path / "disjoint-candidate"
    else:
        assert not alias.exists()
    assert {p.relative_to(directory).as_posix(): sha(p) for p in directory.rglob("*") if p.is_file()} == before
    candidate.verify_current()
    pin = candidate.export_candidate(destination)
    restored = StableSourceCandidate.reload(destination, manifest_sha256=pin)
    assert restored.payload() == candidate.payload()
    assert not (destination / "FAILED.json").exists()
    assert {p.relative_to(directory).as_posix(): sha(p) for p in directory.rglob("*") if p.is_file()} == before


def test_unknown_companion_capability_refused_before_native_child(native_selection, monkeypatch):
    """#1859: a newer selected MIM validator cannot expand the KG consumer contract."""
    root, path, selection = native_selection
    manifest_path = root / "companion-output/manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["required_capabilities"].append("future-companion-authorization/v999")
    put(manifest_path, manifest)
    selection["companion_output"]["manifest_sha256"] = sha(manifest_path)
    put(path, selection)
    original = subprocess.run
    executions = []

    def observe(argv, **kwargs):
        """Record whether unsupported capabilities reach the actual native child."""
        if any(str(value).endswith("stable_source_native_bridge.py") for value in argv):
            executions.append(argv)
        return original(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", observe)
    with pytest.raises(ValueError, match="unsupported companion capabilities"):
        StableSourceCandidate(path, selection_sha256=sha(path))
    assert executions == []


@pytest.mark.parametrize(
    "missing",
    [
        "data/ids/mim_id_registry.tsv",
        "data/ids/mim_id_lifecycle.tsv",
        "data/ingredients/unmapped/Ungrounded.yaml",
        "data/ingredients/mapped/Shared.yaml",
    ],
)
def test_native_external_identity_closure_missing_input_refused(native_selection, tmp_path, missing):
    """#1860: native permanent identities require both ledgers and every current owner."""
    root, _, selection = native_selection
    review_path = root / "external-review.json"
    review = json.loads(review_path.read_bytes())
    assert missing in review["inputs"]
    del review["inputs"][missing]
    put(review_path, review)
    output = tmp_path / "refused-native-external-output"
    code = (
        "import sys; from pathlib import Path; "
        "sys.path.insert(0, str(Path(sys.argv[1]) / 'src')); "
        "from mediaingredientmech.export import reviewed_sssom as external; "
        "external.export_reviewed(Path(sys.argv[2]), Path('external-review.json'), Path(sys.argv[3]))"
    )
    argv = [
        selection["python"]["path"],
        "-I",
        "-B",
        "-c",
        code,
        selection["producer_root"],
        str(root),
        str(output),
    ]
    completed = subprocess.run(  # noqa: S603 - exact selected native runtime and private fixture only
        argv, cwd=tmp_path, capture_output=True, check=False, timeout=120
    )
    (tmp_path / "identity-closure-stdout.txt").write_bytes(completed.stdout)
    (tmp_path / "identity-closure-stderr.txt").write_bytes(completed.stderr)
    put(tmp_path / "identity-closure-command.json", {"argv": argv, "exit_status": completed.returncode})
    assert completed.returncode != 0
    assert f"Permanent identity input missing or changed in review: {missing}" in completed.stderr.decode()
    assert not output.exists()


def test_native_candidate_requires_cm_replay_for_integration(native_selection, tmp_path):
    """Historical native acceptance cannot imply the separate CM integration gate."""
    _, path, _ = native_selection
    candidate = StableSourceCandidate(path, selection_sha256=sha(path))
    assert candidate.native_execution["exit_status"] == 0
    integration = tmp_path / "integration.json"
    put(
        integration,
        {
            "contract": "kg-microbe-stable-source-integration/v1",
            "mode": "diagnostic_only",
            "culturemech": {},
            "kgm_source_receipt": {},
            "current_kgm": {},
            "reconciliation": {},
            "expected_counts": {
                "positive_inventory": 209784,
                "context_only": 163,
                "held": 138,
                "supported_bindings": 623,
                "withheld_bindings": 4384,
            },
            "native_occurrence_payload_column": "cm_occurrence_json",
        },
    )
    with pytest.raises(ValueError, match="native CM source/prepare/review replay capability required"):
        candidate.verify_integration(integration, selection_sha256=sha(integration))
    assert candidate.payload()["production_authorized"] is False


def test_native_reconstruction_rejects_added_cm_replay_proof(native_selection):
    """A syntactically valid proof cannot be pasted onto older genuine native output."""
    from kg_microbe.utils.stable_source_native_bridge import CM_REPLAY_CAPABILITY, CM_REPLAY_COUNTS, CM_REPLAY_INPUTS

    root, path, selection = native_selection
    manifest_path = root / "candidate/manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    name, digest = next(iter(manifest["inputs"].items()))
    manifest["required_capabilities"].append(CM_REPLAY_CAPABILITY)
    manifest["culturemech_intake_replay"] = {
        **{key: {"path": name, "sha256": digest} for key in CM_REPLAY_INPUTS},
        "counts": dict.fromkeys(CM_REPLAY_COUNTS, 0),
    }
    put(manifest_path, manifest)
    selection["source_output"]["manifest_sha256"] = sha(manifest_path)
    put(path, selection)
    with pytest.raises(ValueError, match=r"(?s)native validation failed:.*candidate bytes differ: manifest\.json"):
        StableSourceCandidate(path, selection_sha256=sha(path))


def _private_candidate_git_environment(monkeypatch, selectors):
    """Override only this module's environment view, retaining genuine OS primitives."""
    environment = {**os.environ, **selectors}
    monkeypatch.setattr(stable_source_candidate, "os", SimpleNamespace(**{**vars(os), "environ": environment}))


def _private_empty_git(root):
    """Create foreign attribution state only inside a test's private directory."""
    subprocess.run(["git", "init", "-q", str(root)], check=True)  # noqa: S603,S607
    subprocess.run(  # noqa: S603
        [  # noqa: S607
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture.invalid",
            "commit",
            "--allow-empty",
            "-qm",
            "foreign fixture revision",
        ],
        check=True,
    )
    return stable_source_candidate._head(root)


@pytest.mark.parametrize("borrowed", ["both_revisions", "producer_revision"])
def test_native_outer_revisions_cannot_borrow_foreign_git_environment(
    native_selection, tmp_path, monkeypatch, borrowed
):
    """Genuine native scientific bytes cannot certify environment-selected outer revisions."""
    root, path, selection = native_selection
    if borrowed == "both_revisions":
        foreign = tmp_path / "foreign-checkout"
        revision = _private_empty_git(foreign)
        selection["mim_revision"] = selection["producer_revision"] = revision
    else:
        foreign = root
        assert selection["producer_revision"] != selection["mim_revision"]
        selection["producer_revision"] = selection["mim_revision"]
    gitdir = subprocess.check_output(  # noqa: S603
        ["git", "-C", str(foreign), "rev-parse", "--absolute-git-dir"],  # noqa: S607
        text=True,
    ).strip()
    put(path, selection)
    _private_candidate_git_environment(monkeypatch, {"GIT_DIR": gitdir, "GIT_WORK_TREE": str(root)})
    with pytest.raises(ValueError, match="selected Git revision differs"):
        StableSourceCandidate(path, selection_sha256=sha(path))


def test_actual_native_revisions_validate_under_foreign_selectors(native_selection, tmp_path, monkeypatch):
    """The real constructor and native validators succeed using their actual selected roots."""
    _, path, _ = native_selection
    foreign = tmp_path / "unrelated-checkout"
    _private_empty_git(foreign)
    _private_candidate_git_environment(
        monkeypatch,
        {
            "GIT_DIR": str(foreign / ".git"),
            "GIT_WORK_TREE": str(foreign),
            "GIT_COMMON_DIR": str(foreign / ".git"),
            "GIT_OBJECT_DIRECTORY": str(foreign / ".git/objects"),
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.worktree",
            "GIT_CONFIG_VALUE_0": str(foreign),
        },
    )
    candidate = StableSourceCandidate(path, selection_sha256=sha(path))
    assert candidate.native_execution["exit_status"] == 0
    assert candidate.payload()["status"] == "PRIVATE_NOT_KG_ACCEPTED"


def test_late_actual_native_head_change_survives_foreign_git_selectors(native_selection, tmp_path, monkeypatch):
    """A later real input revision cannot be hidden behind a preserved old Git directory."""
    root, path, selection = native_selection
    candidate = StableSourceCandidate(path, selection_sha256=sha(path))
    gitdir = Path(
        subprocess.check_output(  # noqa: S603
            ["git", "-C", str(root), "rev-parse", "--absolute-git-dir"],  # noqa: S607
            text=True,
        ).strip()
    )
    borrowed = tmp_path / "borrowed-old.git"
    shutil.copytree(gitdir, borrowed)
    subprocess.run(  # noqa: S603
        [  # noqa: S607
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture.invalid",
            "commit",
            "--allow-empty",
            "-qm",
            "changed private fixture head",
        ],
        check=True,
    )
    actual = stable_source_candidate._head(root)
    assert actual != selection["mim_revision"]
    _private_candidate_git_environment(monkeypatch, {"GIT_DIR": str(borrowed), "GIT_WORK_TREE": str(root)})
    assert stable_source_candidate._head(root) == actual
    with pytest.raises(ValueError, match="selected Git HEAD changed"):
        candidate.payload()
