"""
Run one proposed SSSOM row through KGM's native emitter for MIM #1744 and KG #2056 (2026-12-09).

Input is the complete trial canonical TSV. Output is a hypothetical single-row
consumer TSV. This does not admit the candidate into an approved release.
"""

import argparse
import csv
import hashlib
from pathlib import Path

from scripts import mim_conservative_refresh as refresh
from scripts.mim_reviewed_release import row_sha256

ORIGINAL_TRIAL = "956121229645554215975ddd24956fe1401982fde42520017bfcf643335668e1"
COMPOSITE_TRIAL = "63decbae3967633a4610d7d42c1079a43d1d6822e1bebb0ffa7a6419f51bb760"
TRIAL_ROWS = {
    ORIGINAL_TRIAL: "5e9f5fe4efe6b798f021fbba9e9aae502805d592888f9f13f7cd85917237368f",
    COMPOSITE_TRIAL: "196848688d7a16bcf53dbfccbf45d39e55769891639f1628a2908096ad136a84",
}
OWNER = "MIM:0002144"
TARGET = "CHEBI:201718"


def inspect(trial, output):
    """Persist and reopen the identical single-assertion accumulator/emitter route."""
    row_digest = TRIAL_ROWS.get(hashlib.sha256(trial.read_bytes()).hexdigest())
    if row_digest is None:
        raise ValueError("Different trial table")
    row = next(r for i, r in enumerate(refresh._rows(trial), 1) if i == 2394)
    if row_sha256(row) != row_digest or (row["subject_id"], row["object_id"]) != (OWNER, TARGET):
        raise ValueError("Different original canonical row")
    source = "proposed_whole_row_sha256:" + row_digest
    evidence = refresh._Evidence({"CHEBI", "MIM", "CAS", "cas"})
    # Input eligibility remains hypothetical; the downstream assertion inlet is shared.
    evidence.add_reviewed_exact(row, source)
    entity = evidence.records[TARGET]
    fields = sorted(refresh._REQUIRED_FIELDS)
    rows = list(refresh._fresh_rows(TARGET, entity, fields, row["mapping_date"]))
    raw = "\t".join(fields) + "\n" + "".join(refresh._serialize(r, fields) + "\n" for r in rows)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="") as handle:
        handle.write(raw)
    with output.open(encoding="utf-8", newline="") as handle:
        actual = list(csv.DictReader(handle, delimiter="\t", strict=True))
    if actual != rows or output.read_bytes() != raw.encode():
        raise ValueError("Physical emitter output differs")
    if set(entity.xrefs) != {OWNER} or any(r["subject_id"].lower().startswith("cas:") for r in actual):
        raise ValueError("Unexpected typed registry assertion")
    (owner,) = (r for r in actual if r["subject_id"] == OWNER)
    if owner["mapping_justification"] != row["mapping_justification"] or owner["confidence"]:
        raise ValueError("MIM matching method or downstream confidence differs")
    matches = [r for r in actual if r["subject_label"] == "CAS:333-93-7"]
    if len(matches) != 1 or (matches[0]["subject_id"], matches[0]["predicate_id"]) != (
        "kgm.name:cas333-93-7",
        "skos:closeMatch",
    ):
        raise ValueError("Unexpected procurement alias behavior")
    return hashlib.sha256(output.read_bytes()).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(inspect(args.trial, args.output))
