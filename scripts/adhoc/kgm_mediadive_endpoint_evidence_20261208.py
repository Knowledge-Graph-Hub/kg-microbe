"""
Count literal SSSOM evidence for emitted MediaDive ingredient endpoints, #1991, 2026-12-08.

Inputs are the physical candidate, native finalized edges, the source census and its
independent graph readback. Print a JSON receipt including all source IDs whose only
name rows for the actual target have approximate predicates. This offline diagnostic
does not replay the loader or attribute decisions to individual resolution routes.
"""

import argparse
import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from itertools import dropwhile
from pathlib import Path

GRAPH_RECEIPT = "91593ce9fd29e442d2d47d8e57ceae203f4ae7c02b0d3a6001f7200067752a9d"
CENSUS = "dd783eee8f15c44d41b362c040dd967f66f6ec531d89cb688208a8174eb67005"
APPROXIMATE = {"skos:closeMatch", "skos:broadMatch", "skos:narrowMatch"}


def digest(path):
    """Hash a regular input without loading its complete contents."""
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def source_names(edges, census):
    """Group original material names by emitted target and verify the coordinate census."""
    pairs = Counter()
    occurrences = set()
    provider_totals = Counter()
    with edges.open(newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
            if row["predicate"] != "biolink:has_part" or not row["subject"].startswith("mediadive.solution:"):
                continue
            raw = json.loads(row["source_record"])
            if raw.get("compound_id") is None:
                continue
            provider = f"mediadive.ingredient:{raw['compound_id']}"
            target = row["object"]
            coordinate = row["source_assertion_id"]
            if coordinate in occurrences or not coordinate.startswith(row["subject"] + "#recipe/"):
                raise ValueError(f"Invalid or duplicate coordinate {coordinate}")
            if target not in census[provider]["ordinary_candidate_endpoints"].split("|"):
                raise ValueError(f"Endpoint differs for {coordinate}")
            occurrences.add(coordinate)
            provider_totals[provider] += 1
            if census[provider]["candidate_route"] == "external":
                pairs[provider, raw["compound"], target] += 1
    if provider_totals != {provider: int(row["occurrences"]) for provider, row in census.items()}:
        raise ValueError("Source counts differ from the independently verified endpoint census")
    return pairs


def name_evidence(candidate, pairs):
    """Collect literal same-name and same-target predicate evidence from the physical SSSOM."""
    names = {name.strip().casefold() for _, name, _ in pairs}
    evidence = defaultdict(lambda: defaultdict(set))
    with gzip.open(candidate, "rt", newline="") as stream:
        lines = dropwhile(lambda line: line.startswith("#"), stream)
        reader = csv.DictReader(lines, delimiter="\t")
        for row in reader:
            if not row["subject_id"].startswith("kgm.name:"):
                continue
            name = row["subject_label"].strip().casefold()
            if name in names:
                evidence[name][row["object_id"]].add(row["predicate_id"])
    return evidence


def summarize(pairs, evidence):
    """Count each occurrence once and classify each provider by all its observed literal keys."""
    routes = defaultdict(set)
    frequencies = Counter()
    approximate = []
    for (provider, name, target), count in sorted(pairs.items()):
        targets = evidence.get(name.strip().casefold(), {})
        predicates = targets.get(target, set())
        if "skos:exactMatch" in predicates:
            category = "exact_name_row_present"
        elif predicates and predicates <= APPROXIMATE:
            category = "approximate_name_rows_only"
            approximate.append(
                {
                    "provider": provider,
                    "source_name": name,
                    "target": target,
                    "occurrences": count,
                    "predicates": sorted(predicates),
                    "same_literal_name_targets": {key: sorted(value) for key, value in sorted(targets.items())},
                }
            )
        elif predicates:
            category = "other_predicate"
        else:
            category = "no_literal_name_target_row"
        routes[provider].add(category)
        frequencies[category] += count
    source_counts = Counter("+".join(sorted(categories)) for categories in routes.values())
    return dict(source_counts), dict(frequencies), approximate


def main():
    """Verify exact inputs and print the diagnostic receipt."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("candidate", "edges", "census", "graph_readback"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    receipt_sha = digest(args.graph_readback)
    if receipt_sha != GRAPH_RECEIPT or digest(args.census) != CENSUS:
        raise ValueError("Select the qualifying successor graph receipt and endpoint census")
    receipt = json.loads(args.graph_readback.read_bytes())
    candidate_sha, edge_sha = digest(args.candidate), digest(args.edges)
    if (
        candidate_sha != receipt["ordinary_mapping_pair"]["unified_sha256"]
        or edge_sha != receipt["graph_files"]["edges.tsv"]["sha256"]
    ):
        raise ValueError("The mapping candidate or emitted edges differ from the graph receipt")
    with args.census.open(newline="") as stream:
        census = {row["source_id"]: row for row in csv.DictReader(stream, delimiter="\t")}
    pairs = source_names(args.edges, census)
    counts, frequencies, approximate = summarize(pairs, name_evidence(args.candidate, pairs))
    if sum(counts.values()) != 749 or sum(frequencies.values()) != 25712:
        raise ValueError("Incomplete external-endpoint census")
    print(
        json.dumps(
            {
                "scope": "External endpoint evidence from kgm.name rows matching the trimmed, case-folded source name",
                "graph_readback_sha256": receipt_sha,
                "candidate_sha256": candidate_sha,
                "edges_sha256": edge_sha,
                "source_endpoints_sha256": CENSUS,
                "source_ids_by_literal_name_evidence": counts,
                "occurrences_by_literal_name_evidence": frequencies,
                "approximate_name_rows_only": approximate,
                "limitation": (
                    "The graph contains source records and emitted targets but no winning mapping predicate. "
                    "Other resolver routes can supply independent evidence."
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
