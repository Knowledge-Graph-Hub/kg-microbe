#!/usr/bin/env bash
# Purpose: verify #2189 against frozen #2188 using one native changed-code replay.
# Inputs: package, source archive, authority data, frozen output, unused output.
# Outputs: native candidate, durable pin backup, portable comparison receipt.
# Date: 2026-12-11. Use only an owned idle checkout; restores the opt-in pin.
set -euo pipefail
task_root=$(cd "$(dirname "$0")/../.." && pwd)
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$task_root"
"${KGM_PYTHON:?Set the exact retained interpreter}" - "$task_root" "$@" <<'PY'
import gzip
import hashlib
import itertools
import json
import shutil
import subprocess
import sys
from pathlib import Path

from scripts import mim_conservative_refresh
from scripts.mapping_provenance import reproducibility_context

if len(sys.argv) != 7:
    raise SystemExit("Usage: replay_mim2189.sh PACKAGE SOURCE_ARCHIVE DATA FROZEN_OUTPUT NEW_OUTPUT")
root, package, archive, data, previous, output = map(lambda arg: Path(arg).resolve(), sys.argv[1:])
frozen = "1926346162a41301be4ea950f49dafa46f0fc219"
packet = "docs/reviews/mim-55f29309e-rehearsal/"


def git_bytes(relative):
    return subprocess.check_output(["git", "show", frozen + ":" + relative], cwd=root)


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


for arguments in (["diff", "--quiet"], ["diff", "--cached", "--quiet"]):
    subprocess.run(["git", *arguments], cwd=root, check=True)
require(not output.exists(), "Replay output already exists")
require(shutil.disk_usage(root).free >= 15 * 1024**3, "Less than 15 GiB free")
output_parent = output.parent
while not output_parent.exists():
    output_parent = output_parent.parent
require(shutil.disk_usage(output_parent).free >= 15 * 1024**3, "Less than 15 GiB free on output filesystem")
old = json.loads(git_bytes(packet + "original-result.json"))
for name, key in (("candidate.sssom.tsv.gz", "candidate_sha256"), ("quarantine.sssom.tsv.gz", "quarantine_sha256")):
    require(digest(previous / name) == old[key], "Frozen preflight output bytes differ: " + name)
old_context = json.loads(git_bytes(packet + "consumer-context.json"))
inputs = json.loads(git_bytes(packet + "scientific-inputs.json"))
context = reproducibility_context(root)
require(context["environment"] == old_context["environment"], "Environment changed")
old_code, new_code = old_context["code_and_config_sha256"], context["code_and_config_sha256"]
require(set(old_code) == set(new_code), "Consumer file set changed")
changed = [name for name in old_code if old_code[name] != new_code[name]]
exporter = "scripts/mim_conservative_refresh.py"
require(changed == [exporter], "Expected only the repaired exporter to change")
for name, expected in inputs.items():
    path = data / name[5:] if name.startswith("data/") else root / name
    require(digest(path) == expected, "Scientific input changed: " + name)
defaults = {
    "mappings/mim_reviewed_release.json": old["default_pin_sha256"],
    "mappings/ingredient_mappings.sssom.tsv": old["canonical_supported_sha256"],
}
for name, expected in defaults.items():
    require(digest(root / name) == expected, "Production input changed: " + name)
require(digest(archive) == old["pin"]["source_archive"]["sha256"], "Source archive changed")
replay_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
pin_path = root / "mappings/mim_reviewed_successor.json"
original_pin = pin_path.read_bytes()
pin = git_bytes("mappings/mim_reviewed_successor.json")
require(json.loads(pin) == old["pin"], "Frozen pin differs from original evidence")
output.parent.mkdir(parents=True, exist_ok=True)
backup = output.with_name(output.name + ".successor-pin-before.json")
with backup.open("xb") as stream:
    stream.write(original_pin)
try:
    pin_path.write_bytes(pin)
    subprocess.run([
        sys.executable, "-m", "scripts.refresh_reviewed_mim",
        "--release-pin", "mappings/mim_reviewed_successor.json",
        "--release-directory", str(package), "--source-archive", str(archive),
        "--data-root", str(data), "--output-directory", str(output),
    ], cwd=root, check=True)
finally:
    pin_path.write_bytes(original_pin)
require(pin_path.read_bytes() == backup.read_bytes(), "Successor pin was not restored")
for name, expected in defaults.items():
    require(digest(root / name) == expected, "Production input changed during replay: " + name)
report = json.loads((output / "report.json").read_text())
require(report["status"] == old["status"], "Native status changed")
require(report["counts"] == old["counts"], "Native counts changed")
require(report["upstream_provenance"]["pin"] == old["pin"], "Native replay pin changed")
require(report["reproducibility_context"] == context, "Native context differs from preflight")
for name, expected in inputs.items():
    suffix = name[5:] if name.startswith("data/") else name
    matches = [value for path, value in report["input_sha256"].items() if path.endswith("/" + suffix)]
    require(matches == [expected], "Native scientific input changed: " + name)
outputs = {}
for name, key in (("candidate.sssom.tsv.gz", "candidate_sha256"), ("quarantine.sssom.tsv.gz", "quarantine_sha256")):
    require(digest(previous / name) == old[key], "Frozen output bytes differ: " + name)
    actual_hash = digest(output / name)
    require(actual_hash == report[key], "Native output hash differs: " + name)
    differences = 0
    with gzip.open(previous / name, "rb") as before, gzip.open(output / name, "rb") as after:
        for left, right in itertools.zip_longest(before, after):
            if left == right:
                continue
            require(left == ("# mapping_tool_version: sha256:" + old_code[exporter] + "\n").encode(), "Unexpected frozen output difference")
            require(right == ("# mapping_tool_version: sha256:" + new_code[exporter] + "\n").encode(), "Unexpected replay output difference")
            differences += 1
    require(differences == 1, "Expected exactly the exporter-version header to change")
    outputs[name] = {"previous_sha256": old[key], "sha256": actual_hash,
                     "only_difference": "mapping_tool_version metadata", "all_mapping_rows_identical": True}
receipt = {"schema_version": 1, "issue": 2189, "frozen_reference_commit": frozen,
           "replay_start_commit": replay_commit, "native_status": report["status"],
           "previous_context_sha256": old_context["sha256"], "context_sha256": context["sha256"],
           "changed_consumer_file": exporter, "previous_exporter_sha256": old_code[exporter],
           "exporter_sha256": new_code[exporter], "scientific_inputs_verified": len(inputs),
           "counts": report["counts"], "outputs": outputs, "production_authorized": False}
with (output / "changed-code-comparison.json").open("x") as stream:
    json.dump(receipt, stream, indent=2, sort_keys=True)
    stream.write("\n")
print(json.dumps(receipt, indent=2, sort_keys=True))
PY
