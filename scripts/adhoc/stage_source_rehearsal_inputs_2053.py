"""
Check or stage the original raw inputs for the M1 source replay in #2053, 2026-12-09.

Accept the two genuine M5 source receipts and candidate local raw directories. Reuse local file clones.
"""

import argparse
import json
import subprocess
from pathlib import Path

from kg_microbe.merge_utils.source_admission import SourceAdmission

RECEIPTS = {
    "bacdive": "1d8e79a61ec89992a2a4602147e49a6f20f15276fb4631c7e04883f14fb784af",
    "mediadive": "a78dc864361ac3df5aa93321f1eee3512eab24d7c592462fed2a63807d04cb08",
}
ORIGINAL_ASSAY = "bcbbae81696b41691da740f78ec292204f6551675ba01e8d95217a62699e7205"


def select(guard, receipts, roots):
    """Recover each recorded raw input by its full relative path and authenticated original bytes."""
    desired = {}
    for source, marker in receipts.items():
        if guard.capture(marker)["sha256"] != RECEIPTS[source]:
            raise ValueError("Different source receipt for " + source)
        doc = json.loads(guard.capture(marker, retain=True))
        raw = Path(doc["raw_input_directory"])
        rows = [*doc["inputs"], *doc["consumed_inputs"].values()]
        for entry in rows:
            path = Path(entry["path"])
            if not path.is_relative_to(raw):
                continue
            key = path.relative_to(raw)
            if desired.setdefault(key, entry["sha256"]) != entry["sha256"]:
                raise ValueError("Conflicting originals for " + str(key))
    # The M5 raw directory contained the optional assay-kit lookup omitted from the receipt (#2058).
    assay = Path("assay_kits_simple.json")
    if desired.setdefault(assay, ORIGINAL_ASSAY) != ORIGINAL_ASSAY:
        raise ValueError("Conflicting source receipt for the original assay-kit lookup")
    selected = {}
    for rel, wanted in sorted(desired.items()):
        for root in roots:
            path = root / rel
            if path.is_file() and guard.capture(path)["sha256"] == wanted:
                selected[rel] = path
                break
        else:
            raise ValueError(f"No matching original for {rel} ({wanted})")
    return desired, selected


def main():
    """Write the checked inventory, optionally after exclusively staging the same original content."""
    cli = argparse.ArgumentParser(description=__doc__)
    for source in RECEIPTS:
        cli.add_argument("--" + source, required=True, type=Path)
    cli.add_argument("--raw", type=Path, action="append", required=True)
    cli.add_argument("--stage", type=Path, help="Fresh APFS stage for authenticated originals")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    guard = SourceAdmission()
    desired, selected = select(guard, {name: getattr(args, name) for name in RECEIPTS}, args.raw)
    if args.stage:
        args.stage.mkdir(parents=True, exist_ok=False)
        for rel, path in selected.items():
            destination = args.stage / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["/bin/cp", "-c", path.resolve(), destination.absolute()], check=True)  # noqa: S603
            if guard.capture(destination)["sha256"] != desired[rel]:
                raise ValueError("Staged raw input differs for " + str(rel))
    guard.verify()
    result = {
        "original_receipts": RECEIPTS,
        "raw_sha256": {str(rel): val for rel, val in desired.items()},
        "original_physical_input_outside_raw_receipt": {"assay_kits_simple.json": ORIGINAL_ASSAY},
    }
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, sort_keys=True, indent=2) + "\n")
    if json.loads(args.output.read_bytes()) != result:
        raise ValueError("Different physical raw-inventory receipt")


if __name__ == "__main__":
    main()
