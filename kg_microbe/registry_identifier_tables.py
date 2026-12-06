"""Export the reviewed December registry as identifier-only relational tables."""

import argparse
import csv
import io
import json
import os
import tempfile
import zipfile
from pathlib import Path

from kg_microbe.edge_snapshot import _regular_open, _signature
from kg_microbe.transform_utils.mim_registry.graph import RegistryGraph
from kg_microbe.transform_utils.mim_registry.registry import load_registry_release, require, sha
from kg_microbe.utils.stable_ingredient_kgx import STABLE_PREFIX, stable_graph_id

MIGRATION_SHA256 = "176456535a350e72617d5223ce05d6f3338a19844f5269d49d364cc696b90ca9"
PROFILE = "kg-microbe-reviewed-registry-identifiers/v1"


def tsv(header, rows):
    """Write a closed list of scalar identifiers, enum values, digests and numeric positions."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE, quotechar=None)
    writer.writerow(header)
    writer.writerows(rows)
    return stream.getvalue().encode()


def migrations(raw, owners):
    """Require every original migration row to identify precisely its native active registry owner."""
    require(sha(raw) == MIGRATION_SHA256, "Wrong December subject migration table")
    reader = csv.DictReader(io.StringIO(raw.decode(), newline=""), delimiter="\t")
    require(reader.fieldnames == ["old_subject_id", "new_subject_id", "owner_record"], "Wrong migration columns")
    pairs = {}
    for row in reader:
        old, new = row["old_subject_id"], row["new_subject_id"]
        require(
            old.startswith("MIM:") and old not in pairs and owners.get(new, {}).get("path") == row["owner_record"],
            "Migration does not identify an unambiguous original owner",
        )
        pairs[old] = new
    require(len(pairs) == len(owners) and set(pairs.values()) == owners.keys(), "Incomplete migration")
    return tsv(
        ("old_subject_id", "permanent_mim_id", "kgm_id"),
        ((old, new, stable_graph_id(new)) for old, new in pairs.items()),
    )


def archive_members(selection, migration):
    """Rebuild the scoped tables against the native ledger, dispositions and independently pinned migration."""
    reviewed, owners, receipt, inputs = load_registry_release(selection)
    graph = RegistryGraph(reviewed, owners, receipt["native_micro_declarations"])
    tables = {
        "registered-ingredients.tsv": tsv(
            ("mim_id", "kgm_id", "record_mapping_status", "owner_record_sha256"),
            (
                (key, stable_graph_id(key), record["mapping_status"], record["sha256"])
                for key, record in sorted(owners.items())
            ),
        ),
        "legacy-to-permanent.tsv": migrations(migration.read_bytes(), owners),
    }
    decisions, active = [], []
    for decision in reviewed.disposition_rows:
        triple = (stable_graph_id(decision["subject_id"]), decision["predicate_id"], decision["object_id"])
        # A WITHHOLD remains evidence-only even when it resembles a separate supported row.
        projected = decision["disposition"] == "SUPPORTED" and triple in graph.edges
        decisions.append(
            (
                decision["source_position"],
                *triple,
                decision["disposition"],
                "active_external" if projected else "evidence_only",
                decision["row_sha256"],
                decision["owner_record_sha256"],
            )
        )
        if projected:
            active.append((*triple, decision["row_sha256"]))
    require(
        {row[:3] for row in active} == {triple for triple in graph.edges if triple[0].startswith("MIM.ingredient:")}
        and len(active) == len({row[:3] for row in active}),
        "External table and native active graph differ",
    )
    tables["external-mappings.tsv"] = tsv(("subject_id", "predicate_id", "object_id", "sssom_row_sha256"), active)
    tables["mapping-decisions.tsv"] = tsv(
        (
            "source_position",
            "subject_id",
            "predicate_id",
            "object_id",
            "disposition",
            "projection",
            "sssom_row_sha256",
            "owner_record_sha256",
        ),
        decisions,
    )
    manifest = {
        "profile": PROFILE,
        "mim_ingredient_iri_prefix": STABLE_PREFIX,
        "source_commit": receipt["source_commit"],
        "release_manifest_sha256": reviewed.manifest_sha256,
        "registry_data_sha256": receipt["native_authority"],
        "mapping_table_sha256": reviewed.manifest["files"],
        "migration_sha256": MIGRATION_SHA256,
        "counts": {
            "registry_owners": len(owners),
            "supported": receipt["supported"],
            "withheld": receipt["withheld"],
            "supported_evidence_only": receipt["supported"] - len(active),
            "active_external": len(active),
        },
        "members": {key: sha(raw) for key, raw in tables.items()},
    }
    tables["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    for source in inputs.values():
        require(sha(Path(source["path"]).read_bytes()) == source["sha256"], "Native input changed during export")
    require(sha(migration.read_bytes()) == MIGRATION_SHA256, "Migration changed during export")
    return tables


def verify_archive(archive, members):
    """Compare every member to an independently reconstructed projection and reject extra or duplicate members."""
    path = Path(archive)
    selected = path.stat()
    with _regular_open(path.resolve(strict=True)) as stream:
        opened = os.fstat(stream.fileno())
        require(os.path.samestat(selected, opened), "Registry archive replaced while opening")
        with zipfile.ZipFile(stream) as package:
            require(sorted(package.namelist()) == sorted(members), "Unexpected registry identifier archive members")
            for name, raw in members.items():
                require(package.getinfo(name).file_size == len(raw), f"Unexpected size for {name}")
                require(package.read(name) == raw, f"Registry identifier archive differs at {name}")
        require(
            _signature(os.fstat(stream.fileno())) == _signature(opened), "Registry archive changed during verification"
        )
    # Path and handle metadata can differ on Windows. Compare both to their own before-images.
    require(_signature(path.stat()) == _signature(selected), "Registry archive replaced during verification")


def publish(archive, members):
    """Read back a reproducible archive in its destination directory before making it visible without clobbering."""
    with tempfile.TemporaryDirectory(dir=archive.parent, prefix=".registry-identifiers-") as stage:
        with (
            tempfile.NamedTemporaryFile(dir=stage, delete=False) as temporary,
            zipfile.ZipFile(temporary, "w") as package,
        ):
            for name, raw in sorted(members.items()):
                entry = zipfile.ZipInfo(name)
                entry.create_system = 3  # The published December archive uses the Unix creator on every platform.
                entry.external_attr = 0o100644 << 16
                package.writestr(entry, raw, compress_type=zipfile.ZIP_DEFLATED)
        verify_archive(temporary.name, members)
        os.link(temporary.name, archive)


def main():
    """Create or verify a December identifier-only registry download using the native inputs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--migration", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    members = archive_members(args.selection, args.migration)
    if args.verify:
        verify_archive(args.archive, members)
    else:
        publish(args.archive, members)


if __name__ == "__main__":
    main()
