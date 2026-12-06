"""Assemble the authenticated December ingredient identifiers into a standalone KGX graph."""

import argparse
import csv
import io
import json
import os
import re
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

from kg_microbe.ingredient_identifier_sources import digest, safe_root
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.reviewed_ingredient_identifiers import verify as verify_provider
from kg_microbe.transform_utils.constants import KNOWLEDGE_ASSERTION, MANUAL_AGENT, MIM_KNOWLEDGE_SOURCE
from kg_microbe.transform_utils.mim_registry.graph import RegistryGraph
from kg_microbe.transform_utils.mim_registry.registry import EXTERNAL, load_registry_release, require
from kg_microbe.utils.graph_schema import CANONICAL_EDGE_HEADER, canonical_header, canonical_tsv_rows
from kg_microbe.utils.ingredient_bundle_contract import read_json
from kg_microbe.utils.stable_ingredient_kgx import ASSERTION_JSON, STABLE_PREFIX, stable_graph_id
from kg_microbe.utils.stable_source_candidate import _git, _head, _path
from kg_microbe.utils.tsv_io import tsv_dict_writer

REGISTRY_PIN = "91925ea2de16236bea1f48068cc593b3c2dfd907dc1f4618ee532815616573b0"
PROVIDER_CATALOG = "kg_microbe/profiles/december_2026_reviewed_mediadive_identifiers.json"
REGISTRY_MEMBERS = {
    "registered-ingredients.tsv",
    "external-mappings.tsv",
    "mapping-decisions.tsv",
    "legacy-to-permanent.tsv",
    "manifest.json",
}
CONTEXT = {"MIM.ingredient": STABLE_PREFIX}
# Preserve the case-sensitive source CURIEs from the December SSSOM and signed MediaDive
# bindings. Biolink supplies the class vocabulary and its InfoRes registry declares the
# provenance namespace. The released v1/v2 archives retain CONTEXT for exact replay.
COMPLETE_CONTEXT = {
    **CONTEXT,
    **{
        prefix: f"http://purl.obolibrary.org/obo/{prefix}_"
        for prefix in ("BTO", "CHEBI", "ENVO", "FOODON", "MICRO", "NCIT", "UBERON")
    },
    "cas": "https://commonchemistry.cas.org/detail?cas_rn=",
    "mesh": "http://id.nlm.nih.gov/mesh/",
    "mediadive.ingredient": "https://mediadive.dsmz.de/ingredient/",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "biolink": "https://w3id.org/biolink/vocab/",
    "infores": "https://w3id.org/biolink/infores/",
}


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


def reviewed_identity_edge(source, owner):
    """Use KGM's native provenance for a manually reviewed MIM source-to-owner identity assertion."""
    return {
        "subject": source,
        "predicate": "skos:exactMatch",
        "object": owner,
        "relation": "skos:exactMatch",
        "primary_knowledge_source": MIM_KNOWLEDGE_SOURCE,
        "knowledge_level": KNOWLEDGE_ASSERTION,
        "agent_type": MANUAL_AGENT,
    }


def graph_tables(native, owners, external, provider, *, reviewed_sources=()):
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
        edges[(source, predicate, owner)] = reviewed_identity_edge(source, owner)
    ids = owners | set(reviewed_sources) | {s for s, _, _ in edges} | {o for _, _, o in edges}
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


def committed_catalog(path, audit):
    """Read a catalog from the exact ongoing Git revision and bind its bytes through publication."""
    root = Path(__file__).resolve().parents[1]
    revision = audit.capture_resolution(_head, root)
    raw = audit.capture(_path(root, path), retain=True)
    require(raw == _git(root, "show", revision + ":" + path), "Changed versioned provider catalog")
    return read_json(raw)


def provider_catalog(registry_release, audit):
    """Bind the MediaDive catalog in this checkout to the selected official registry and release."""
    catalog = committed_catalog(PROVIDER_CATALOG, audit)
    require(
        isinstance(catalog, dict)
        and set(catalog)
        == {"profile", "registry_sha256", "release_sha256", "original_manifest_sha256", "additional_manifests_sha256"}
        and catalog["profile"] == "kg-microbe-december-reviewed-mediadive-catalog/v1"
        and catalog["registry_sha256"] == REGISTRY_PIN
        and catalog["release_sha256"] == registry_release,
        "Different provider catalog scope or release",
    )
    additional = catalog["additional_manifests_sha256"]
    require(isinstance(additional, list), "Invalid provider catalog manifest list")
    original = catalog["original_manifest_sha256"]
    pins = [original, *additional]
    require(
        all(isinstance(pin, str) and re.fullmatch(r"[0-9a-f]{64}", pin) for pin in pins)
        and len(pins) == len(set(pins)),
        "Invalid or duplicated provider catalog manifest",
    )
    return original, set(pins)


def provider_products(directories, owner_statuses, registry_release, audit, approved):
    """Authenticate enrolled profiles and require one registry and disjoint decisions and observations."""
    packages, sources, edges, positions = {}, set(), set(), set()
    require(directories, "Select at least one reviewed provider identifier profile")
    for path in directories:
        directory = safe_root(path)
        manifest_file = directory / "manifest.json"
        pin = audit.capture(manifest_file)["sha256"]
        require(pin in approved and pin not in packages, "Unenrolled or repeated provider identifier profile")
        raw = audit.capture(manifest_file, retain=True)
        verify_provider(directory, pin)
        manifest = json.loads(raw)
        require(manifest["release_sha256"] == registry_release, "Provider and registry use different reviewed releases")
        files = {"manifest.json": raw}
        for name, expected in manifest["files"].items():
            data = audit.capture(directory / name, retain=True)
            require(digest(data) == expected, "Provider table changed during admission")
            files[name] = data
        populations = {
            r["id"]: r["record_mapping_status"]
            for r in _rows(files["nodes.tsv"])
            if r["kind"] == "permanent_ingredient"
        }
        require(populations == owner_statuses, "Provider and registry owner states differ")
        reviewed = {r["source"] for r in _rows(files["decisions.tsv"])}
        require(sources.isdisjoint(reviewed), "Repeated or conflicting provider decision")
        observations = {r["ordinary_edge_row"] for r in _rows(files["occurrences.tsv"])}
        require(positions.isdisjoint(observations), "Original provider observation occurs in several reviews")
        positions.update(observations)
        sources.update(reviewed)
        edges.update((r["subject"], r["predicate"], r["object"]) for r in _rows(files["edges.tsv"]))
        packages[pin] = files
    return packages, sources, edges, len(positions)


def expected_inputs(selection, registry_zip, provider_directory, *, complete_prefixes=False, audit=None):
    """Authenticate the native owner data and independently admitted identifier-only snapshots."""
    reviewed, records, receipt, references = load_registry_release(selection)
    audit = audit if audit is not None else SourceAdmission()
    for ref in references.values():
        require(audit.capture(ref["path"])["sha256"] == ref["sha256"], "Native registry input changed")
    require(
        audit.capture(registry_zip)["sha256"] == REGISTRY_PIN,
        "Select the authenticated December registry identifier archive",
    )
    raw = audit.capture(registry_zip, retain=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as registry:
        require(
            sorted(registry.namelist()) == sorted(REGISTRY_MEMBERS), "Unexpected registry identifier archive inventory"
        )
        registry_files = {name: registry.read(name) for name in REGISTRY_MEMBERS}
        manifest = json.loads(registry_files["manifest.json"])
        owners = {
            r["kgm_id"]: (r["record_mapping_status"], r["owner_record_sha256"])
            for r in _rows(registry_files["registered-ingredients.tsv"])
        }
        external = {
            (r["subject_id"], r["predicate_id"], r["object_id"]): r["sssom_row_sha256"]
            for r in _rows(registry_files["external-mappings.tsv"])
        }
    require(
        owners == {stable_graph_id(k): (v["mapping_status"], v["sha256"]) for k, v in records.items()},
        "Different owner registry",
    )
    require(manifest["release_manifest_sha256"] == receipt["release_sha256"], "Registry release differs")
    directories = (provider_directory,) if isinstance(provider_directory, (str, Path)) else provider_directory
    original, approved = provider_catalog(receipt["release_sha256"], audit)
    packages, sources, provider, occurrences = provider_products(
        directories, {k: v[0] for k, v in owners.items()}, receipt["release_sha256"], audit, approved
    )
    native = RegistryGraph(reviewed, records, receipt["native_micro_declarations"])
    tables, ids, edges = graph_tables(native, owners.keys(), external, provider, reviewed_sources=sources)
    if complete_prefixes:
        declared = reviewed.supported_metadata["curie_map"]
        require(
            all(declared.get(key) == COMPLETE_CONTEXT[key] for key in (*EXTERNAL, "skos"))
            and declared.get("MIM") == STABLE_PREFIX,
            "Graph namespace differs from the signed external SSSOM",
        )
        tables["prefix-map.json"] = _json(COMPLETE_CONTEXT)
    counters = {
        "nodes": len(ids),
        "edges": len(edges),
        "registered_owners": len(owners),
        "active_external": len(external),
        "reviewed_provider_links": len(provider),
    }
    metadata = {
        "profile": "kg-microbe-reviewed-identifier-kgx/v1",
        "counts": counters,
        "registry_sha256": REGISTRY_PIN,
        "release_sha256": receipt["release_sha256"],
    }
    if packages.keys() == {original} and not complete_prefixes:
        metadata["provider_manifest_sha256"] = original
    else:
        metadata["profile"] = (
            "kg-microbe-reviewed-identifier-kgx/v3" if complete_prefixes else "kg-microbe-reviewed-identifier-kgx/v2"
        )
        metadata["provider_manifests_sha256"] = sorted(packages)
        counters.update(
            reviewed_provider_decisions=len(sources),
            withheld_provider_decisions=len(sources) - len(provider),
            original_provider_occurrences=occurrences,
        )
        for name, data in registry_files.items():
            tables[f"registry/{name}"] = data
        for pin, files in packages.items():
            for name, data in files.items():
                tables[f"providers/{pin}/{name}"] = data
    metadata["members"] = {name: digest(data) for name, data in tables.items()}
    tables["manifest.json"] = _json(metadata)
    return tables, ids, edges, audit


def verify_kgx(nodes, edges, ids, triples, *, context=CONTEXT):
    """Read both real files through KGM's canonical TSV validator and KGX parser; check namespace and closure."""
    from kg_microbe.merge_utils.kgx_source import ProvenancePreservingTransformer, RelationAwareTsvSource
    from kg_microbe.merge_utils.local_context import local_prefix_context

    complete = "cas" in context
    terms = set(ids)
    for file, is_node in ((nodes, True), (edges, False)):
        with file.open(encoding="utf-8", newline="") as stream:
            actual = Counter()
            for row in canonical_tsv_rows(stream, path=file, is_node=is_node):
                actual[row["id"] if is_node else (row["subject"], row["predicate"], row["object"])] += 1
                if complete:
                    fields = (
                        ("category", "provided_by")
                        if is_node
                        else ("predicate", "relation", "primary_knowledge_source")
                    )
                    for field in fields:
                        terms.update(value for value in row[field].split("|") if value)
        require(actual == Counter(ids if is_node else triples), "Canonical KGX membership differs")
    with local_prefix_context():
        reader = RelationAwareTsvSource(ProvenancePreservingTransformer())
        require(context.get("MIM.ingredient") == STABLE_PREFIX, "Permanent namespace differs")
        if complete:
            # TSVSource overlays retain uppercase MESH aliases from the ambient model.
            # Install the archive's complete map on this reader so contraction keeps case.
            reader.prefix_manager.set_prefix_map(context)
        else:
            reader.set_prefix_map(context)
        for identifier in terms:
            prefix, _, local = identifier.partition(":")
            require(not complete or (local and prefix in context), "Undeclared KGX term namespace")
            if prefix in context:
                iri = context[prefix] + local
                require(
                    reader.prefix_manager.expand(identifier, fallback=False) == iri
                    and reader.prefix_manager.contract(iri, fallback=False) == identifier,
                    f"Selected identifier namespace differs for {identifier}",
                )
        require(
            reader.prefix_manager.expand("MIM:0000001") == "http://identifiers.org/mim/0000001"
            and reader.prefix_manager.contract("http://identifiers.org/mim/0000001") == "MIM:0000001",
            "Biomedical namespace differs",
        )
        read_nodes = Counter(row[0] for row in reader.parse(str(nodes), format="tsv"))
        read_edges = Counter((row[0], row[-1]["predicate"], row[1]) for row in reader.parse(str(edges), format="tsv"))
        require(read_nodes == Counter(ids) and read_edges == Counter(triples), "KGX membership differs")
        require(all(s in read_nodes and o in read_nodes for s, _, o in read_edges), "Missing endpoint declaration")


def selected_context(output, legacy, complete, audit, *, verify=False, legacy_prefixes=False):
    """Choose the current write format or recognize a previous exact namespace table during verification."""
    if not verify:
        return legacy if legacy_prefixes else complete
    audit.capture(output)
    candidates = [legacy] if legacy_prefixes else [legacy, complete]
    encoded = {_json(context): context for context in candidates}
    with zipfile.ZipFile(output) as archived:
        info = archived.getinfo("prefix-map.json")
        require(info.file_size in {len(raw) for raw in encoded}, "Unexpected archived prefix-map size")
        with archived.open(info) as stream:
            raw = stream.read(info.file_size + 1)
    require(raw in encoded, "Archived identifier prefix map differs")
    return encoded[raw]


def archive_graph(output, members, ids, triples, audit, *, verify=False, context=CONTEXT):
    """Compare every archive member and verify its staged KGX files before no-clobber publication."""
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        work = Path(temporary)
        staged = output if verify else work / "graph.zip"
        if verify:
            audit.capture(output)
        if not verify:
            with zipfile.ZipFile(staged, "x") as zip_output:
                for name, raw in sorted(members.items()):
                    member = zipfile.ZipInfo(name)
                    member.create_system = 3
                    member.external_attr = 0o100644 << 16
                    zip_output.writestr(member, raw, compress_type=zipfile.ZIP_DEFLATED)
        with staged.open("rb") as archive_file, zipfile.ZipFile(archive_file) as archived:
            opened = os.fstat(archive_file.fileno())
            require(sorted(archived.namelist()) == sorted(members), "Unexpected graph archive inventory")
            for name, data in members.items():
                info = archived.getinfo(name)
                require(info.file_size == len(data), "Archive member differs")
                with archived.open(info) as stream:
                    require(stream.read(len(data) + 1) == data, "Archive member differs")
                if name == "prefix-map.json":
                    require(read_json(data) == context, "Archived identifier prefix map differs")
                if name in {"nodes.tsv", "edges.tsv"}:
                    (work / name).write_bytes(data)
        verify_kgx(work / "nodes.tsv", work / "edges.tsv", ids, triples, context=context)
        audit.verify()
        if verify:
            require(os.path.samestat(opened, output.stat()), "Verified archive locator changed")
        else:
            os.link(staged, output)


def main():
    """Build or independently verify the closed December ingredient identifier subgraph."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("registry-selection", "registry-archive", "archive"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--provider-directory", type=Path, action="append", required=True)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--legacy-prefixes", action="store_true", help="Reproduce the original v1/v2 namespace table")
    args = parser.parse_args()
    audit = SourceAdmission()
    context = selected_context(
        args.archive, CONTEXT, COMPLETE_CONTEXT, audit, verify=args.verify, legacy_prefixes=args.legacy_prefixes
    )
    inputs = expected_inputs(
        args.registry_selection,
        args.registry_archive,
        args.provider_directory,
        complete_prefixes=context == COMPLETE_CONTEXT,
        audit=audit,
    )
    archive_graph(args.archive, *inputs, verify=args.verify, context=context)


if __name__ == "__main__":
    main()
