"""Reproduce the expanded permanent endpoint guard in KG #2149 (2026-12-09).

Inputs: pinned KG code and local immutable model fixtures; no biological data.
Outputs: exclusive identifier-only JSON receipt and retained tiny parser inputs.
"""

import argparse
import contextlib
import csv
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

PIN = "93bb1f9f279859e622bc7fefa47ab75156e25a25"
ROOT = Path(__file__).resolve().parents[2]
PREFIX = "https://culturebotai.github.io/MediaIngredientMech/ingredient/MIM_"
CASES = (
    ("compact_valid", "MIM.ingredient:0000963"),
    ("expanded_valid", PREFIX + "0000963"),
    ("compact_zero", "MIM.ingredient:0000000"),
    ("expanded_zero", PREFIX + "0000000"),
    ("compact_filename", "MIM.ingredient:Xanthine"),
    ("expanded_filename", PREFIX + "Xanthine"),
)


def measure(directory):
    """Run the real qualified worker parser and retain its lexical and URI readback."""
    subprocess.run(
        ["git", "diff", "--exit-code", PIN, "--", "kg_microbe", "tests/resources"],
        cwd=ROOT,
        check=True,
    )
    code = ROOT / "kg_microbe/merge_utils/kgx_source.py"
    code_sha = hashlib.sha256(code.read_bytes()).hexdigest()
    model = ROOT / "tests/resources/merge_offline_context/biolink-model.yaml"
    predicates = ROOT / "tests/resources/predicate_mapping_minimal.yaml"
    os.environ["KG_MICROBE_BIOLINK_MODEL"] = str(model)
    os.environ["KG_MICROBE_BIOLINK_PREDICATE_MAP"] = str(predicates)
    from kg_microbe.merge_utils.kgx_source import parse_source
    from kg_microbe.merge_utils.local_context import local_prefix_context

    observed = []
    for name, identifier in CASES:
        path = directory / (name + "_nodes.tsv")
        with path.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(("id", "category", "name"))
            writer.writerow(
                (identifier, "biolink:NamedThing", "Identifier guard probe")
            )
        item = {"case": name, "input_identifier": identifier}
        try:
            with contextlib.redirect_stdout(sys.stderr):
                result = parse_source(
                    "other",
                    {"input": {"format": "tsv", "filename": [str(path)]}},
                    str(directory),
                    reviewed_mediadive=True,
                )
        except (ValueError, TypeError) as error:
            item.update(
                accepted=False, error_type=type(error).__name__, error=str(error)
            )
        else:
            with local_prefix_context(stable_mim=True):
                item.update(
                    accepted=True,
                    stored_identifiers=sorted(result.graph.nodes(data=False)),
                    expanded_input=result.prefix_manager.expand(
                        identifier, fallback=False
                    ),
                    contracted_input=result.prefix_manager.contract(
                        identifier, fallback=False
                    ),
                )
        observed.append(item)
    if hashlib.sha256(code.read_bytes()).hexdigest() != code_sha:
        raise ValueError("Parser code changed during readback")
    return {
        "reviewed_commit": PIN,
        "parser_code_sha256": code_sha,
        "python": sys.version.split()[0],
        "scope": "actual qualified KGX worker parser; no strict source admission or release claim",
        "new_admissions": 0,
        "cases": observed,
    }


def main():
    """Write one new physical receipt without modifying the reviewed checkout or earlier evidence."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=False)
    receipt = measure(args.directory)
    output = args.directory / "receipt.json"
    with output.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, sort_keys=True, indent=2)
        stream.write("\n")
    print(output)


if __name__ == "__main__":
    main()
