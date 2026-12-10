"""
Check real MediaDive graph IDs in the merge's KGX namespace, KG #1925/#1985, 2026-12-09.

Inputs are the frozen v6 graph, source marker, paired MIM registry and offline model.
Output is an identifier-only comparison of KGX expansion and contraction.
"""

import argparse
import csv
import hashlib
import io
import json
import multiprocessing
import os
import re
import sys
import tarfile
import tempfile
from concurrent.futures import ProcessPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path

from kg_microbe.ingredient_review_profiles import INPUT_MANIFEST
from kg_microbe.merge_utils.local_context import local_prefix_context, permanent_mim_scope
from kg_microbe.transform_utils.mediadive import input_manifest
from kg_microbe.utils.biolink_model import prepare_kgx, sibling_imports

PINS = {
    "marker": "16ee32e192b1b859f356893adeb3371babdb52fabad00b488d0aa1810d66a260",
    "nodes": "7c1726ec2c657aeaf2476633dcf6921cd8c8dd3cf2af7b0dbe36f4c4784d66c5",
    "registry": "a34f256f107a92147cbc081a5dcd2239b514b66be5e8f3541f39aefd1459144c",
}
MODEL_FILES = {
    "biolink-model.yaml": "5837907e1eb579812856579feea5a099665252f2454bd6f950d63fbb00f4c9f0",
    "attributes.yaml": "a8be9078ee33492141b1043989dc6ee05d51b9eaeb7e35d3dda1fef7fd42e07d",
    "predicate_mapping.yaml": "b532220b1d33f0e51794566fa33a736905b5a41ed1fe38839f9e949cb58c796c",
}


def verify_model():
    """Verify the complete local model, predicate map and model imports used by KGX."""
    schema = Path(os.environ["KG_MICROBE_BIOLINK_MODEL"])
    predicate_map = Path(os.environ["KG_MICROBE_BIOLINK_PREDICATE_MAP"])
    paths = [schema, predicate_map, *sibling_imports(schema)]
    if {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths} != MODEL_FILES:
        raise ValueError("Different model or imports")


def parse_physical_nodes(path, identifiers, qualified):
    """Run the real KGX worker parser on original node rows and read the prefix it installed."""
    with redirect_stdout(sys.stderr):
        from kg_microbe.merge_utils.kgx_source import parse_source

        verify_model()
        source = {"input": {"filename": [str(path)], "format": "tsv"}}
        result = parse_source("mediadive", source, str(path.parent), reviewed_mediadive=qualified)
    if set(result.graph.nodes(data=False)) != set(identifiers):
        raise ValueError("Worker did not retain the exact numeric graph IDs")
    return result.prefix_manager.prefix_map["MIM.ingredient"]


def read_pinned(path, role):
    """Read one frozen source artifact and compare its complete bytes."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != PINS[role]:
        raise ValueError(f"Different {role} input")
    return data


def measure(directory, registry_path, only, qualified):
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
    ids = sorted(
        {
            row["id"]
            for row in csv.DictReader(io.StringIO(nodes.decode()), delimiter="\t", quoting=csv.QUOTE_NONE)
            if re.fullmatch(r"MIM\.ingredient:[0-9]{7}", row["id"])
        }
    )
    if only is not None:
        if only not in ids:
            raise ValueError("Selected ID absent from the physical graph")
        ids = [only]
    if not ids:
        raise ValueError("Empty physical ingredient selection")

    verify_model()
    prepare_kgx()
    from kgx.utils.kgx_utils import contract, expand

    selection = marker["consumed_inputs"]["reviewed_ingredient_input_manifest"]
    profile = input_manifest.registered(selection["sha256"])
    if profile["profile"] != INPUT_MANIFEST or profile["source"] != marker["source"]:
        raise ValueError("Different reviewed source profile")
    results = []
    stable = permanent_mim_scope([marker["source"]], reviewed_mediadive=qualified)
    with local_prefix_context(stable_mim=stable):
        for graph_id in ids:
            native = graph_id.replace("MIM.ingredient:", "MIM:", 1)
            uri = registered[native]
            actual, compact = expand(graph_id), contract(uri)
            results.append(
                {
                    "graph_id": graph_id,
                    "registry_uri": uri,
                    "kgx_expansion": actual,
                    "kgx_contraction": compact,
                    "round_trip": actual == uri and compact == graph_id,
                }
            )
    lines = nodes.splitlines(keepends=True)
    if lines[0].split(b"\t", 1)[0] != b"id":
        raise ValueError("Unexpected source node header")
    selected_ids = {identifier.encode() for identifier in ids}
    projection = lines[0] + b"".join(line for line in lines[1:] if line.split(b"\t", 1)[0] in selected_ids)
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "v6_selected_nodes.tsv"
        path.write_bytes(projection)
        with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
            prefix = pool.submit(parse_physical_nodes, path, ids, qualified).result(timeout=120)
    verify_model()
    if any(prefix + item["graph_id"].split(":", 1)[1] != item["kgx_expansion"] for item in results):
        raise ValueError("Parent and spawned KGX parser disagree")
    return {
        "profile_scope": "qualified MediaDive KGX context" if qualified else "historical ordinary KGX context",
        "registered_manifest_sha256": selection["sha256"],
        "source_pins": PINS,
        "model_files_sha256": MODEL_FILES,
        "worker_parsed_node_count": len(ids),
        "worker_node_projection_sha256": hashlib.sha256(projection).hexdigest(),
        "worker_mim_prefix": prefix,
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
    parser.add_argument("--qualified", action="store_true", help="Use the native reviewed-MediaDive namespace")
    args = parser.parse_args()
    print(json.dumps(measure(args.source, args.registry, args.id, args.qualified), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
