"""
Check selected #2109 pre-fold producer crosswalks on the authentic CSV (2026-12-09).

Use the KG-Microbe checkout under test for imports. Reads the source CSV, GSS,
GTDB declaration file and reviewed quarantine. Saves only taxonomy/identifier
rows to stdout. This samples the producer before GOLD/finalizer normalization.
"""

import argparse
import csv
import hashlib
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from kg_microbe.transform_utils.microbedecoder import crosswalk_quarantine as quarantine
from kg_microbe.transform_utils.microbedecoder.microbedecoder import MicrobeDecoderTransform
from kg_microbe.utils.external_identifiers import load_assembly_aliases
from kg_microbe.utils.lpsn_utils import resolve_accepted_records

RAW = "0c6ff730a108720a5d6972400f2bccf2eca8621713b62736abdf5df0fb188c95"
GSS = "31cb2ac2d4eaf965a92a02ad28a39cfece141f703b17815b4223ac091ea603f3"
GTDB_NODES = "cba7aea80a80192cd4b1115d300ff5199638f3ce46f7b54d29068aabf7d42e79"
PHASES = {
    "canary": {19969},
    "neighbors": {19968, 19969, 19970, 19975, 19976, 19977},
    "four-source-canary": {15348},
    "four-source-controls": {15347, 15348, 15349, 15362, 19969, 19976, 20503, 20527, 20528},
}
REVIEW_INPUTS = (
    ("assembly_reviews", "ASSEMBLY_REVIEWS"),
    ("four_source_reviews", "FOUR_SOURCE_REVIEWS"),
)
ARMS = {"default-master": 0, "reviewed-2109": 1, "reviewed-four": 2}


class Collector:
    """Receive rows from the unchanged producer writer interface."""

    def __init__(self):
        """Keep sampled output in memory."""
        self.rows = []

    def writerow(self, row):
        """Collect one emitted or quarantined row."""
        self.rows.append(row)


def checked(path, pin):
    """Consume an exact source snapshot in memory."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pin:
        raise ValueError(f"Changed native source: {path.name}")
    return data


def checked_assembly_aliases(nodes, scratch):
    """Give the maintained path-only reader the exact authenticated GTDB snapshot (#2113)."""
    snapshot = scratch / "verified-gtdb-nodes.tsv"
    with snapshot.open("xb") as stream:
        stream.write(checked(nodes, GTDB_NODES))
    return load_assembly_aliases(snapshot)


def inputs_for_arm(case, arm):
    """Authenticate the exact review bytes passed to the selected runtime, preserving legacy arm names."""
    available = [(role, key) for role, key in REVIEW_INPUTS if hasattr(quarantine, key)]
    if case.startswith("four-source-"):
        if arm not in ARMS or available != list(REVIEW_INPUTS[: ARMS[arm]]):
            raise ValueError("Four-source replay requires the explicit arm matching the imported checkout")
        selected = available
    else:
        if arm not in {"parent", "candidate"}:
            raise ValueError("Two-source replay requires its original parent or candidate arm")
        selected = available if arm == "candidate" else []
    inputs, identities = {}, {}
    for role, key in selected:
        pin = getattr(quarantine, key + "_SHA256")
        snapshot = checked(getattr(quarantine, key), pin)
        inputs[role] = io.StringIO(snapshot.decode("utf-8"))
        identities[role] = hashlib.sha256(snapshot).hexdigest()
    return inputs, identities


def replay(data, case, arm, scratch):
    """Run the real guard's original complete preflight then sample only requested crosswalk dispatches."""
    positions = PHASES[case]
    kwargs, identities = inputs_for_arm(case, arm)
    raw = checked(data / "raw/database.csv", RAW)
    gss = checked(data / "raw/lpsn_gss.csv", GSS).decode()
    accepted = resolve_accepted_records({r["record_no"]: r for r in csv.DictReader(io.StringIO(gss)) if r["record_no"]})
    transform = MicrobeDecoderTransform(input_dir=data / "raw", output_dir=scratch)
    policy_path = quarantine.DEFAULT_CROSSWALK_QUARANTINE_POLICY
    policy = quarantine.QuarantinePolicy.load(policy_path)
    guard = quarantine.CrosswalkQuarantine(
        policy, policy_path.with_name(policy.decisions_file), policy_path.with_name(policy.evidence_file), **kwargs
    )
    transform._crosswalk_quarantine = guard
    transform._quarantine_report_writer = Collector()
    transform._assembly_declared, transform._assembly_aliases = checked_assembly_aliases(
        data / "transformed/gtdb/nodes.tsv", scratch
    )
    result = {}
    with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8", errors="surrogateescape", newline="") as stream:
        guard.preflight(stream, RAW, accepted)
        for n, row in enumerate(csv.DictReader(stream), 1):
            if n not in positions:
                continue
            transform._source_record = f"sha256:{RAW}#record={n}"
            sink = Collector()
            subject = "lpsn:" + accepted.get(row["LPSN_ID"], row["LPSN_ID"])
            transform._emit_crosswalk_edges(subject, row, Collector(), sink)
            result[n] = {"claims": []}
            for emitted in sink.rows:
                claim = dict(zip(transform.edge_header, emitted, strict=True))
                result[n]["claims"].append(
                    {k: claim[k] for k in ("subject", "predicate", "object", "relation", "source_record")}
                )
    for n, case_rows in result.items():
        case_rows["refused"] = [
            {
                k: entry[k]
                for k in (
                    "source_column",
                    "source_token",
                    "object",
                    "source_record",
                    "decisions_sha256",
                    "evidence_sha256",
                )
            }
            for entry in transform._quarantine_report_writer.rows
            if entry["source_record"] == f"sha256:{RAW}#record={n}"
        ]
    if result.keys() != positions:
        raise ValueError("Missing requested controls")
    report = {
        "phase": case,
        "raw_sha256": RAW,
        "gss_sha256": GSS,
        "gtdb_nodes_sha256": GTDB_NODES,
        "stage": "sampled_pre_fold_crosswalk_dispatch",
        "records": result,
    }
    if case.startswith("four-source-"):
        report.update(
            arm=arm, supplemental_review_sha256=identities, core_decisions_sha256=policy.decisions_sha256,
            core_evidence_sha256=policy.evidence_sha256,
        )
    else:
        report["candidate"] = arm == "candidate"
    return report


def main():
    """Invoke either checkout's actual pre-fold dispatch for one case or both cases plus neighbors."""
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--data", required=True, type=Path)
    args.add_argument("--phase", choices=tuple(PHASES), required=True)
    args.add_argument("--arm", choices=("parent", "candidate", *ARMS), required=True)
    options = args.parse_args()
    with redirect_stdout(sys.stderr), TemporaryDirectory() as scratch:
        result = replay(options.data, options.phase, options.arm, Path(scratch))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
