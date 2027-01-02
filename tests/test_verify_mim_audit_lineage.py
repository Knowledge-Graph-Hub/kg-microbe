"""Exercise the frozen #2230 diagnostic offline, 2027-01-02."""

import json
import subprocess
import sys

import pytest

from scripts.adhoc import verify_mim_audit_lineage as audit


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    """Make two generation-bound reports that share a provider identifier."""

    def put(name, data):
        """Persist bytes or JSON for the synthetic receipt."""
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        (tmp_path / name).write_bytes(raw)
        return audit.sha(raw)

    def pin(name, value):
        """Replace one historical anchor with the fixture equivalent."""
        monkeypatch.setattr(audit, name, value)

    def objects(repo, *args):
        """Stand in for the exact object reads, including the recorded producer."""
        if args[:2] == ("cat-file", "-t"):
            return {
                audit.NORMALIZER: b"blob",
                audit.BUILDER: b"blob",
                audit.MATERIALS: b"tree",
                audit.OLD_TREE: b"tree",
            }[args[2]]
        return {
            ("rev-parse", audit.PRODUCER + ":scripts/build_unified_ingredient_mapping.py"): audit.BUILDER.encode(),
            ("rev-parse", audit.PRODUCER + ":plugins/ingredient_name_normalizer.py"): audit.NORMALIZER.encode(),
            ("rev-parse", audit.EXPORT + ":data/ingredients"): audit.MATERIALS.encode(),
            ("cat-file", "blob", audit.EXPORT + ":UNIFIED_INGREDIENT_MAPPING.tsv"): table,
            ("cat-file", "commit", audit.EXPORT): b"ab31b0175e ca1406d9fa",
            ("cat-file", "blob", audit.HISTORICAL + ":" + audit.gaps.CATALOG_PATH): b"historical",
            ("rev-parse", audit.HISTORICAL + ":" + audit.gaps.NORMALIZED_PATH): audit.OLD_TREE.encode(),
        }[args]

    table = b"ingredient\tmediadive.solution:7\n"
    pin("TABLE", put("table", table))
    pin("OLD_CATALOG", audit.sha(b"historical"))
    pin("git", objects)
    monkeypatch.setattr(audit.gaps, "catalog", lambda repo: None)
    raw = {name: put(name, {"7": name}) for name in audit.ROLES}
    api = {name: put(name, {"7": name}) for name in audit.gaps.API}
    monkeypatch.setattr(audit.gaps, "RAW", raw)
    monkeypatch.setattr(audit.gaps, "API", api)
    entries = {role: {"sha256": raw[name]} for name, role in audit.ROLES.items()}
    native = {"inputs": entries, "recipe_identity": {"inputs": entries}}
    members = {name: {"sha256": put(name, table), "bytes": len(table)} for name in ("nodes.tsv", "edges.tsv")}
    marker = dict(
        source="mediadive",
        producer_code={"fingerprint": "producer"},
        members=members,
        producer_native_inputs=native,
        consumed_inputs=entries,
    )
    source = dict(
        archive_input_participation="finalized_source_only",
        production_ready=False,
        kgm_producer_fingerprint="producer",
        source_finalization_sha256=put("source_finalization.json", marker),
        source_fingerprint_sha256=put("source_fingerprint.json", {}),
        source_members=members,
        original_input_sha256={key: value["sha256"] for key, value in entries.items()},
    )
    pin("SOURCE", put("source", source))
    outputs = {name: put(name, table) for name in ("keys.tsv", "observations.jsonl")}
    legacy = dict(
        pilot=None,
        input_sha256={"historical_review": audit.TABLE, "mediadive": members["edges.tsv"]["sha256"]},
        output_sha256=outputs,
    )
    pin("LEGACY", put("summary.json", legacy))
    metadata = dict(
        pilot=False,
        kgm=raw,
        cm=api,
        culturemech_commit=audit.gaps.COMMIT,
        catalog=audit.gaps.CATALOG_HASH,
        tree=audit.gaps.TREE,
    )
    receipt = dict(**metadata, sha256=put("gaps", dict(**metadata, rows=[])))
    pin("GAPS", put("receipt", receipt))
    args = ["diagnostic"]
    for flag in ("mim", "producer", "culturemech", "legacy", "transformed", "generation", "capture"):
        args.extend(["--" + flag, str(tmp_path)])
    for name in ("receipt", "source", "gaps", "table"):
        args.extend(["--" + name, str(tmp_path / name)])
    monkeypatch.setattr(sys, "argv", args)
    return tmp_path, put


def test_distinct_catalogs_block_join(evidence, capsys):
    """The fully authenticated pair is still incompatible."""
    assert audit.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == "blocked_catalog_mismatch"
    assert result["historical_culturemech"] != result["gap_culturemech"]
    assert (
        result["assignment_authorized"] is result["cross_audit_lineage_verified"] is result["production_ready"] is False
    )


@pytest.mark.parametrize(
    "name",
    [
        "source",
        "source_finalization.json",
        "source_fingerprint.json",
        "edges.tsv",
        "nodes.tsv",
        "table",
        "summary.json",
        "keys.tsv",
        "observations.jsonl",
        "receipt",
        "gaps",
        *audit.ROLES,
        *audit.gaps.API,
    ],
)
def test_same_literal_different_bytes(evidence, name, capsys):
    """Substitution anywhere along the chain invalidates the evidence."""
    path = evidence[0] / name
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(SystemExit) as exc:
        audit.main()
    streams = capsys.readouterr()
    assert exc.value.code == 2 and not streams.out and "Unexpected digest" in streams.err


@pytest.mark.parametrize("where", ["native", "recipe", "finalizer", "edge", "catalog"])
def test_mixed_reports(evidence, where, monkeypatch, capsys):
    """Even independently pinned documents must agree on their shared inputs."""
    folder, put = evidence

    def read(name):
        """Read a synthetic document."""
        return json.loads((folder / name).read_bytes())

    if where == "catalog":
        report = dict(read("gaps"), culturemech_commit=audit.HISTORICAL)
        receipt = dict(read("receipt"), culturemech_commit=audit.HISTORICAL, sha256=put("gaps", report))
        monkeypatch.setattr(audit, "GAPS", put("receipt", receipt))
    elif where == "edge":
        summary = read("summary.json")
        summary["input_sha256"]["mediadive"] = "other"
        monkeypatch.setattr(audit, "LEGACY", put("summary.json", summary))
    else:
        marker = read("source_finalization.json")
        native = marker["producer_native_inputs"]
        stage = {
            "native": native["inputs"],
            "recipe": native["recipe_identity"]["inputs"],
            "finalizer": marker["consumed_inputs"],
        }[where]
        stage["mediadive_solutions"]["sha256"] = "other"
        source = dict(read("source"), source_finalization_sha256=put("source_finalization.json", marker))
        monkeypatch.setattr(audit, "SOURCE", put("source", source))
    with pytest.raises(SystemExit) as exc:
        audit.main()
    streams = capsys.readouterr()
    expected = {"catalog": "Unexpected gap catalog", "edge": "Unrelated edge generation"}.get(
        where, "Transform input mismatch"
    )
    assert exc.value.code == 2 and not streams.out and expected in streams.err


def test_git_object_binding(tmp_path, monkeypatch):
    """Exercise the actual reader in a disposable offline object database."""
    for name in (
        "GIT_DIR",
        "GIT_INDEX_FILE",
        "GIT_WORK_TREE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    ):
        monkeypatch.delenv(name, raising=False)
    audit.git(tmp_path, "init", "--quiet", "--template=")
    (tmp_path / "sample").write_bytes(b"fixture")
    audit.git(tmp_path, "add", "--", "sample")
    tree = audit.git(tmp_path, "write-tree").decode().strip()
    blob = audit.git(tmp_path, "hash-object", "sample").decode().strip()
    audit.require_object(tmp_path, tree, "sample", blob, "blob")
    with pytest.raises(ValueError, match="Unexpected object"):
        audit.require_object(tmp_path, tree, "sample", tree, "blob")
    with pytest.raises(ValueError, match="Unexpected type"):
        audit.require_object(tmp_path, tree, "sample", blob, "tree")
    (tmp_path / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    with pytest.raises(subprocess.CalledProcessError):
        audit.require_object(tmp_path, tree, "sample", blob, "blob")


@pytest.mark.parametrize("missing", [audit.NORMALIZER, audit.BUILDER, audit.MATERIALS, audit.OLD_TREE])
def test_missing_object(evidence, monkeypatch, capsys, missing):
    """A tree entry alone cannot prove that its target is present."""
    original = audit.git

    def absent(repo, *args):
        """Simulate a missing target in a partial checkout."""
        if args == ("cat-file", "-t", missing):
            raise subprocess.CalledProcessError(128, "git")
        return original(repo, *args)

    monkeypatch.setattr(audit, "git", absent)
    with pytest.raises(SystemExit) as exc:
        audit.main()
    assert exc.value.code == 2 and not capsys.readouterr().out


def test_same_catalog_requires_new_evidence(evidence, monkeypatch, capsys):
    """Do not report a verified mismatch if the same catalog is selected."""
    folder, put = evidence
    monkeypatch.setattr(audit.gaps, "COMMIT", audit.HISTORICAL)
    monkeypatch.setattr(audit.gaps, "CATALOG_HASH", audit.OLD_CATALOG)
    monkeypatch.setattr(audit.gaps, "TREE", audit.OLD_TREE)
    metadata = dict(culturemech_commit=audit.HISTORICAL, catalog=audit.OLD_CATALOG, tree=audit.OLD_TREE)
    gap = dict(json.loads((folder / "gaps").read_bytes()), **metadata)
    receipt = dict(json.loads((folder / "receipt").read_bytes()), **metadata, sha256=put("gaps", gap))
    monkeypatch.setattr(audit, "GAPS", put("receipt", receipt))
    with pytest.raises(SystemExit) as exc:
        audit.main()
    streams = capsys.readouterr()
    assert exc.value.code == 2 and not streams.out and "Reassess catalog evidence" in streams.err
