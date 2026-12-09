"""Regress the private stock rehearsal when its physical predecessor has a sparse mappings tree."""

import hashlib
import shutil
import subprocess

import pytest

from scripts.adhoc.stage_nested_stock_successor import hydrate_mappings, stage


def test_preserves_selected_bytes_and_hydrates_missing_policies(tmp_path):
    """Read Git blobs only for missing files, and require the independent predecessor hashes even on retry."""
    target = tmp_path / "candidate"
    source = tmp_path / "predecessor"
    target.mkdir()
    git = shutil.which("git")
    assert git
    subprocess.run([git, "init", "-q", target], check=True)  # noqa: S603
    (target / "mappings").mkdir()
    product = target / "mappings/selected.tsv"
    policy = target / "mappings/policy.json"
    product.write_bytes(b"tracked baseline")
    policy.write_bytes(b'{"scope":"historical"}')
    subprocess.run([git, "-C", target, "add", "mappings"], check=True)  # noqa: S603
    subprocess.run(  # noqa: S603 - isolated local fixture commit
        [
            git,
            "-C",
            target,
            "-c",
            "user.name=fixture",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "base",
        ],
        check=True,
    )
    product.write_bytes(b"physical selected product")
    marker = {
        "consumed_inputs": {
            role: {
                "path": str(source / "mappings" / member.name),
                "sha256": hashlib.sha256(member.read_bytes()).hexdigest(),
            }
            for role, member in (("material_scope_supported", product), ("material_scope_unified", policy))
        }
    }
    policy.unlink()
    hydrate_mappings(target, marker)
    assert policy.read_bytes() == b'{"scope":"historical"}'
    assert product.read_bytes() == b"physical selected product"
    product.write_bytes(b"different physical product")
    with pytest.raises(ValueError, match="staged mapping differs"):
        hydrate_mappings(target, marker)


def test_nested_directory_refused_before_clone_or_hydration(tmp_path):
    """A non-checkout below a real Git root must never inherit its ancestor's revision."""
    git = shutil.which("git")
    assert git
    subprocess.run([git, "init", "-q", tmp_path], check=True)  # noqa: S603
    nested = tmp_path / "child"
    nested.mkdir()
    with pytest.raises(ValueError, match="root of the candidate"):
        hydrate_mappings(nested, {})
    with pytest.raises(ValueError, match="root of the candidate"):
        stage(tmp_path / "missing-predecessor", nested, stock=241)
    assert list(nested.iterdir()) == []
