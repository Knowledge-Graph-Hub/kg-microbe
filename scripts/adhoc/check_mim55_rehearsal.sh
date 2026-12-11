#!/usr/bin/env bash
# Purpose: retain portable rehearsal evidence and check exact consumer inputs.
# Inputs: native report/input list (snapshot), data root (check), report (compare).
# Outputs: public hash/count evidence or a read-only preflight JSON on stdout.
# Serves the MIM 55f29309e rehearsal follow-up to KGM #1980; 2026-12-11.
set -euo pipefail
task_root=$(cd "$(dirname "$0")/../.." && pwd)
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$task_root"
"${KGM_PYTHON:-python}" - "$task_root" "$@" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
mode = sys.argv[2] if len(sys.argv) > 2 else ""
evidence = root / "docs/reviews/mim-55f29309e-rehearsal"


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


if mode == "snapshot" and len(sys.argv) == 5:
    original = json.loads(Path(sys.argv[3]).read_text())
    from scripts.refresh_reviewed_mim import ONTOLOGY_INPUTS, REPO_INPUTS

    by_name = dict(line.split("\t")[::-1] for line in Path(sys.argv[4]).read_text().splitlines())
    paths = ["data/" + name for name in ONTOLOGY_INPUTS]
    paths += [name for _, name in REPO_INPUTS]
    paths += ["mappings/kgmicrobe_unified_entity_mappings.sssom.tsv.gz"]
    if len(by_name) != 13 or set(by_name) != {Path(name).name for name in paths}:
        raise SystemExit("Expected exactly the 13 recorded scientific inputs")
    inputs = {name: by_name[Path(name).name] for name in paths}
    # Join the portable list to the actual native report, not only the README.
    for name, expected in inputs.items():
        suffix = name[5:] if name.startswith("data/") else name
        matches = [value for path, value in original["input_sha256"].items() if path.endswith("/" + suffix)]
        if matches != [expected]:
            raise SystemExit("Original report/input list disagree: " + name)
    summary = {
        "schema_version": 1,
        "consumer_base_commit": "a91475679b95cfaf73927b28279b761a078320b8",
        "status": original["status"],
        "counts": original["counts"],
        "candidate_sha256": original["candidate_sha256"],
        "quarantine_sha256": original["quarantine_sha256"],
        "context_sha256": original["reproducibility_context"]["sha256"],
        "pin": original["upstream_provenance"]["pin"],
        "production_authorized": False,
        "default_pin_sha256": "8c66be0b68dcb773a908b17de56ff34b6270dc9eebf114e759552b07c3907cd5",
        "canonical_supported_sha256": "7e68fea7fd788928f29c7671156198af101baaa3b3051f19bab78a5479d2a940",
    }
    evidence.mkdir(parents=True, exist_ok=True)
    for name, value in (("original-result.json", summary), ("consumer-context.json", original["reproducibility_context"]), ("scientific-inputs.json", inputs)):
        with (evidence / name).open("x") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
    print("Retained portable hashes and counts; no original paths or row payloads copied")
elif mode == "check" and len(sys.argv) == 4:
    # Match the native build's import order before enumerating distributions;
    # its dependencies expose vendored distribution metadata during import.
    from scripts import mim_conservative_refresh
    from scripts.mapping_provenance import reproducibility_context
    from scripts.refresh_reviewed_mim import SUCCESSOR_PIN_FILE, load_release_pin

    data = Path(sys.argv[3])
    expected_context = json.loads((evidence / "consumer-context.json").read_text())
    actual_context = reproducibility_context(root)
    if actual_context != expected_context:
        raise SystemExit("Consumer code/configuration/environment differs from the retained rehearsal")
    inputs = json.loads((evidence / "scientific-inputs.json").read_text())
    for name, expected in inputs.items():
        path = data / name[5:] if name.startswith("data/") else root / name
        if digest(path) != expected:
            raise SystemExit("Scientific input differs: " + name)
    expected = json.loads((evidence / "original-result.json").read_text())
    if digest(root / "mappings/mim_reviewed_release.json") != expected["default_pin_sha256"]:
        raise SystemExit("Default production pin changed")
    if digest(root / "mappings/ingredient_mappings.sssom.tsv") != expected["canonical_supported_sha256"]:
        raise SystemExit("Canonical supported mapping changed")
    pin = load_release_pin(root, SUCCESSOR_PIN_FILE)
    if pin != expected["pin"]:
        raise SystemExit("Complete rehearsal pin differs from the retained result")
    print(json.dumps({"status": "EXACT_REHEARSAL_INPUTS_MATCH", "code_files": len(actual_context["code_and_config_sha256"]), "scientific_inputs": len(inputs), "context_sha256": actual_context["sha256"], "production_authorized": False}, indent=2))
elif mode == "compare" and len(sys.argv) == 4:
    path = Path(sys.argv[3])
    actual = json.loads(path.read_text())
    expected = json.loads((evidence / "original-result.json").read_text())
    for key in ("status", "counts", "candidate_sha256", "quarantine_sha256"):
        if actual[key] != expected[key]:
            raise SystemExit("Replayed native result differs: " + key)
    if actual["upstream_provenance"]["pin"] != expected["pin"]:
        raise SystemExit("Replayed source pin differs")
    for name, value in json.loads((evidence / "scientific-inputs.json").read_text()).items():
        suffix = name[5:] if name.startswith("data/") else name
        matches = [item for path, item in actual["input_sha256"].items() if path.endswith("/" + suffix)]
        if matches != [value]:
            raise SystemExit("Replayed scientific input differs: " + name)
    if actual["reproducibility_context"] != json.loads((evidence / "consumer-context.json").read_text()):
        raise SystemExit("Replayed consumer context differs")
    for name, key in (("candidate.sssom.tsv.gz", "candidate_sha256"), ("quarantine.sssom.tsv.gz", "quarantine_sha256")):
        if digest(path.parent / name) != expected[key]:
            raise SystemExit("Actual replayed output differs: " + name)
    print(json.dumps({"status": "REPLAY_MATCHES_RETAINED_CANDIDATE", "native_status": actual["status"], "candidate_sha256": actual["candidate_sha256"], "quarantine_sha256": actual["quarantine_sha256"], "context_sha256": actual["reproducibility_context"]["sha256"], "production_authorized": False}, indent=2))
else:
    raise SystemExit("Usage: bash scripts/adhoc/check_mim55_rehearsal.sh snapshot REPORT INPUT_LIST | check DATA_ROOT | compare REPORT")
PY
