"""Check #2002's source-label namespace against the frozen typed inventory and node readback, 2026-12-09."""

import argparse
import csv
import hashlib
import io
import json
import shutil
import subprocess
from pathlib import Path

from kg_microbe.transform_utils.bacdive import material_namespace as namespace

INVENTORY_SHA = "4a745aa2baca91b298daa35360de746b218ddf591c56fb7f14aef2828923f969"
READBACK_SHA = "5c7a13533f2ba7d8704cb71e921a794e9342f29c2d4b246edd686ff15724bfcc"
QUINIC = "bacdive.material-label:%28-%29-quinic%20acid"


def captured(path, expected):
    """Return the exact source bytes named by the frozen checksum."""
    body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != expected:
        raise ValueError(f"Different frozen input: {path}")
    return body


def checksum(value):
    """Hash the sorted evidence as compact UTF-8 JSON."""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def check(inventory, readback, site, *, first):
    """Verify the selected spellings and retain only aggregate evidence of the physical input joins."""
    typed = csv.DictReader(
        io.StringIO(captured(inventory, INVENTORY_SHA).decode(), newline=""), delimiter="\t", quoting=csv.QUOTE_NONE
    )
    graph = json.loads(captured(readback, READBACK_SHA))
    keys = {}
    typed_chemistry = set()
    rows = 0
    for row in typed:
        key = row["source_id"]
        if first and key != QUINIC:
            continue
        label = row["label"]
        iri = namespace.expand(key)
        if (
            row["producer"] != "bacdive"
            or namespace.source_key(label) != key
            or namespace.decode_key(namespace.contract(iri)) != label
        ):
            raise ValueError("Typed source spelling did not round-trip")
        keys[key] = iri
        rows += 1
        if row["role"].startswith("native_tested_"):
            typed_chemistry.add((key, row["target_id"]))
    pairs = []
    for fact in graph["materials"]:
        key = fact["source_key"]
        if first and key != QUINIC:
            continue
        target = fact["native_chemical_id"]
        if (
            key not in keys
            or (key, target) not in typed_chemistry
            or not target.startswith("CHEBI:")
            or not fact["ordinary_native_node_row_sha256"]
        ):
            raise ValueError("Native graph evidence differs from the typed material")
        pairs.append((key, target))
    if (
        len(keys) != (1 if first else graph["inventory_source_keys"])
        or len(pairs) != len({key for key, _ in pairs})
        or len(pairs) != (1 if first else graph["enrolled_proposals"])
        or len(set(keys.values())) != len(keys)
    ):
        raise ValueError("Incomplete or colliding material namespace")
    node = shutil.which("node")
    if not node:
        raise ValueError("Node.js is required for the built documentation fragment check")
    browser = subprocess.run(  # noqa: S603 -- fixed local verifier; material content is supplied only on stdin.
        [node, str(Path(__file__).with_name("check_bacdive_namespace_page.cjs")), str(site)],
        input=json.dumps([[iri, namespace.decode_key(key)] for key, iri in sorted(keys.items())]),
        text=True,
        capture_output=True,
        check=True,
    )
    result = {
        "scope": "literal_source_vocabulary_and_previously_verified_native_chemical_nodes",
        "prefix": namespace.PREFIX,
        "iri_prefix": namespace.BASE,
        "typed_inventory_sha256": INVENTORY_SHA,
        "existing_graph_readback_sha256": READBACK_SHA,
        "typed_rows_checked": rows,
        "distinct_source_keys_checked": len(keys),
        "distinct_source_iris": len(set(keys.values())),
        "built_document_fragment_check": json.loads(browser.stdout),
        "key_iri_pairs_sha256": checksum(sorted(keys.items())),
        "source_key_chemical_pairs": len(pairs),
        "unchanged_distinct_chebi_targets": len({target for _, target in pairs}),
        "source_key_chemical_pairs_sha256": checksum(sorted(pairs)),
        "accepted_source_bindings": 0,
        "historical_graph_edges_checked_by_coordinate": 0,
    }
    if first:
        result["canary"] = {"source_key": QUINIC, "source_iri": keys[QUINIC], "native_chemical_id": pairs[0][1]}
    else:
        salicin = [(namespace.source_key(label), "CHEBI:17814") for label in ("Salicin", "salicin")]
        if not set(salicin).issubset(pairs) or keys[salicin[0][0]] == keys[salicin[1][0]]:
            raise ValueError("The genuine case-sensitive pair did not remain distinct")
        result["salicin_case_pair_retained"] = True
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--readback", type=Path, required=True)
    parser.add_argument("--site", type=Path, required=True, help="The Sphinx-built site root containing index.html.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--first", action="store_true", help="Check the single enrolled quinic-acid source key.")
    mode.add_argument("--all", action="store_true", help="Check all enrolled source keys.")
    args = parser.parse_args()
    print(json.dumps(check(args.inventory, args.readback, args.site, first=args.first), indent=2, sort_keys=True))
