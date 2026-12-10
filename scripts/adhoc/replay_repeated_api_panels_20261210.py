"""
Run a bounded set of retained repeated panels through the native producer (#2159, 2026-12-10).

Inputs are an authenticated source projection, its complete kit and local
ontology resources. Outputs (native graph, input and audit) belong in private storage.
"""

import argparse
import ast
import csv
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

BASE = "61576d270cc100997dd9c8950f3aea3fdfd38f39"
PANELS = {
    "API coryne": (
        "accdbb97181eacbd89b9d96bd5c8973bfb5cfd27a83814c944d0e9dc79507b40",
        "82c6709fd25ee437fb02a4556af578723197dbaa6973af569874abe574c4a03b",
        [2, 3],
        "+",
    ),
    "API NH": (
        "6f7d570a6e92d5d2ce5a636c944cbead09ae3fb49b662079fe5f30bab39cc47f",
        "0a69e57a3765c8a6603c3b7fa4b0c36fe6d412d410feceaed5dbc81ac3c7b0e0",
        [2, 2, 2],
        "-",
    ),
}
METPO = "8ef8929f3f8d3ed61ba41f062548a3d4d2e058932c522b7ddb3a01d1e06cef63"
GO = "a3903d4ce168ac79b877891a595fc4ca1dda122e45d969e7b2948126090aa07a"
DRIVER = "45dd80ed83d899daca98e4f7f1f5b082707d97bf12f79c847f9ed46a904beba6"
BLOCK = "Physiology and metabolism"


def checked(path, expected):
    """Read and validate the same sequence of bytes."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Different source: {path.name}")
    return data


def git(code, *args):
    """Inspect the selected producer checkout."""
    return subprocess.check_output(["/usr/bin/git", "-C", code, *args], text=True).strip()  # noqa: S603


def read_tsv(data):
    """Read physical native rows from a snapshot using their published header."""
    with io.StringIO(data.decode("utf-8"), newline="") as source:
        return list(csv.DictReader(source, delimiter="\t"))


def read_graph(graph):
    """Bind reported edge rows and both table digests to the bytes consumed."""
    edge_bytes = (graph / "edges.tsv").read_bytes()
    return read_tsv(edge_bytes), {
        "edges.tsv": hashlib.sha256(edge_bytes).hexdigest(),
        "nodes.tsv": hashlib.sha256((graph / "nodes.tsv").read_bytes()).hexdigest(),
    }


def main():
    """Replay the chosen revision, retaining physical observations and graph evidence."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("code", "projection", "kit", "metpo", "go-db", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--panel", choices=PANELS, default="API coryne")
    parser.add_argument("--count", type=int, required=True)
    args = parser.parse_args()
    code = args.code.resolve()
    required = ("kg_microbe", "tests")
    if git(code, "rev-parse", "HEAD") != args.revision or git(code, "status", "--porcelain", "--", *required):
        raise ValueError("Producer head or source differs")
    if git(code, "merge-base", BASE, args.revision) != BASE:
        raise ValueError("Producer is outside the reviewed ancestry")
    panel_name = args.panel
    projection_sha, kit_sha, sizes, sign = PANELS[panel_name]
    if args.count not in (1, len(sizes)):
        raise ValueError("Select one case or the complete bounded panel cohort")
    records = json.loads(checked(args.projection, projection_sha))
    records = [record for record in records if isinstance(record[BLOCK][panel_name], list)]
    if sorted(len(r[BLOCK][panel_name]) for r in records) != sizes:
        raise ValueError("Different physical panel inventory")
    records = records[: args.count]
    kit = checked(args.kit, kit_sha)
    props = checked(args.metpo, METPO)
    driver = code / "tests/test_bacdive_run_references.py"
    driver_bytes = checked(driver, DRIVER)
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir(mode=0o700)
    (out / "metpo-properties.tsv").write_bytes(props)
    os.environ["KG_SEMSQL_BUILD"] = "off"
    os.environ["KG_MICROBE_METPO_TEMPLATE_DIR"] = str(out)
    sys.path.insert(0, str(code))
    import pytest

    from kg_microbe.transform_utils.bacdive.bacdive import BacDiveTransform
    from kg_microbe.transform_utils.constants import API_X_COLUMN
    from kg_microbe.utils.mapping_file_utils import load_assay_kit_mappings, load_metpo_enzyme_mappings

    run = BacDiveTransform.run
    if not Path(run.__code__.co_filename).resolve().is_relative_to(code):
        raise ValueError("Unexpected producer import")

    def use_verified_kit(transform, **kwargs):
        raw = Path(transform.input_base_dir)
        selected = raw / "assay_kits_simple.json"
        selected.write_bytes(kit)
        go_copy = raw / "go.db"
        with args.go_db.open("rb") as src, go_copy.open("xb") as dest:
            shutil.copyfileobj(src, dest)
        transform.assay_raw_data = None
        transform.go_authority = None
        transform.assay_kit_mappings = load_assay_kit_mappings(selected)
        transform.metpo_enzyme_mappings = load_metpo_enzyme_mappings()
        try:
            result = run(transform, **kwargs)
            if transform.go_authority.authority_sha256 != GO:
                raise ValueError("Unexpected GO authority")
            return result
        finally:
            go_copy.unlink()

    scope = {"__file__": str(driver), "__name__": "bacdive_native_fixture"}
    exec(compile(driver_bytes, str(driver), "exec"), scope)  # noqa: S102 -- compiled bytes must match DRIVER
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(BacDiveTransform, "run", use_verified_kit)
        scope["_run_fixture"](out, mp, records)

    scratch = read_tsv((out / "scratch/bacdive_physiology_metabolism.tsv").read_bytes())
    if [ast.literal_eval(row[API_X_COLUMN])[panel_name] for row in scratch] != [r[BLOCK][panel_name] for r in records]:
        raise ValueError("Physical source panels or their reference tokens changed")
    graph = out / "transformed/bacdive"
    edges, table_digests = read_graph(graph)
    results = []
    for rec in records:
        identifier = rec["General"]["BacDive-ID"]
        subject = f"kgmicrobe.strain:bacdive_{identifier}"
        well_id = f"kgmicrobe.assay:{panel_name.replace(' ', '_')}_PAL"
        pal = [r for r in edges if r["subject"] == subject and r["object"] == well_id]
        if any(panel["PAL"] != sign for panel in rec[BLOCK][panel_name]):
            raise ValueError("Changed native witness sign")
        expected = [] if args.revision == BASE else [{"+": "METPO:2000302", "-": "METPO:2000303"}[sign]]
        if [r["predicate"] for r in pal] != expected:
            raise ValueError("Unexpected native signed well")
        results.append(
            {
                "source": identifier,
                "physical": [{"sign": p["PAL"], "ref": p["@ref"]} for p in rec[BLOCK][panel_name]],
                "signed_well": pal,
            }
        )
    proof = {
        "revision": args.revision,
        "kit": kit_sha,
        "projection": projection_sha,
        "observations": results,
        "tables": table_digests,
    }
    data = (json.dumps(proof, indent=2, sort_keys=True) + "\n").encode()
    receipt = out / "result.json"
    with receipt.open("x+b") as stream:
        stream.write(data)
        stream.seek(0)
        if stream.read() != data:
            raise ValueError("Persisted result differs")
        saved = receipt.lstat()
        if not os.path.samestat(saved, os.fstat(stream.fileno())) or saved.st_mode != stat.S_IFREG | 0o600:
            raise ValueError("Result is no longer the same private regular file")


if __name__ == "__main__":
    main()
