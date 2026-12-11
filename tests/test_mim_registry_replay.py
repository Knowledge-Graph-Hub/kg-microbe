"""Guard the isolated registry rehearsal against a rewritten preparation record (#2200)."""

import copy
import hashlib
import io
import json
import subprocess
import tarfile
from types import SimpleNamespace

import pytest

from scripts.adhoc import replay_mim_registry_2196 as replay


@pytest.fixture
def isolated_consumer(tmp_path, monkeypatch):
    """Give candidate checks a private Git repository instead of changing this checkout."""
    root = tmp_path / "consumer"
    root.mkdir()
    (root / "tracked.py").write_text("original = True\n")
    (root / ".gitignore").write_text("ignored.py\nkg_microbe/ignored.py\n")
    for arguments in (
        ("init",),
        ("add", "."),
        ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture"),
    ):
        subprocess.run(["/usr/bin/git", *arguments], cwd=root, check=True, capture_output=True)  # noqa: S603
    monkeypatch.setattr(replay, "CODE", root)
    return root


@pytest.mark.parametrize("flag", ["assume-unchanged", "skip-worktree"])
def test_hidden_tracked_change_fails_before_preparation_copy(isolated_consumer, monkeypatch, flag):
    """A hidden Git index entry cannot make modified consumer code look committed."""
    subprocess.run(  # noqa: S603 - Fixed Git operation on an isolated test repository.
        ["/usr/bin/git", "update-index", "--" + flag, "tracked.py"], cwd=isolated_consumer, check=True
    )
    (isolated_consumer / "tracked.py").write_text("changed = True\n")
    copied = []
    monkeypatch.setattr(replay.shutil, "copyfile", lambda *args: copied.append(True))
    monkeypatch.setattr(replay.shutil, "copyfileobj", lambda *args: copied.append(True))
    with pytest.raises(RuntimeError, match="assume-unchanged or skip-worktree"):
        replay.prepare(SimpleNamespace())
    assert copied == []


@pytest.mark.parametrize("name", ["ignored.py", "kg_microbe/ignored.py"])
def test_ignored_importable_code_fails_before_preparation_copy(isolated_consumer, monkeypatch, name):
    """Ignore rules cannot hide an extra root module or package module from the source guard."""
    path = isolated_consumer / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("injected = True\n")
    copied = []
    monkeypatch.setattr(replay.shutil, "copyfile", lambda *args: copied.append(True))
    monkeypatch.setattr(replay.shutil, "copyfileobj", lambda *args: copied.append(True))
    with pytest.raises(ValueError, match="Uncommitted consumer code"):
        replay.prepare(SimpleNamespace())
    assert copied == []


@pytest.mark.parametrize("field,value", [("category", "biolink:OrganismTaxon"), ("provided_by", "infores:wrong")])
def test_native_archive_contract_rejects_changed_material_node(tmp_path, monkeypatch, field, value):
    """Retain native verification of material category and provider alongside independent counts."""
    from kg_microbe.transform_utils.mim_registry import mim_registry
    from kg_microbe.transform_utils.mim_registry.graph import RegistryGraph
    from kg_microbe.utils.graph_schema import canonical_header

    reviewed = SimpleNamespace(manifest_sha256="a" * 64, supported_rows=[], withheld_rows=[], disposition_rows=[])
    build = object.__new__(mim_registry.RegistryBuild)
    build.graph = RegistryGraph(reviewed, {"MIM:0000001": {"label": "material"}})
    build.receipt = {"source": "mim_registry"}
    node = dict(next(iter(build.graph.nodes.values())), **{field: value})
    node_header = canonical_header(node, True)
    edge_header = canonical_header([], False)
    payloads = {
        "manifest.json": json.dumps(
            {
                "provenance": {
                    "mim_registry": build.receipt,
                    "source_finalization": {"required": True, "diagnostic_opt_out": False},
                }
            }
        ).encode(),
        "mim-reviewed-registry_nodes.tsv": (
            "\t".join(node_header) + "\n" + "\t".join(node.get(key, "") for key in node_header) + "\n"
        ).encode(),
        "mim-reviewed-registry_edges.tsv": ("\t".join(edge_header) + "\n").encode(),
    }
    (tmp_path / "merged").mkdir()
    with tarfile.open(tmp_path / "merged/mim-reviewed-registry.tar.gz", "w:gz") as archive:
        for name, raw in payloads.items():
            member = tarfile.TarInfo(name)
            member.size = len(raw)
            archive.addfile(member, io.BytesIO(raw))
    monkeypatch.setattr(mim_registry, "RegistryBuild", lambda _: build)
    with pytest.raises(ValueError, match="Changed registry owner"):
        replay.native_archive_contract(tmp_path)


@pytest.mark.parametrize("fault", ["empty_commit", "short_commit", "wrong_commit", "config", "python", "schema"])
def test_archive_provenance_requires_exact_recorded_native_metadata(tmp_path, monkeypatch, fault):
    """A valid-looking prefix or changed configuration, runtime or schema cannot authenticate the archive."""
    (tmp_path / "merge.yaml").write_text("registry only\n")
    schema = {"version": "4.4.6", "digest": "a" * 64}
    before = {"native_short_commit": "123456789", "python": "3.11.5", "repository_schema": schema}
    monkeypatch.setattr(replay, "repository_schema", lambda: schema)
    provenance = {
        "commit": "123456789",
        "merge_config": {"name": "merge.yaml", "sha256": replay.digest(tmp_path / "merge.yaml")},
        "python": "3.11.5",
        "repository_schema": copy.deepcopy(schema),
    }
    replay.verify_archive_provenance(provenance, before, tmp_path)
    if fault.endswith("commit"):
        provenance["commit"] = {"empty_commit": "", "short_commit": "1234567", "wrong_commit": "987654321"}[fault]
    elif fault == "config":
        provenance["merge_config"]["sha256"] = "b" * 64
    elif fault == "python":
        provenance["python"] = "3.11.6"
    else:
        provenance["repository_schema"]["digest"] = "b" * 64
    with pytest.raises(ValueError, match="consumer|provenance"):
        replay.verify_archive_provenance(provenance, before, tmp_path)


def test_changed_authority_and_matching_prepared_digest_cannot_launch_native_build(tmp_path, monkeypatch):
    """Changing an authority and its writable receipt together must fail the fixed enrollment."""
    run = tmp_path / "registry-run"
    (run / "raw").mkdir(parents=True)
    original, changed = b"reviewed native authority", b"different native authority"
    original_sha = hashlib.sha256(original).hexdigest()
    changed_sha = hashlib.sha256(changed).hexdigest()
    monkeypatch.setattr(replay, "AUTHORITIES", {"micro.owl": original_sha})
    pin = {"source_archive": {"sha256": "a" * 64}, "manifest_sha256": "b" * 64, "files": {"rows.tsv": "c" * 64}}
    monkeypatch.setattr(replay, "check_pin", lambda: pin)
    monkeypatch.setattr(replay.platform, "python_version", lambda: "3.11.5")
    monkeypatch.setattr(replay.platform, "machine", lambda: "arm64")
    (run / "raw/micro.owl").write_bytes(changed)
    (run / "prepared.json").write_text(
        json.dumps(
            {
                "files": {
                    "raw/micro.owl": changed_sha,
                    "inputs/mim-source.tar.gz": "a" * 64,
                    "inputs/release/manifest.json": "b" * 64,
                    "inputs/release/rows.tsv": "c" * 64,
                }
            }
        )
    )
    reached_native = []
    monkeypatch.setattr(replay, "native_inputs", lambda _: reached_native.append(True))
    monkeypatch.setattr(replay.subprocess, "run", lambda *args, **kwargs: reached_native.append(True))
    with pytest.raises(ValueError, match="Prepared input roster differs from fixed reviewed inputs"):
        replay.run_native(SimpleNamespace(run=str(run)))
    assert reached_native == []
    assert not (run / "run-start.json").exists()
    assert not (run / "transformed").exists()
