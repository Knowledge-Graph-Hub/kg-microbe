"""
Replay only the ordinary KG-Microbe BacDive shape writer for #2141 (2026-12-09).

Inputs are two optional, individually pinned September record slices and the
versioned METPO templates. The private output contains only the shape rows,
control identities and exact implementation/input hashes.
"""

import argparse
import csv
import hashlib
import io
import json
import os
import tempfile
from pathlib import Path

from kg_microbe.transform_utils.bacdive import bacdive, references
from kg_microbe.transform_utils.bacdive.emission import StrainProvenanceWriter
from kg_microbe.transform_utils.transform import Transform

SLICES = {
    132413: (385618715, 385627848, "b035fcca4bb5aff5f3352af7218214c3100fd7b2f358e66aea6f6219b82140c4"),
    140557: (494635176, 494654380, "a77a670cc3b4235836e9e9f265d0359b8fa0524e9782b82f210cdb875a440fed"),
}
TEMPLATES = {
    "metpo_sheet.tsv": "ec9700569bf5e83d39fe4c29f525c06d3c396adfad2ce0bf33072b8b1a1b1409",
    "metpo-properties.tsv": "8ef8929f3f8d3ed61ba41f062548a3d4d2e058932c522b7ddb3a01d1e06cef63",
}


def sha(data):
    """Return the byte digest."""
    return hashlib.sha256(data).hexdigest()


def replay(raw, scratch, ids):
    """Use the native route, mapping tree and provenance writer on each original."""
    for name, expected in TEMPLATES.items():
        data = (raw / name).read_bytes()
        if sha(data) != expected:
            raise ValueError(f"Wrong input {name}")
        (scratch / name).write_bytes(data)
    os.environ["KG_MICROBE_METPO_TEMPLATE_DIR"] = str(scratch)
    transform = bacdive.BacDiveTransform.__new__(bacdive.BacDiveTransform)
    Transform.__init__(transform, "bacdive", scratch, scratch)
    transform.edge_header += ["value", "unit", "publications", "original_object"]
    transform.knowledge_source = "infores:bacdive"
    transform.bacdive_metpo_mappings = bacdive.load_metpo_mappings("bacdive keyword synonym")
    transform.bacdive_metpo_tree = bacdive._build_metpo_tree()
    target = transform.bacdive_metpo_tree["METPO:1000688"]
    if (target.label, target.parent.iri) != ("coccobacillus shaped", "METPO:1000666"):
        raise ValueError("Wrong paper-supported term or parent")
    cases = []
    with (raw / "bacdive_strains.json").open("rb") as handle:
        for number in ids:
            start, end, expected = SLICES[number]
            handle.seek(start)
            data = handle.read(end - start)
            if sha(data) != expected:
                raise ValueError("Wrong selected raw record")
            record = json.loads(data)
            if str(record["General"]["BacDive-ID"]) != str(number):
                raise ValueError("Wrong BacDive identity")
            # Only the ordinary phenotype route is in scope. Do not emit any
            # other record content into this diagnostic.
            before = json.dumps(record, sort_keys=True)
            nodes, edges = io.StringIO(), io.StringIO()
            writer = StrainProvenanceWriter(
                csv.writer(edges),
                knowledge_source=transform.knowledge_source,
                ks_column_index=transform.edge_header.index("primary_knowledge_source"),
                publications_column_index=transform.edge_header.index("publications"),
            )
            transform._process_phenotype_by_metpo_parent(
                record, "METPO:1000666", f"kgmicrobe.strain:bacdive_{number}", str(number), csv.writer(nodes), writer
            )
            if json.dumps(record, sort_keys=True) != before:
                raise ValueError("Native producer mutated its source record")
            cases.append(
                {
                    "bacdive_id": number,
                    "source_sha256": expected,
                    "native_nodes": list(csv.reader(io.StringIO(nodes.getvalue()))),
                    "native_edges": list(csv.reader(io.StringIO(edges.getvalue()))),
                }
            )
    return {
        "format": "kg-microbe-bo7-native-shape-writer/v1",
        "cases": cases,
        "templates": TEMPLATES,
        "curator_candidate": {
            "id": target.iri,
            "label": target.label,
            "parent": target.parent.iri,
            "primary_doi": "10.1099/ijsem.0.000818",
            "printed_page": 960,
        },
        "producer_module_sha256": sha(Path(bacdive.__file__).read_bytes()),
        "reference_module_sha256": sha(Path(references.__file__).read_bytes()),
    }


def main():
    """Persist one selected scenario and independently reopen its bytes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--with-control", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        scratch = Path(tmp)
        result = replay(args.raw, scratch, list(SLICES) if args.with_control else [132413])
        data = (json.dumps(result, indent=2, sort_keys=True) + "\n").encode()
        staged = scratch / "receipt.json"
        with staged.open("xb") as f:
            os.chmod(staged, 0o600)
            f.write(data)
        os.link(staged, args.out)
    if args.out.read_bytes() != data:
        raise ValueError("Private saved readback differs")
    print(sha(data))


if __name__ == "__main__":
    main()
