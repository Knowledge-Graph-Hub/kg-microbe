"""Guard the isolated registry rehearsal against a rewritten preparation record (#2200)."""

import hashlib
import json
from types import SimpleNamespace

import pytest

from scripts.adhoc import replay_mim_registry_2196 as replay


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
