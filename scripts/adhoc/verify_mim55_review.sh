#!/usr/bin/env bash
# Purpose: regression checks for PR #2188 review issues #2190 and #2191.
# Inputs: KGM_PYTHON and KGM_DATA for the exact retained rehearsal.
# Outputs: assertions on stdout; temporary command fixtures under data/validation.
# Mutates only this owned checkout's successor pin temporarily, restoring finally.
# Date: 2026-12-11.
set -euo pipefail
task_root=$(cd "$(dirname "$0")/../.." && pwd)
export PYTHONDONTWRITEBYTECODE=1
"${KGM_PYTHON:?Set the matching interpreter}" - "$task_root" "${KGM_DATA:?Set the retained data root}" <<'PY'
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

root, data = map(Path, sys.argv[1:])
helper = root / "scripts/adhoc/check_mim55_rehearsal.sh"
pin_path = root / "mappings/mim_reviewed_successor.json"
original = pin_path.read_bytes()
command = ["/bin/bash", str(helper), "check", str(data)]


def run_check():
    return subprocess.run(command, cwd=root, text=True, capture_output=True, check=False)


good = run_check()
assert good.returncode == 0, good.stderr
assert "EXACT_REHEARSAL_INPUTS_MATCH" in good.stdout
try:
    for kind in ("archive", "run", "unknown_field"):
        mutated = copy.deepcopy(json.loads(original))
        if kind == "archive":
            mutated["source_archive"]["sha256"] = "0" * 64
        elif kind == "run":
            mutated["validation_run_url"] = "https://github.com/CultureBotAI/MediaIngredientMech/actions/runs/1"
        else:
            mutated["unexpected"] = True
        pin_path.write_text(json.dumps(mutated))
        result = run_check()
        assert result.returncode != 0, kind
        assert "EXACT_REHEARSAL_INPUTS_MATCH" not in result.stdout, kind
        assert "pin" in result.stderr.lower(), result.stderr
finally:
    pin_path.write_bytes(original)
assert pin_path.read_bytes() == original
print("PASS: original complete pin accepted; archive/run/schema mutations refused")

readme = (root / "docs/reviews/mim-55f29309e-rehearsal/README.md").read_text()
blocks = re.findall(r"```bash\n(.*?)```", readme, flags=re.S)
assert len(blocks) == 2
scratch = root / "data/validation"
scratch.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix="mim55-review-", dir=scratch) as temporary:
    base = Path(temporary)
    for name, index in (("checksum", 0), ("preflight", 1), ("disk_download", 0), ("disk_replay", 1)):
        case = base / name
        bin_dir = case / "bin"
        bin_dir.mkdir(parents=True)
        available = "100" if name.startswith("disk_") else "20000000"
        stubs = {
            "df": "printf 'Filesystem blocks used available capacity mount\\nfixture 30000000 1 " + available + " 1%% .\\n'",
            "gh": "printf fixture",
            "curl": "exit 0",
            "shasum": "exit 47" if name == "checksum" else "exit 0",
            "unzip": "touch reached-extraction",
            "bash": "exit 47" if name == "preflight" else "exit 0",
            "consumer": "touch reached-consumer",
        }
        for executable, body in stubs.items():
            path = bin_dir / executable
            path.write_text("#!/bin/sh\n" + body + "\n")
            path.chmod(0o755)
        block = blocks[index].replace(
            "/path/to/matching/kgm/environment/bin/python", str(bin_dir / "consumer")
        )
        environment = {**os.environ, "PATH": str(bin_dir) + ":/usr/bin:/bin"}
        result = subprocess.run(["/bin/bash", "-c", block], cwd=case, env=environment,
                                text=True, capture_output=True, check=False)
        assert result.returncode != 0, name
        assert not (case / "reached-extraction").exists(), name
        assert not (case / "reached-consumer").exists(), name
        if name == "disk_download":
            assert not (case / "data").exists(), name
print("PASS: README checksum/preflight failures and both disk guards stop subsequent work")
PY
