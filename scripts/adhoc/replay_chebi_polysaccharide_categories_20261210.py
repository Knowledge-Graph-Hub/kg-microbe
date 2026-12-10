"""
Replay ChEBI node categorization on the selected real rows for KG #2168 (2026-12-10).

Inputs are a retained ChEBI nodes TSV and local OAK SQLite database. Outputs
are the selected physical rows before/after the ordinary ontology producer.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from oaklib import get_adapter

from kg_microbe.transform_utils.bacdive.bacdive import BacDiveTransform
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.transform_utils.ontologies.ontologies_transform import OntologiesTransform

NODES_SHA = "c161f8aea7ffeb1a2557f24100b3b3b67bfd62196d484b33c675921154c8b152"
DB_SHA = "081d065c12487e567fac48ab8c5ee87cc533b2ac89e22f47c119be4ee37ff0b7"


@contextmanager
def frozen_adapter(db, out):
    """Use a private, byte-authenticated DB for the ordinary OAK adapter."""
    with TemporaryDirectory(dir=out) as tmp:
        snapshot = Path(tmp) / "chebi.db"
        if sys.platform == "darwin":
            subprocess.run(  # noqa: S603 - fixed local clone tool and two explicit filesystem paths
                ["/bin/cp", "-c", str(db.resolve(strict=True)), str(snapshot)], check=True
            )
        else:
            shutil.copyfile(db, snapshot)
        with snapshot.open("rb") as stream:
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != DB_SHA:
            raise ValueError("Different ChEBI SQLite snapshot")
        adapter = get_adapter(f"sqlite:{snapshot.resolve()}")
        adapter.session.connection().exec_driver_sql("PRAGMA query_only = ON")
        try:
            yield adapter
        finally:
            adapter.session.close()


def run(nodes, db, identifiers, out):
    """Keep original row bytes and run the ChEBI branch using an explicit offline adapter."""
    out.mkdir(mode=0o700)
    selected = {}
    node_digest = hashlib.sha256()
    with nodes.open("rb") as table:
        header = table.readline()
        node_digest.update(header)
        if header.split(b"\t", 3)[:3] != [b"id", b"category", b"name"]:
            raise ValueError("Unexpected input node columns")
        for number, line in enumerate(table, 2):
            node_digest.update(line)
            identifier = line.split(b"\t", 1)[0].decode()
            if identifier in identifiers:
                if identifier in selected:
                    raise ValueError("More than one input node has the selected identifier")
                selected[identifier] = {"physical_line": number, "bytes": line}
    if set(selected) != set(identifiers) or node_digest.hexdigest() != NODES_SHA:
        raise ValueError("Selected ChEBI node is missing or input snapshot differs")
    before = header + b"".join(selected[key]["bytes"] for key in identifiers)
    source = out / "source.tsv"
    source.write_bytes(before)
    target = out / "nodes.tsv"
    target.write_bytes(before)
    # The dependency injection selects the offline database and output path.
    with (
        frozen_adapter(db, out) as adapter,
        patch("kg_microbe.utils.ontology_utils.get_chebi_adapter", return_value=adapter),
    ):
        OntologiesTransform._fix_node_categories(None, target, "chebi")
        ancestors_by_id = {key: set(adapter.ancestors(key, predicates=["rdfs:subClassOf"])) for key in identifiers}
    consumers = {}
    for transform in (BacDiveTransform, MediaDiveTransform):
        consumer = SimpleNamespace(chebi_categories={})
        with patch(f"{transform.__module__}.CHEBI_NODES_FILE", target):
            transform._load_chebi_categories(consumer)
        consumers[transform] = consumer
    rebuilt = target.read_bytes()
    result = {}
    for line in rebuilt.splitlines()[1:]:
        identifier, category, *_ = line.decode().split("\t")
        original = selected[identifier]
        ancestors = ancestors_by_id[identifier]
        for transform, consumer in consumers.items():
            if (
                identifier not in consumer.chebi_categories
                or transform._get_chebi_category(consumer, identifier) != category
            ):
                raise ValueError(f"{transform.__name__} lookup differs from the produced row")
        original_fields = original["bytes"].rstrip(b"\r\n").split(b"\t")
        if line.split(b"\t")[2:] != original_fields[2:]:
            raise ValueError("An output field besides the category changed")
        result[identifier] = {
            "physical_line": original["physical_line"],
            "old_row_sha256": hashlib.sha256(original["bytes"]).hexdigest(),
            "input_category": original["bytes"].decode().split("\t")[1],
            "emitted_category": category,
            "bacdive_loaded_category": consumers[BacDiveTransform].chebi_categories[identifier],
            "mediadive_loaded_category": consumers[MediaDiveTransform].chebi_categories[identifier],
            "is_a_polysaccharide": "CHEBI:18154" in ancestors,
            "is_a_macromolecule": "CHEBI:33839" in ancestors,
        }
    if set(result) != set(identifiers) or len(rebuilt.splitlines()) != len(identifiers) + 1:
        raise ValueError("Different produced node set")
    receipt = {
        "chebi_db_sha256": DB_SHA,
        "input_nodes_sha256": node_digest.hexdigest(),
        "nodes": result,
        "selected_file_sha256": hashlib.sha256(before).hexdigest(),
        "output_file_sha256": hashlib.sha256(rebuilt).hexdigest(),
    }
    encoded = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode()
    output = out / "receipt.json"
    output.write_bytes(encoded)
    if output.read_bytes() != encoded or source.read_bytes() != before:
        raise ValueError("Saved replay differs")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("nodes", "db", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--id", required=True, action="append", dest="identifiers")
    args = parser.parse_args()
    if len(set(args.identifiers)) != len(args.identifiers):
        parser.error("Duplicate selected identity")
    print(run(args.nodes, args.db, args.identifiers, args.out))
