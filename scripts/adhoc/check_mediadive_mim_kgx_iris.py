"""Check real MediaDive graph IDs in the merge's KGX namespace, KG #1925/#1985, 2026-12-09.

Inputs are the frozen v6 graph, source marker, paired MIM registry and offline model.
Output is an identifier-only comparison of KGX expansion and contraction.
"""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import tarfile
from pathlib import Path

from kg_microbe.merge_utils.local_context import local_prefix_context
from kg_microbe.utils.biolink_model import prepare_kgx

PINS = {
    "marker": "16ee32e192b1b859f356893adeb3371babdb52fabad00b488d0aa1810d66a260",
    "nodes": "7c1726ec2c657aeaf2476633dcf6921cd8c8dd3cf2af7b0dbe36f4c4784d66c5",
    "registry": "a34f256f107a92147cbc081a5dcd2239b514b66be5e8f3541f39aefd1459144c",
}


def read_pinned(path, role):
    """Read one frozen source artifact and compare its complete bytes."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != PINS[role]:
        raise ValueError(f"Different {role} input")
    return data


def measure(directory, registry_path, only):
    """Compare each selected numeric graph ID with the URI in the real paired download."""
    marker = json.loads(read_pinned(directory / "source_finalization.json", "marker"))
    if marker["members"]["nodes.tsv"]["sha256"] != PINS["nodes"]:
        raise ValueError("Different finalized nodes")
    nodes = read_pinned(directory / "nodes.tsv", "nodes")
    registered = {}
    with tarfile.open(fileobj=io.BytesIO(read_pinned(registry_path, "registry")), mode="r:gz") as archive:
        declarations = archive.extractfile("registered-identities.tsv").read().decode()
        for item in csv.DictReader(io.StringIO(declarations), delimiter="\t"):
            if item["registry_status"] == "active" and item["ingredient_node"] == "true":
                registered[item["mim_id"]] = item["resolver_uri"]
    ids = sorted({
        row["id"] for row in csv.DictReader(io.StringIO(nodes.decode()), delimiter="\t", quoting=csv.QUOTE_NONE)
        if re.fullmatch(r"MIM\.ingredient:[0-9]{7}", row["id"])
    })
    if only is not None:
        if only not in ids:
            raise ValueError("Selected ID absent from the physical graph")
        ids = [only]
    if not ids:
        raise ValueError("Empty physical ingredient selection")

    prepare_kgx()
    from kgx.utils.kgx_utils import contract, expand

    results = []
    with local_prefix_context():
        for graph_id in ids:
            native = graph_id.replace("MIM.ingredient:", "MIM:", 1)
            uri = registered[native]
            actual, compact = expand(graph_id), contract(uri)
            results.append({
                "graph_id": graph_id, "registry_uri": uri, "kgx_expansion": actual,
                "kgx_contraction": compact, "round_trip": actual == uri and compact == graph_id,
            })
    return {
        "profile_scope": "v6 MediaDive source; current ordinary KGX parent context",
        "source_pins": PINS,
        "biolink_model_sha256": hashlib.sha256(Path(os.environ["KG_MICROBE_BIOLINK_MODEL"]).read_bytes()).hexdigest(),
        "checked_numeric_ids": len(results),
        "round_trips": sum(item["round_trip"] for item in results),
        "identifiers": results,
    }


def main():
    """Run one physical identifier or the complete set of numeric nodes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--id")
    args = parser.parse_args()
    print(json.dumps(measure(args.source, args.registry, args.id), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
