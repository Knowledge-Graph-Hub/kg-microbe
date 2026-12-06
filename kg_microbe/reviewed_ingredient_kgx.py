"""Assemble the authenticated December ingredient identifiers into a standalone KGX graph."""

import argparse
import csv
import io
import json
import os
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

from kg_microbe.ingredient_identifier_sources import digest, safe_root
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.reviewed_ingredient_identifiers import verify as verify_provider
from kg_microbe.transform_utils.constants import KNOWLEDGE_ASSERTION, MANUAL_AGENT, MIM_KNOWLEDGE_SOURCE
from kg_microbe.transform_utils.mim_registry.graph import RegistryGraph
from kg_microbe.transform_utils.mim_registry.registry import load_registry_release, require
from kg_microbe.utils.graph_schema import CANONICAL_EDGE_HEADER, canonical_header, canonical_tsv_rows
from kg_microbe.utils.stable_ingredient_kgx import ASSERTION_JSON, STABLE_PREFIX, stable_graph_id
from kg_microbe.utils.tsv_io import tsv_dict_writer

REGISTRY_PIN = "91925ea2de16236bea1f48068cc593b3c2dfd907dc1f4618ee532815616573b0"
PROVIDER_PIN = "914951889945e1900b2433d9e36f1fd5008f22aab4da9b78677b88baf8c80207"
CONTEXT = {"MIM.ingredient": STABLE_PREFIX}


def _rows(raw):
    return csv.DictReader(io.StringIO(raw.decode(), newline=""), delimiter="\t", quoting=csv.QUOTE_NONE)


def _json(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def _table(fields, rows):
    stream = io.StringIO(newline="")
    writer = tsv_dict_writer(stream, fields, quoting=csv.QUOTE_NONE, quotechar=None)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def graph_tables(native, owners, external, provider):
    """Emit only declared ingredient/provider/external endpoint IDs and their independently supported mappings."""
    active = {t for t in native.edges if t[0].startswith("MIM.ingredient:")}
    require(active == external.keys(), "Published external identifiers differ from the native active graph")
    edges = {}
    for triple, row_hash in external.items():
        row = native.edges[triple]
        require(json.loads(row[ASSERTION_JSON])["decision"]["row_sha256"] == row_hash, "Different released assertion")
        edges[triple] = {k: row[k] for k in CANONICAL_EDGE_HEADER}
    for source, predicate, owner in provider:
        require(
            source.startswith("mediadive.ingredient:") and predicate == "skos:exactMatch" and owner in owners,
            "Provider mapping has an unregistered owner or a different scope",
        )
        edges[(source, predicate, owner)] = {
            "subject": source,
            "predicate": predicate,
            "object": owner,
            "relation": predicate,
            "primary_knowledge_source": MIM_KNOWLEDGE_SOURCE,
            "knowledge_level": KNOWLEDGE_ASSERTION,
            "agent_type": MANUAL_AGENT,
        }
    ids = owners | {s for s, _, _ in edges} | {o for _, _, o in edges}
    nodes = []
    for identifier in sorted(ids):
        node = native.nodes.get(identifier, {})
        nodes.append(
            {
                "id": identifier,
                "category": node.get("category", "biolink:NamedThing"),
                "provided_by": node.get("provided_by", MIM_KNOWLEDGE_SOURCE),
            }
        )
    tables = {
        "nodes.tsv": _table(canonical_header([], True), nodes),
        "edges.tsv": _table(CANONICAL_EDGE_HEADER, (edges[t] for t in sorted(edges))),
        "prefix-map.json": _json(CONTEXT),
    }
    return tables, ids, edges.keys()


def expected_inputs(selection, registry_zip, provider_directory):
    """Authenticate native owner/provenance data and both separately admitted identifier-only snapshots."""
    reviewed, records, receipt, references = load_registry_release(selection)
    audit = SourceAdmission()
    for ref in references.values():
        require(audit.capture(ref["path"])["sha256"] == ref["sha256"], "Native registry input changed")
    raw = audit.capture(registry_zip, retain=True)
    require(digest(raw) == REGISTRY_PIN, "Select the authenticated December registry identifier archive")
    with zipfile.ZipFile(io.BytesIO(raw)) as registry:
        manifest = json.loads(registry.read("manifest.json"))
        owners = {
            r["kgm_id"]: (r["record_mapping_status"], r["owner_record_sha256"])
            for r in _rows(registry.read("registered-ingredients.tsv"))
        }
        external = {
            (r["subject_id"], r["predicate_id"], r["object_id"]): r["sssom_row_sha256"]
            for r in _rows(registry.read("external-mappings.tsv"))
        }
    require(
        owners == {stable_graph_id(k): (v["mapping_status"], v["sha256"]) for k, v in records.items()},
        "Different owner registry",
    )
    directory = safe_root(provider_directory)
    verify_provider(directory, PROVIDER_PIN)
    provider_manifest = audit.read_json(directory / "manifest.json")
    require(
        audit.capture(directory / "manifest.json")["sha256"] == PROVIDER_PIN
        and provider_manifest["release_sha256"] == manifest["release_manifest_sha256"] == receipt["release_sha256"],
        "Provider and registry use different reviewed releases",
    )
    provider_tables = {}
    for name, pin in provider_manifest["files"].items():
        data = audit.capture(directory / name, retain=True)
        require(digest(data) == pin, "Provider table changed during admission")
        provider_tables[name] = data
    populations = {
        r["id"]: r["record_mapping_status"]
        for r in _rows(provider_tables["nodes.tsv"])
        if r["kind"] == "permanent_ingredient"
    }
    require(populations == {k: v[0] for k, v in owners.items()}, "Provider and registry owner states differ")
    provider = {(r["subject"], r["predicate"], r["object"]) for r in _rows(provider_tables["edges.tsv"])}
    native = RegistryGraph(reviewed, records, receipt["native_micro_declarations"])
    tables, ids, edges = graph_tables(native, owners.keys(), external, provider)
    counters = {
        "nodes": len(ids),
        "edges": len(edges),
        "registered_owners": len(owners),
        "active_external": len(external),
        "reviewed_provider_links": len(provider),
    }
    tables["manifest.json"] = _json(
        {
            "profile": "kg-microbe-reviewed-identifier-kgx/v1",
            "counts": counters,
            "registry_sha256": REGISTRY_PIN,
            "provider_manifest_sha256": PROVIDER_PIN,
            "release_sha256": receipt["release_sha256"],
            "members": {name: digest(data) for name, data in tables.items()},
        }
    )
    return tables, ids, edges, audit


def verify_kgx(nodes, edges, ids, triples):
    """Read both real files through KGM's canonical TSV validator and KGX parser; check namespace and closure."""
    from kg_microbe.merge_utils.kgx_source import ProvenancePreservingTransformer, RelationAwareTsvSource
    from kg_microbe.merge_utils.local_context import local_prefix_context

    for file, is_node in ((nodes, True), (edges, False)):
        with file.open(encoding="utf-8", newline="") as stream:
            rows = canonical_tsv_rows(stream, path=file, is_node=is_node)
            actual = Counter(
                row["id"] if is_node else (row["subject"], row["predicate"], row["object"]) for row in rows
            )
        require(actual == Counter(ids if is_node else triples), "Canonical KGX membership differs")
    with local_prefix_context():
        reader = RelationAwareTsvSource(ProvenancePreservingTransformer())
        reader.set_prefix_map(CONTEXT)
        for owner in (i for i in ids if i.startswith("MIM.ingredient:")):
            iri = STABLE_PREFIX + owner.split(":", 1)[1]
            require(
                reader.prefix_manager.expand(owner) == iri and reader.prefix_manager.contract(iri) == owner,
                "Permanent namespace differs",
            )
        require(
            reader.prefix_manager.expand("MIM:0000001") == "http://identifiers.org/mim/0000001",
            "Biomedical namespace differs",
        )
        read_nodes = Counter(row[0] for row in reader.parse(str(nodes), format="tsv"))
        read_edges = Counter((row[0], row[-1]["predicate"], row[1]) for row in reader.parse(str(edges), format="tsv"))
        require(read_nodes == Counter(ids) and read_edges == Counter(triples), "KGX membership differs")
        require(all(s in read_nodes and o in read_nodes for s, _, o in read_edges), "Missing endpoint declaration")


def archive_graph(output, members, ids, triples, audit, *, verify=False):
    """Compare every archive member and verify its staged KGX files before no-clobber publication."""
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        work = Path(temporary)
        staged = output if verify else work / "graph.zip"
        if not verify:
            with zipfile.ZipFile(staged, "x") as zip_output:
                for name, raw in sorted(members.items()):
                    member = zipfile.ZipInfo(name)
                    member.create_system = 3
                    member.external_attr = 0o100644 << 16
                    zip_output.writestr(member, raw, compress_type=zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(staged) as archived:
            require(sorted(archived.namelist()) == sorted(members), "Unexpected graph archive inventory")
            for name, data in members.items():
                require(
                    archived.getinfo(name).file_size == len(data) and archived.read(name) == data,
                    "Archive member differs",
                )
                if name in {"nodes.tsv", "edges.tsv"}:
                    (work / name).write_bytes(data)
        verify_kgx(work / "nodes.tsv", work / "edges.tsv", ids, triples)
        audit.verify()
        if not verify:
            os.link(staged, output)


def main():
    """Build or independently verify the closed December ingredient identifier subgraph."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("registry-selection", "registry-archive", "provider-directory", "archive"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    inputs = expected_inputs(args.registry_selection, args.registry_archive, args.provider_directory)
    archive_graph(args.archive, *inputs, verify=args.verify)


if __name__ == "__main__":
    main()
