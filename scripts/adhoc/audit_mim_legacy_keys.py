"""
Audit literal MIM lookups against retained KG-Microbe inputs, 2026-12-29.

For the MIM successor (#1999 upstream) and KG-Microbe #2196. Read local
TSVs and report per-key source evidence and fingerprints in a new directory.
No assignment, ontology traversal, approval, or change to the build selection.
"""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from kg_microbe.transform_utils.constants import (
    COMPOUND_PREFIX,
    INGREDIENT_PREFIX,
    OBJECT_COLUMN,
    PREDICATE_COLUMN,
    PRIMARY_KNOWLEDGE_SOURCE_COLUMN,
    SOURCE_ASSERTION_ID_COLUMN,
    SOURCE_COLUMN,
    SOURCE_RECORD_COLUMN,
    SUBJECT_COLUMN,
)

ROOT = Path(__file__).resolve().parents[2]
LOCAL = (COMPOUND_PREFIX, INGREDIENT_PREFIX)
ROLES = {
    "lookup": ("key",),
    "prior_build": ("legacy_key",),
    "source": ("source_id",),
    "metatraits": ("placeholder_id",),
    "microbedecoder": ("object_curie",),
    "historical_review": ("kg_microbe_node_id", "mim_id", "culturemech_term_id"),
    "mediadive": (OBJECT_COLUMN,),
}
DETAILS = {
    "lookup": ("trial_id", "lookup", "resolved_id", "problem"),
    "prior_build": ("direct_evidence", "next_review", "earlier_exact_status", "candidate_mim_id"),
    "source": (
        "producer",
        "source_scope",
        "roles",
        "source_decision",
        "verified_mim_id",
        "source_target_ids",
        "candidate_mim_ids",
        "withheld_mim_ids",
    ),
    "metatraits": ("label_token", "edge_count", PREDICATE_COLUMN),
    "microbedecoder": (
        PREDICATE_COLUMN,
        "disposition",
        "identity_status",
        "identity_approved",
        SOURCE_RECORD_COLUMN,
        SOURCE_COLUMN,
        "source_literal",
        PRIMARY_KNOWLEDGE_SOURCE_COLUMN,
    ),
    "historical_review": ("ingredient_name", "mapping_status"),
    "mediadive": (SUBJECT_COLUMN, PREDICATE_COLUMN, SOURCE_ASSERTION_ID_COLUMN, SOURCE_RECORD_COLUMN),
}


def _sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _rows(source, path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        options = {"quoting": csv.QUOTE_NONE} if source == "mediadive" else {}
        reader = csv.DictReader(stream, delimiter="\t", strict=True, **options)
        header = reader.fieldnames or []
        required = set(ROLES[source] + DETAILS[source])
        if len(header) != len(set(header)) or required.difference(header):
            raise ValueError(f"Wrong columns in {source}")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"Malformed {source} line {reader.line_num}")
            yield reader.line_num, row


def _lookup(key, observations):
    rows = [item for item in observations if item["source"] == "lookup"]
    earlier = [item for item in observations if item["source"] == "prior_build"]
    if len(rows) > 1 or len(earlier) > 1:
        raise ValueError(f"Duplicate MIM reference for {key}")
    queue = earlier[0]["details"] if earlier else None
    if queue and queue["direct_evidence"] == "no_current_trial_object":
        if rows:
            raise ValueError(f"Overlapping trial and earlier-only key {key}")
        if (
            queue["next_review"] not in {"manual_identity", "check_label_and_id"}
            or not re.fullmatch(r"MIM:[0-9]{7}", queue["candidate_mim_id"])
            or queue["candidate_mim_id"] == "MIM:0000000"
        ):
            raise ValueError(f"Invalid earlier-only owner or review route for {key}")
        return "earlier_only"
    if rows:
        record = rows[0]["details"]
        value = record["lookup"]
        owner = record["trial_id"]
        if not re.fullmatch(r"MIM:[0-9]{7}", owner) or owner == "MIM:0000000":
            raise ValueError(f"Invalid trial owner for {key}")
        if value not in {"shared", "missing", "prior_unique", "proposed"}:
            raise ValueError(f"Unexpected trial lookup state for {key}")
        expected = owner if value in {"prior_unique", "proposed"} else ""
        problem = "AMBIGUOUS_ALIAS" if value == "shared" else ""
        if (record["resolved_id"], record["problem"]) != (expected, problem):
            raise ValueError(f"Inconsistent trial result for {key}")
        if queue:
            routes = {
                "review_prior_supported": "proposed",
                "resolve_per_occurrence": "shared",
                "trace_other_sources": "missing",
                "review_prior_hold": "missing",
            }
            if queue["candidate_mim_id"] != owner or routes.get(queue["next_review"]) != value:
                raise ValueError(f"Contradictory owner or review route for {key}")
        return value
    if earlier:
        raise ValueError(f"Missing lookup for queued trial key {key}")
    return "additional"


def _select(source, row):
    candidates = {column: [row[column]] for column in ROLES[source]}
    if source == "source":
        targets = json.loads(row["source_target_ids"])
        if not isinstance(targets, list) or not all(isinstance(target, str) for target in targets):
            raise ValueError("Expected a list of source targets")
        candidates["source_target_ids"] = targets
    keys = defaultdict(set)
    for column, values in candidates.items():
        for key in values:
            if key.strip().startswith(LOCAL):
                if key in LOCAL or re.search(r"\s", key):
                    raise ValueError(f"Malformed literal identifier in {source}")
                keys[key].add(column)
    for key in sorted(keys):
        yield key, sorted(keys[key])


def audit(inputs, *, pilot=None):
    """Join by the exact local identifier. Each observation retains the original source role."""
    if set(inputs) != set(ROLES):
        raise ValueError("Incomplete source selection")
    before = {source: _sha(path) for source, path in inputs.items()}
    events = defaultdict(list)
    scanned = Counter()
    producer_counts = Counter()
    for source, path in inputs.items():
        for line, row in _rows(source, path):
            scanned[source] += 1
            if source == "source":
                producer_counts[(row["producer"], row["source_scope"])] += 1
            matches = list(_select(source, row))
            if source in {"lookup", "prior_build"} and not matches:
                raise ValueError(f"Invalid lookup key at line {line} in {source}")
            for key, columns in matches:
                if pilot is not None and key != pilot:
                    continue
                events[key].append(
                    {
                        "source": source,
                        "line_end": line,
                        "columns": columns,
                        "details": {c: row[c] for c in ROLES[source] + DETAILS[source]},
                    }
                )
    if not events or set(scanned) != set(inputs):
        raise ValueError("Empty source or unmatched pilot key")
    if before != {source: _sha(path) for source, path in inputs.items()}:
        raise ValueError("Inputs changed during audit")
    states = {key: _lookup(key, rows) for key, rows in sorted(events.items())}
    for rows in events.values():
        rows.sort(key=lambda item: (item["source"], item["line_end"]))
    return (
        {
            "pilot": pilot,
            "assignment_authorized": False,
            "input_sha256": before,
            "input_rows": dict(scanned),
            "inventory": [{"producer": p, "scope": r, "rows": n} for (p, r), n in sorted(producer_counts.items())],
            "keys": len(states),
            "by_lookup": dict(Counter(states.values())),
        },
        states,
        events,
    )


def write_audit(output, result):
    """Create a new private report with a final summary bound to the output tables."""
    summary, states, events = result
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    queue = output / "keys.tsv"
    details = output / "observations.jsonl"
    with queue.open("x", encoding="utf-8", newline="") as table, details.open("x", encoding="utf-8") as log:
        writer = csv.writer(table, delimiter="\t", lineterminator="\n")
        writer.writerow(
            ["key", "lookup", *(name + "_rows" for name in ROLES), "direct_source_id_rows", "source_target_rows"]
        )
        for key, status in states.items():
            counts = Counter(item["source"] for item in events[key])
            provider = Counter(c for event in events[key] if event["source"] == "source" for c in event["columns"])
            writer.writerow(
                [key, status, *(counts[name] for name in ROLES), provider["source_id"], provider["source_target_ids"]]
            )
            for event in events[key]:
                log.write(json.dumps({"key": key, **event}, sort_keys=True) + "\n")
    with (output / "summary.json").open("x", encoding="utf-8") as stream:
        record = {**summary, "output_sha256": {p.name: _sha(p) for p in (queue, details)}}
        json.dump(record, stream, indent=2, sort_keys=True)
        stream.write("\n")


def main():
    """Plan without writing, or audit one key or the complete supplied inventory."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("lookup", "prior_build", "source", "mediadive"):
        parser.add_argument("--" + name.replace("_", "-"), required=True, type=Path)
    parser.add_argument("--pilot", help="Keep evidence for exactly one literal key")
    parser.add_argument("--output", type=Path, help="Fresh directory. Omit for a read-only plan.")
    args = parser.parse_args()
    inputs = {name: getattr(args, name) for name in ("lookup", "prior_build", "source", "mediadive")}
    inputs.update(
        metatraits=ROOT / "docs/metatraits/unmapped_compounds.tsv",
        microbedecoder=ROOT / "mappings/canonical/microbedecoder_material_dispositions.tsv",
        historical_review=ROOT / "mappings/culturebotai_reviewed_ingredients.tsv",
    )
    result = audit(inputs, pilot=args.pilot)
    if args.output:
        write_audit(args.output, result)
    print(json.dumps(result[0], sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
