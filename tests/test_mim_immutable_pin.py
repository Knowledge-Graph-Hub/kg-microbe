"""Verify immutable-export pin provenance offline with tiny immutable source fixtures."""

import csv
import hashlib
import io
import json
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import refresh_reviewed_mim as cli
from tests.test_mim_conservative_refresh import inputs as builder_inputs_fixture
from tests.test_mim_reviewed_release import bundle as release_bundle_fixture

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "resources/mim_commit_export.json"
inputs = builder_inputs_fixture
bundle = release_bundle_fixture


def _sha(data):
    """Hash fixed fixture bytes rather than reaching any external repository."""
    return hashlib.sha256(data).hexdigest()


def _write_pin(root, pin):
    """Write a test-owned pin under tmp_path."""
    path = root / cli.PIN_FILE
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(pin))


def _archive(path, pin, members, extra=None):
    """Assemble a bounded temporary tarball, optionally with one adversarial member."""
    prefix = "MediaIngredientMech-" + pin["source_commit"] + "/"
    with tarfile.open(path, "w:gz") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(prefix + name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        if extra is not None:
            for item in extra if isinstance(extra, list) else [extra]:
                archive.addfile(item)
    pin["source_archive"]["sha256"] = _sha(path.read_bytes())


@pytest.fixture
def export_fixture(tmp_path):
    """Provide source and artifact bytes, never actual scientific mapping approval."""
    data = {key: value.encode() for key, value in json.loads(FIXTURE.read_text()).items()}
    pin = cli.load_release_pin(REPO_ROOT)
    # The immutable source fixture predates the permanent-ID and withdrawal recipe.
    pin["export_recipe"]["id"] = "reviewed_sssom_v1"
    release = tmp_path / "release"
    release.mkdir()
    names = {
        "supported": "ingredient_mappings.sssom.tsv",
        "withheld": "withheld_mappings.sssom.tsv",
        "dispositions": "mapping-dispositions.tsv",
    }
    for key, name in names.items():
        (release / name).write_bytes(data[key])
    pin["files"] = {name: _sha(data[key]) for key, name in names.items()}
    pin["export_recipe"].update(lock_sha256=_sha(data["lock"]), workflow_sha256=_sha(data["workflow"]))
    manifest = {
        "files": pin["files"],
        "source_sssom": cli.SOURCE_SSSOM,
        "source_sha256": _sha(data["source_sssom"]),
        "review_sha256": _sha(data["review"]),
    }
    (release / "manifest.json").write_text(json.dumps(manifest))
    pin["manifest_sha256"] = _sha((release / "manifest.json").read_bytes())
    members = {
        cli.SOURCE_SSSOM: data["source_sssom"],
        cli.SOURCE_REVIEW: data["review"],
        "uv.lock": data["lock"],
        cli.SOURCE_WORKFLOW: data["workflow"],
    }
    archive = tmp_path / "source.tar.gz"
    _archive(archive, pin, members)
    _write_pin(tmp_path, pin)
    return pin, archive, release, members


def test_v2_checks_archived_source_and_manifest(export_fixture):
    """Verified archive members bind all artifact claims to the selected source."""
    pin, archive, release, members = export_fixture
    result = cli.validate_immutable_export(pin, archive, release)
    assert result["archive_members_sha256"] == {name: _sha(data) for name, data in members.items()}
    assert result["verification"] == "verified_archived_source_and_manifest_binding"


@pytest.mark.parametrize(
    "defect",
    [
        "",
        "wrong_review",
        "wrong_owner",
        "wrong_withdrawal",
        "missing_evidence",
        "repinned_supported",
        "repinned_position",
        "repinned_evidence_key",
        "repinned_proof",
    ],
)
def test_stable_recipe_selects_exact_science_and_owner_files(export_fixture, defect):
    """Acquire permanent-owner evidence only after the complete source and withdrawal pins agree."""
    pin, archive, release, members = export_fixture
    pin["export_recipe"]["id"] = cli.STABLE_RECIPE
    members[cli.STABLE_REVIEW] = members.pop(cli.SOURCE_REVIEW)
    owner = "data/ingredients/mapped/Fixture.yaml"
    members[owner] = b"mim_id: MIM:0000001\nlegacy_identifiers: [MIM:Fixture]\n"
    policy = "conf/sssom-release-withdrawals.json"
    evidence = "reports/sssom_release_20261203/withdrawal-evidence.json"
    manifest = json.loads((release / "manifest.json").read_bytes())
    kind = "mim-projected-sssom-withdrawals/v1"
    held = {
        "source_position": 2,
        "owner_record": "data/ingredients/mapped/Retired.yaml",
        "owner_record_sha256": "b" * 64,
        "row_sha256": "d" * 64,
        "reason": "Withdraw the reviewed fixture assertion.",
    }
    proof = dict(held, disposition="SUPPORTED" if defect == "repinned_proof" else "WITHHOLD")
    members[evidence] = json.dumps({"entries": {"2": proof}}).encode()
    entry = {
        **held,
        "from": "SUPPORTED",
        "to": "WITHHOLD",
        "evidence": {"path": evidence, "sha256": _sha(members[evidence]), "key": "2"},
    }
    members[policy] = json.dumps(
        {
            "kind": kind,
            "review": cli.STABLE_REVIEW,
            "review_sha256": manifest["review_sha256"],
            "source_sha256": manifest["source_sha256"],
            "entries": [entry],
        }
    ).encode()
    filename = "mapping-dispositions.tsv"
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter="\t", lineterminator="\n")
    writer.writerow(
        (
            "source_position",
            "subject_id",
            "predicate_id",
            "disposition",
            "owner_record",
            "owner_record_sha256",
            "row_sha256",
            "review_reason",
            "review_evidence",
            "evidence_key",
        )
    )
    writer.writerow(
        (
            1,
            "MIM:0000001",
            "skos:broadMatch",
            "SUPPORTED",
            owner,
            _sha(members[owner]),
            "a" * 64,
            "fixture",
            "source.json",
            "1",
        )
    )
    writer.writerow(
        (
            2,
            "MIM:0000002",
            "skos:exactMatch",
            "SUPPORTED" if defect == "repinned_supported" else "WITHHOLD",
            held["owner_record"],
            held["owner_record_sha256"],
            held["row_sha256"],
            held["reason"],
            evidence,
            "1" if defect == "repinned_evidence_key" else "2",
        )
    )
    data = output.getvalue().encode()
    (release / filename).write_bytes(data)
    pin["files"][filename] = _sha(data)
    manifest.update(
        files=pin["files"],
        withdrawals={
            "kind": kind,
            "positions": [1 if defect == "repinned_position" else 2],
            "scientific_approval_added": False,
            "manifest": policy,
            "manifest_sha256": _sha(members[policy]),
            "evidence": {evidence: _sha(members[evidence])},
        },
    )
    (release / "manifest.json").write_text(json.dumps(manifest))
    pin["manifest_sha256"] = _sha((release / "manifest.json").read_bytes())
    if defect == "wrong_review":
        members[cli.SOURCE_REVIEW] = members.pop(cli.STABLE_REVIEW)
    elif defect == "wrong_owner":
        members[owner] += b" "
    elif defect == "wrong_withdrawal":
        members[policy] += b" "
    elif defect == "missing_evidence":
        del members[evidence]
    _archive(archive, pin, members)
    owners = {}
    if defect:
        with pytest.raises(ValueError, match="withdrawal|disagrees with the export provenance"):
            cli.validate_immutable_export(pin, archive, release, owner_documents=owners)
        assert not owners
    else:
        receipt = cli.validate_immutable_export(pin, archive, release, owner_documents=owners)
        assert owners == {owner: members[owner]}
        assert receipt["verified_withdrawal_positions"] == [2]
        assert receipt["archive_members_sha256"] == {k: _sha(v) for k, v in members.items()}


def test_legacy_v1_pin_is_still_supported(tmp_path):
    """Do not silently force existing immutable release-tag consumers onto v2."""
    pin = {
        "schema_version": 1,
        "release_tag": "mim-sssom-2026-09-21",
        "release_url": cli.UPSTREAM + "/releases/tag/mim-sssom-2026-09-21",
        "source_commit": "484082707b2a175cffebad3cbf46f3b39f66ca3d",
        "manifest_sha256": "cf883804354b5d4e9796e7e952a023b240ff951ed95372fb212c7afd47c65dcd",
        "mode": "candidate_only",
    }
    _write_pin(tmp_path, pin)
    assert cli.load_release_pin(tmp_path) == pin


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", True),
        ("schema_version", 3),
        ("origin", "tag"),
        ("source_commit", "main"),
        ("mode", "production"),
        ("source_archive", {}),
        ("export_recipe", {}),
        ("files", {}),
        ("validation_run_url", "https://github.com/other/repo/actions/runs/1"),
        ("release_tag", "mim-sssom-2026-09-21"),
    ],
)
def test_v2_rejects_ambiguous_contract_fields(tmp_path, export_fixture, field, value):
    """Reject aliases, unknown fields, floating origins and hidden publication authority."""
    pin, _, _, _ = export_fixture
    pin[field] = value
    _write_pin(tmp_path, pin)
    with pytest.raises(ValueError):
        cli.load_release_pin(tmp_path)


@pytest.mark.parametrize(
    "section,field,value",
    [
        ("source_archive", "url", "https://codeload.github.com/CultureBotAI/MediaIngredientMech/tar.gz/main"),
        ("source_archive", "sha256", "f" * 63),
        ("source_archive", "unknown", True),
        ("export_recipe", "id", "execute_anything"),
        ("export_recipe", "python_version", 3.13),
        ("export_recipe", "lock_sha256", ""),
        ("export_recipe", "workflow_sha256", None),
        ("files", "ingredient_mappings.sssom.tsv", "A" * 64),
        ("files", "../escape.tsv", "f" * 64),
    ],
)
def test_v2_rejects_nested_contract_drift(tmp_path, export_fixture, section, field, value):
    """Require exactly recognized recipe fields, member names and canonical digests."""
    pin, _, _, _ = export_fixture
    pin[section][field] = value
    _write_pin(tmp_path, pin)
    with pytest.raises(ValueError):
        cli.load_release_pin(tmp_path)


def test_duplicate_pin_keys_are_not_silently_overwritten(tmp_path):
    """Reject misleading duplicate values before version dispatch."""
    path = tmp_path / cli.PIN_FILE
    path.parent.mkdir()
    path.write_text('{"schema_version": 1, "schema_version": 2}')
    with pytest.raises(ValueError, match="Duplicate"):
        cli.load_release_pin(tmp_path)


@pytest.mark.parametrize("member", [cli.SOURCE_SSSOM, cli.SOURCE_REVIEW, "uv.lock", cli.SOURCE_WORKFLOW])
def test_archive_content_cannot_be_rehashed_away(export_fixture, member):
    """A valid archive digest cannot substitute for matching source/review/recipe files."""
    pin, archive, release, members = export_fixture
    members[member] += b"tampered\n"
    _archive(archive, pin, members)
    with pytest.raises(ValueError, match="disagrees"):
        cli.validate_immutable_export(pin, archive, release)


@pytest.mark.parametrize(
    "name,kind",
    [
        ("../escape", tarfile.REGTYPE),
        ("/absolute", tarfile.REGTYPE),
        ("other-commit/file", tarfile.REGTYPE),
        ("same-root-link", tarfile.SYMTYPE),
        ("same-root-link", tarfile.LNKTYPE),
        ("same-root-device", tarfile.CHRTYPE),
        ("same-root-duplicate", tarfile.REGTYPE),
    ],
)
def test_archive_safety_fails_before_extraction(export_fixture, name, kind):
    """Do not admit traversal, alternate roots, links, special files or duplicate names."""
    pin, archive, release, members = export_fixture
    prefix = "MediaIngredientMech-" + pin["source_commit"] + "/"
    if name.startswith("same-root"):
        name = prefix + (cli.SOURCE_REVIEW if name.endswith("duplicate") else "link")
    extra = tarfile.TarInfo(name)
    extra.type = kind
    extra.linkname = "/outside"
    _archive(archive, pin, members, extra)
    with pytest.raises(ValueError, match="Unsafe"):
        cli.validate_immutable_export(pin, archive, release)


@pytest.mark.parametrize("target", ["archive", "manifest", "member", "missing_review", "wrong_source_path"])
def test_unpinned_or_incomplete_export_is_rejected(export_fixture, target):
    """Require the exact downloaded bytes and all selected archived provenance files."""
    pin, archive, release, members = export_fixture
    if target == "archive":
        pin["source_archive"]["sha256"] = "0" * 64
    elif target == "manifest":
        pin["manifest_sha256"] = "0" * 64
    elif target == "member":
        (release / "ingredient_mappings.sssom.tsv").write_text("changed")
    elif target == "missing_review":
        del members[cli.SOURCE_REVIEW]
        _archive(archive, pin, members)
    else:
        path = release / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["source_sssom"] = "different.tsv"
        path.write_text(json.dumps(manifest))
        pin["manifest_sha256"] = _sha(path.read_bytes())
    with pytest.raises(ValueError):
        cli.validate_immutable_export(pin, archive, release)


def test_archive_required_before_builder_or_output(tmp_path, export_fixture):
    """Missing provenance must fail before output publication or candidate construction."""
    _, _, release, _ = export_fixture
    with patch("scripts.mim_conservative_refresh.build_conservative_candidate") as builder:
        with pytest.raises(ValueError, match="--source-archive"):
            cli.build_candidate(
                repo_root=tmp_path,
                data_root=tmp_path / "data",
                release_directory=release,
                output_directory=tmp_path / "candidate",
            )
    builder.assert_not_called()
    assert not (tmp_path / "candidate").exists()


def test_verified_inputs_reach_atomic_builder(tmp_path, export_fixture):
    """The builder receives original hashes and the exact verified pin rather than unbound metadata."""
    pin, archive, release, _ = export_fixture
    with patch("scripts.mim_conservative_refresh.build_conservative_candidate", return_value="result") as builder:
        result = cli.build_candidate(
            repo_root=tmp_path,
            data_root=tmp_path / "data",
            release_directory=release,
            output_directory=tmp_path / "candidate",
            source_archive=archive,
        )
    assert result == "result"
    arguments = builder.call_args.kwargs
    assert arguments["upstream_provenance"]["pin"] == pin
    assert arguments["provenance_inputs"][archive] == pin["source_archive"]["sha256"]
    assert arguments["provenance_inputs"][tmp_path / cli.PIN_FILE] == _sha((tmp_path / cli.PIN_FILE).read_bytes())


def test_builder_retains_bound_provenance_in_atomic_report(inputs, tmp_path):
    """Successful construction preserves the pin snapshot and its verified file hash."""
    from scripts import mim_conservative_refresh as builder

    provenance_file = tmp_path / "verified-provenance.json"
    provenance_file.write_text('{"reviewed": true}')
    digest = _sha(provenance_file.read_bytes())
    proof = {"origin": "offline-test-fixture", "verification": "verified_archived_source_and_manifest_binding"}
    result = builder.build_conservative_candidate(
        **inputs, provenance_inputs={provenance_file: digest}, upstream_provenance=proof
    )
    assert result.report["upstream_provenance"] == proof
    assert result.report["input_sha256"][str(provenance_file)] == digest
    assert json.loads(result.report_path.read_text())["upstream_provenance"] == proof
    assert any("scientific review is not repeated" in item for item in result.report["limitations"])
    assert not any("Source/review hashes are publisher claims" in item for item in result.report["limitations"])


@pytest.mark.parametrize("during_build", [False, True])
def test_changed_provenance_never_publishes_candidate(inputs, tmp_path, monkeypatch, during_build):
    """A correct manifest cannot mask a changed pin/archive before or during construction."""
    from scripts import mim_conservative_refresh as builder

    provenance_file = tmp_path / "verified-provenance.json"
    provenance_file.write_text('{"reviewed": true}')
    digest = _sha(provenance_file.read_bytes())
    if during_build:
        validate = builder._validate_output

        def change_provenance(*args):
            """Simulate an external input change after output validation but before publication."""
            validate(*args)
            provenance_file.write_text("changed after validation")

        monkeypatch.setattr(builder, "_validate_output", change_provenance)
    else:
        provenance_file.write_text("changed before construction")
    with pytest.raises(ValueError, match="changed"):
        builder.build_conservative_candidate(
            **inputs, provenance_inputs={provenance_file: digest}, upstream_provenance={"origin": "test"}
        )
    assert not inputs["output_directory"].exists()


@pytest.mark.parametrize("target", ["archive", "manifest", "product", "release_directory"])
def test_provenance_inputs_cannot_be_symbolic_links(export_fixture, tmp_path, target):
    """Refuse link substitution even when the linked bytes have the expected hashes."""
    pin, archive, release, _ = export_fixture
    if target == "archive":
        linked = tmp_path / "linked.tar.gz"
        linked.symlink_to(archive)
        archive = linked
    elif target == "release_directory":
        linked = tmp_path / "linked-release"
        linked.symlink_to(release, target_is_directory=True)
        release = linked
    else:
        path = release / ("manifest.json" if target == "manifest" else "ingredient_mappings.sssom.tsv")
        real = path.with_suffix(".real")
        path.rename(real)
        path.symlink_to(real)
    with pytest.raises(ValueError, match="unsafe"):
        cli.validate_immutable_export(pin, archive, release)


def _metadata_entries(pin):
    """Describe the two actual reviewed upstream metadata links and their directory target."""
    prefix = "MediaIngredientMech-" + pin["source_commit"] + "/"
    directory = tarfile.TarInfo(prefix + ".claude/skills/")
    directory.type = tarfile.DIRTYPE
    links = []
    for name, target in ((".agents/skills", "../.claude/skills"), ("CLAUDE.md", "AGENTS.md")):
        info = tarfile.TarInfo(prefix + name)
        info.type = tarfile.SYMTYPE
        info.linkname = target
        links.append(info)
    return [directory, *links]


def test_reviewed_metadata_links_are_recorded_without_following_or_extracting(export_fixture, monkeypatch):
    """The current archive's exact two links do not become source authority or filesystem entries."""
    pin, archive, release, members = export_fixture
    members["AGENTS.md"] = b"Repository metadata, not execution instructions.\n"
    _archive(archive, pin, members, _metadata_entries(pin))
    extractfile = tarfile.TarFile.extractfile
    opened = []

    def read_regular_provenance(handle, member):
        """Permit reads only of the four consumed regular provenance members."""
        assert member.isfile()
        name = member.name.split("/", 1)[1]
        assert name in {cli.SOURCE_SSSOM, cli.SOURCE_REVIEW, "uv.lock", cli.SOURCE_WORKFLOW}
        opened.append(name)
        return extractfile(handle, member)

    def forbid_extraction(*args, **kwargs):
        """Any attempt to materialize the archive is a regression."""
        pytest.fail("Source verification must not extract archive members")

    monkeypatch.setattr(tarfile.TarFile, "extractfile", read_regular_provenance)
    monkeypatch.setattr(tarfile.TarFile, "extract", forbid_extraction)
    monkeypatch.setattr(tarfile.TarFile, "extractall", forbid_extraction)
    result = cli.validate_immutable_export(pin, archive, release)
    assert len(opened) == 4
    assert result["ignored_metadata_symlinks"] == [
        {"path": ".agents/skills", "target": "../.claude/skills", "resolved_target": ".claude/skills"},
        {"path": "CLAUDE.md", "target": "AGENTS.md", "resolved_target": "AGENTS.md"},
    ]
    assert not (archive.parent / ("MediaIngredientMech-" + pin["source_commit"])).exists()


@pytest.mark.parametrize(
    "defect",
    [
        "absolute",
        "escape",
        "different_target",
        "hardlink",
        "duplicate",
        "trailing_slash",
        "missing_target",
        "file_target",
    ],
)
def test_metadata_link_allowlist_cannot_hide_unsafe_members(export_fixture, defect):
    """Known names do not authorize changed links, aliases, missing targets or unsafe types."""
    pin, archive, release, members = export_fixture
    members["AGENTS.md"] = b"metadata\n"
    entries = _metadata_entries(pin)
    link = entries[1]
    if defect in {"absolute", "escape", "different_target"}:
        link.linkname = {"absolute": "/outside", "escape": "../../outside", "different_target": "../other"}[defect]
    elif defect == "hardlink":
        link.type = tarfile.LNKTYPE
    elif defect == "duplicate":
        entries.append(link)
    elif defect == "trailing_slash":
        link.name += "/"
    elif defect == "missing_target":
        entries.pop(0)
    else:
        entries[0].name = entries[0].name.rstrip("/")
        entries[0].type = tarfile.REGTYPE
    _archive(archive, pin, members, entries)
    with pytest.raises(ValueError, match="Unsafe"):
        cli.validate_immutable_export(pin, archive, release)


@pytest.mark.parametrize("ancestor_first", [False, True])
@pytest.mark.parametrize("ancestor_kind", ["metadata_link", "regular_file"])
def test_non_directory_ancestors_fail_in_either_archive_order(export_fixture, ancestor_first, ancestor_kind):
    """An allowed metadata link never authorizes descendants or an ambiguous source path."""
    pin, archive, release, members = export_fixture
    entries = _metadata_entries(pin)
    members["AGENTS.md"] = b"metadata\n"
    prefix = "MediaIngredientMech-" + pin["source_commit"] + "/"
    if ancestor_kind == "metadata_link":
        child = tarfile.TarInfo(prefix + ".agents/skills/child")
        entries = [*entries, child] if ancestor_first else [child, *entries]
    elif ancestor_first:
        members = {"mappings": b"not a directory", **members}
    else:
        members["mappings"] = b"not a directory"
    _archive(archive, pin, members, entries)
    with pytest.raises(ValueError, match="Unsafe non-directory ancestor"):
        cli.validate_immutable_export(pin, archive, release)


def test_consumed_member_cannot_be_a_link_even_to_reviewed_metadata(export_fixture):
    """The metadata exception never permits a linked source, review, workflow or lock."""
    pin, archive, release, members = export_fixture
    del members[cli.SOURCE_REVIEW]
    info = tarfile.TarInfo("MediaIngredientMech-" + pin["source_commit"] + "/" + cli.SOURCE_REVIEW)
    info.type = tarfile.SYMTYPE
    info.linkname = "AGENTS.md"
    _archive(archive, pin, members, info)
    with pytest.raises(ValueError, match="Unsafe"):
        cli.validate_immutable_export(pin, archive, release)
