"""Exercise the reviewed MIM download verifier, including genuine opt-in owner and native source inputs."""

import csv
import io
import os
import shutil
import subprocess
import tarfile
from collections import Counter
from pathlib import Path

import pytest
import yaml

from kg_microbe.transform_utils.mim_registry import download_pair as pair


def tar_bytes(members):
    """Create small local tar fixtures with exact member names and bytes."""
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as stream:
        for name, raw in members:
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            stream.addfile(info, io.BytesIO(raw))
    return output.getvalue()


@pytest.mark.parametrize("change", ["duplicate", "unexpected", "absent", "digest"])
def test_public_download_requires_independent_digest_and_exact_tar_members(tmp_path, change):
    """Refuse a changed digest or a missing, added or duplicated physical member."""
    original = [("manifest.json", b"edition"), ("nodes.tsv", b"declarations")]
    modified = {
        "duplicate": original + original[:1],
        "unexpected": original + [("other", b"extra")],
        "absent": original[:1],
        "digest": original,
    }[change]
    raw = tar_bytes(modified)
    path = tmp_path / "public.tar.gz"
    path.write_bytes(raw)
    selected = "0" * 64 if change == "digest" else pair.content_sha256(raw)
    with pytest.raises(ValueError, match="Different MIM (archive members|download SHA-256)"):
        pair.archive_members(path, selected, dict(original).keys())


def test_alias_path_refuses_even_for_the_same_public_archive(tmp_path):
    """Require an original regular path for each selected external input."""
    raw = tar_bytes([("manifest.json", b"known")])
    physical = tmp_path / "original"
    physical.write_bytes(raw)
    link = tmp_path / "alias"
    link.symlink_to(physical)
    with pytest.raises(ValueError, match="Aliased MIM download"):
        pair.archive_members(link, pair.content_sha256(raw), {"manifest.json"})


def test_literal_quotes_are_retained_and_duplicate_mints_refuse():
    """Respect the original physical TSV dialect and retain unique owner keys."""
    data = b'id\tname\na\t"quoted"\n'
    assert tuple(pair.native_rows(data, ["id", "name"]))[0]["name"] == '"quoted"'
    with pytest.raises(ValueError, match="Duplicate"):
        pair.index_rows(pair.native_rows(data + b"a\tsecond\n", ["id", "name"]), "id")


def test_rejected_and_terminal_identity_remain_in_registry_only():
    """Retain rejected and retired resolver records outside the active declaration table."""
    identifier = "MIM:0000001"
    owner = {
        "path": "data/ingredients/unmapped/retained.yaml",
        "sha256": "a" * 64,
        "label": "retained source label",
        "mapping_status": "REJECTED",
        "source_ingredient_type": "UNDEFINED_MIXTURE",
        "ingredient_node": False,
    }
    row, node = pair.owner_rows(identifier, ("active", ""), owner, Counter())
    assert node is None and row["ingredient_node"] == "false" and row["mapping_status"] == "REJECTED"
    with pytest.raises(ValueError, match="Different native node admission"):
        pair.owner_rows(identifier, ("active", ""), {**owner, "ingredient_node": True}, Counter())
    terminal, node = pair.owner_rows(identifier, ("merged", "MIM:0000002"), None, Counter())
    assert node is None and terminal["registry_status"] == "merged" and terminal["replaced_by"] == "MIM:0000002"


def test_native_ledger_bytes_and_authority_are_independent_inputs():
    """Require the archived and independently captured ledger to agree on its bytes."""
    original = {
        pair.MINT: (
            b"mim_id\tlabel_at_minting\tminted_on\tstatus\treplaced_by\nMIM:0000001\tone\t2026-11-08\tactive\t\n"
        ),
        pair.LIFECYCLE: b"mim_id\tstatus\treplaced_by\tchanged_at\treason\n",
    }
    authority = {name: pair.content_sha256(raw) for name, raw in original.items()}
    manifest = {"registry_sha256": authority[pair.MINT], "lifecycle_sha256": authority[pair.LIFECYCLE]}
    assert pair.native_states(original, authority, manifest) == {"MIM:0000001": ("active", "")}
    changed = {**original, pair.MINT: original[pair.MINT].replace(b"one", b"two")}
    with pytest.raises(ValueError, match="Different MIM identity ledger"):
        pair.native_states(changed, authority, manifest)


def encoded(fields, rows):
    """Encode the native quote-free KGX and registry tables."""
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fields, delimiter="\t", quoting=csv.QUOTE_NONE, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode()


@pytest.mark.parametrize(
    "substitution", ["none", "hash", "material", "support", "label", "missing", "extra", "role", "rejected_node"]
)
def test_public_identity_members_reconcile_with_the_complete_native_roster(substitution):
    """Check every admitted source label, record hash, type, decision count and material node."""
    identifier, rejected = "MIM:0000001", "MIM:0000002"
    states = {identifier: ("active", ""), rejected: ("active", "")}
    owner = {
        "path": "data/ingredients/unmapped/one.yaml",
        "sha256": "f" * 64,
        "label": "source name",
        "mapping_status": "UNMAPPED",
        "source_ingredient_type": "UNDEFINED_MIXTURE",
        "ingredient_node": True,
    }
    owners = {identifier: owner, rejected: {**owner, "mapping_status": "REJECTED", "ingredient_node": False}}
    counts = Counter({(identifier, "WITHHOLD"): 1})
    row, node = pair.owner_rows(identifier, states[identifier], owner, counts)
    other, _ = pair.owner_rows(rejected, states[rejected], owners[rejected], counts)
    nodes = [node]
    if substitution == "hash":
        row["owner_sha256"] = "0" * 64
    elif substitution == "material":
        row["ingredient_type"] = node["ingredient_type"] = "SINGLE_INGREDIENT"
    elif substitution == "support":
        row["supported_sssom_rows"], row["withheld_sssom_rows"] = "1", "0"
    elif substitution == "label":
        node["name"] = "other material"
    elif substitution == "role":
        node["ingredient_inventory_categories"] = "BIOCHEMICAL_REACTION_SUBSTRATE"
    elif substitution == "missing":
        nodes.clear()
    elif substitution in {"extra", "rejected_node"}:
        nodes.append({**node, "id": rejected if substitution == "rejected_node" else "MIM:0000003"})
    members = {
        pair.IDENTITIES: encoded(pair.IDENTITY_FIELDS, [row, other]),
        pair.NODES: encoded(pair.NODE_FIELDS, nodes),
    }
    if substitution == "none":
        assert pair.verify_owner_rosters(members, states, owners, counts) == 1
    else:
        with pytest.raises(ValueError, match="Different"):
            pair.verify_owner_rosters(members, states, owners, counts)


def test_physical_estradiol_canary_from_original_git_and_both_downloads():
    """Exercise a registered owner without a mapping assertion when authentic external inputs are selected."""
    if not os.environ.get("KGM_MIM_PAIR_CANARY_DIR") or not os.environ.get("KGM_MIM_PAIR_SOURCE_GIT"):
        pytest.skip("requires the selected MIM pair and native source Git object")
    directory = Path(os.environ["KGM_MIM_PAIR_CANARY_DIR"])
    source = Path(os.environ["KGM_MIM_PAIR_SOURCE_GIT"])
    inner, _ = pair.archive_members(directory / pair.INNER, pair.SSSOM_SHA256, pair.SSSOM_MEMBERS)
    _, files = pair.archive_members(
        directory / "mim-registered-owner-kgx.tar.gz", pair.COMPANION_SHA256, pair.COMPANION_MEMBERS
    )
    assert files[pair.INNER] == inner
    identifier = "MIM:0002957"
    identities = pair.index_rows(pair.native_rows(files[pair.IDENTITIES], pair.IDENTITY_FIELDS), "mim_id")
    nodes = pair.index_rows(pair.native_rows(files[pair.NODES], pair.NODE_FIELDS), "id")
    record = identities[identifier]["source_record"]
    git = shutil.which("git")
    assert git is not None
    raw = subprocess.check_output(  # noqa: S603 - name is sourced by the checksum-pinned original archive
        [git, "--no-replace-objects", "-C", str(source), "show", f"{pair.SOURCE_COMMIT}:{record}"]
    )
    original = yaml.safe_load(raw)
    assert original["mim_id"] == identifier
    status = original["mapping_status"]
    owner = {
        "path": record,
        "sha256": pair.content_sha256(raw),
        "label": original["preferred_term"],
        "mapping_status": status,
        "source_ingredient_type": original.get("ingredient_type") or "",
        "inventory_categories": original.get("inventory_categories", []),
        "ingredient_node": status != "REJECTED",
    }
    row, node = pair.owner_rows(identifier, ("active", ""), owner, Counter())
    assert row == identities[identifier] and node == nodes[identifier]
