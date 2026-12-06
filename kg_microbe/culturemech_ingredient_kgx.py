"""Extend an authenticated December ingredient graph with an independently enrolled CultureMech identity result."""

import argparse
import io
import re
import zipfile
from collections import Counter
from pathlib import Path

from kg_microbe.ingredient_identifier_sources import digest
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.reviewed_ingredient_identifiers import FIELDS as PROVIDER_FIELDS
from kg_microbe.reviewed_ingredient_identifiers import OWNER, STATUSES
from kg_microbe.reviewed_ingredient_kgx import (
    COMPLETE_CONTEXT,
    CONTEXT,
    REGISTRY_MEMBERS,
    REGISTRY_PIN,
    _json,
    _rows,
    _table,
    archive_graph,
    committed_catalog,
    reviewed_identity_edge,
    selected_context,
)
from kg_microbe.transform_utils.constants import MIM_KNOWLEDGE_SOURCE
from kg_microbe.transform_utils.mim_registry.registry import RELEASE_SHA256, require
from kg_microbe.utils.graph_schema import CANONICAL_EDGE_HEADER, canonical_header
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, read_json
from kg_microbe.utils.stable_source_conservation import CM_PREFIX

PROFILE = "kg-microbe-reviewed-culturemech-identifier-graph/v1"
CM_RESULT = "kg-microbe-reviewed-culturemech-ingredient-identifiers/v1"
CM_CONTEXT = {
    **CONTEXT,
    CM_PREFIX.removesuffix(
        ":"
    ): "https://culturebotai.github.io/MediaIngredientMech/source-material-reference/v1/culturemech/",
}
COMPLETE_CM_CONTEXT = {**COMPLETE_CONTEXT, **CM_CONTEXT}
COMPLETE_PROFILE = "kg-microbe-reviewed-culturemech-identifier-graph/v2"
CATALOG = "kg_microbe/profiles/december_2026_culturemech_identifier_graph.json"
SCIENTIFIC_HASHES = {"target_sha256", "entry_sha256", "primary_sha256", "skeptic_sha256"}
DECISION_FIELDS = SCIENTIFIC_HASHES | {
    "source_id",
    "source_position",
    "owner",
    "disposition",
    "historical_disposition",
    "observation_count",
    "observation_hashes",
}


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _select(catalog, base_pin, result_pin):
    """Require independent, versioned admission for the base graph, native source, and transition authority."""
    require(
        isinstance(catalog, dict)
        and set(catalog)
        == {"profile", "registry_sha256", "release_sha256", "base_graph_archives_sha256", "culturemech_results"}
        and catalog["profile"] == PROFILE
        and catalog["registry_sha256"] == REGISTRY_PIN
        and catalog["release_sha256"] == RELEASE_SHA256,
        "Different CultureMech graph catalog or release",
    )
    base = catalog["base_graph_archives_sha256"]
    require(
        isinstance(base, list) and all(_hash(pin) for pin in base) and len(base) == len(set(base)) and base_pin in base,
        "Unenrolled base ingredient graph",
    )
    entries = catalog["culturemech_results"]
    require(isinstance(entries, list), "Invalid CultureMech catalog")
    selected = {}
    for item in entries:
        require(
            isinstance(item, dict)
            and set(item) == {"result_sha256", "native_manifest_sha256", "transition_ledger_sha256", "producer_commit"}
            and all(_hash(item[key]) for key in ("result_sha256", "native_manifest_sha256", "transition_ledger_sha256"))
            and isinstance(item["producer_commit"], str)
            and re.fullmatch(r"[0-9a-f]{40}", item["producer_commit"])
            and item["result_sha256"] not in selected,
            "Invalid or repeated CultureMech enrollment",
        )
        selected[item["result_sha256"]] = item
    require(result_pin in selected, "Unenrolled CultureMech identity result")
    return selected[result_pin]


def _decisions(result, enrollment, owners):
    """Check native decisions, observation multiplicities, transition provenance, and every active edge."""
    require(
        isinstance(result, dict)
        and set(result)
        == {
            "profile",
            "production_authorized",
            "native_manifest_sha256",
            "registry_release_sha256",
            "transition_ledger_sha256",
            "counts",
            "decisions",
            "edges",
        }
        and result["profile"] == CM_RESULT
        and result["production_authorized"] is False
        and result["registry_release_sha256"] == RELEASE_SHA256
        and all(result[k] == enrollment[k] for k in ("native_manifest_sha256", "transition_ledger_sha256")),
        "Different CultureMech source profile, release or transition ledger",
    )
    require(isinstance(result["decisions"], list) and result["decisions"], "Empty CultureMech source scope")
    sources, positions, accepted, observations = set(), set(), set(), 0
    for row in result["decisions"]:
        require(isinstance(row, dict) and set(row) == DECISION_FIELDS, "Unexpected CultureMech decision fields")
        source, position, owner = row["source_id"], row["source_position"], row["owner"]
        require(
            isinstance(source, str)
            and source.startswith(CM_PREFIX)
            and _hash(source[len(CM_PREFIX) :])
            and source not in sources
            and type(position) is int
            and position > 0
            and position not in positions
            and all(_hash(row[key]) for key in SCIENTIFIC_HASHES)
            and row["primary_sha256"] != row["skeptic_sha256"]
            and row["historical_disposition"] in ("SUPPORTED", "WITHHOLD"),
            "Invalid or conflicting CultureMech transition evidence",
        )
        require(
            isinstance(row["observation_hashes"], list)
            and type(row["observation_count"]) is int
            and row["observation_count"] == len(row["observation_hashes"])
            and all(_hash(h) for h in row["observation_hashes"]),
            "Invalid CultureMech observation evidence",
        )
        if row["disposition"] == "SUPPORTED":
            require(isinstance(owner, str) and owner in owners, "Unknown registered CultureMech owner")
            accepted.add((source, "skos:exactMatch", owner))
        else:
            require(row["disposition"] == "WITHHOLD" and owner is None, "Invalid withheld CultureMech transition")
        sources.add(source)
        positions.add(position)
        observations += row["observation_count"]
    edges = result["edges"]
    require(
        isinstance(edges, list)
        and all(
            isinstance(row, dict)
            and set(row) == {"subject", "predicate", "object"}
            and all(isinstance(value, str) for value in row.values())
            for row in edges
        ),
        "Invalid CultureMech edge fields",
    )
    actual = Counter((row["subject"], row["predicate"], row["object"]) for row in edges)
    require(actual == Counter(accepted), "CultureMech edges differ from supported source decisions")
    counts = result["counts"]
    require(
        isinstance(counts, dict)
        and all(type(n) is int for n in counts.values())
        and counts == {"reconciled_binding_transitions": len(sources), "transition_occurrences": observations},
        "CultureMech transition counts differ",
    )
    return sources, accepted, observations


def _read_base(raw):
    """Read the enrolled upstream graph and retain its complete registry and provider evidence."""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        manifest = read_json(archive.read("manifest.json"))
        pins = manifest.get("provider_manifests_sha256")
        require(
            isinstance(pins, list) and pins and all(_hash(pin) for pin in pins) and len(pins) == len(set(pins)),
            "Invalid original provider scopes",
        )
        inventory = {"nodes.tsv", "edges.tsv", "prefix-map.json"} | {"registry/" + name for name in REGISTRY_MEMBERS}
        inventory.update(f"providers/{pin}/{name}" for pin in pins for name in ("manifest.json", *PROVIDER_FIELDS))
        require(
            manifest["profile"] in {"kg-microbe-reviewed-identifier-kgx/v2", "kg-microbe-reviewed-identifier-kgx/v3"}
            and manifest["registry_sha256"] == REGISTRY_PIN
            and manifest["release_sha256"] == RELEASE_SHA256
            and set(manifest["members"]) == inventory
            and sorted(archive.namelist()) == sorted(["manifest.json", *inventory]),
            "Unexpected original ingredient graph or release",
        )
        members = {name: archive.read(name) for name in manifest["members"]}
        require(
            all(digest(data) == manifest["members"][name] for name, data in members.items()),
            "Original ingredient graph member changed",
        )
        for pin in pins:
            directory = f"providers/{pin}/"
            provider = members[directory + "manifest.json"]
            require(
                digest(provider) == pin
                and read_json(provider)["files"]
                == {name: digest(members[directory + name]) for name in PROVIDER_FIELDS},
                "Changed original provider identifiers",
            )
        members["base-identifier-manifest.json"] = archive.read("manifest.json")
    return manifest, members


def assemble(base, source, *, complete_prefixes=False, audit=None):
    """Use only the approved portable identifier ZIP and the exact canonical native CultureMech result bytes."""
    audit = audit if audit is not None else SourceAdmission()
    catalog = committed_catalog(CATALOG, audit)
    base_pin = audit.capture(base)["sha256"]
    result_pin = audit.capture(source)["sha256"]
    enrollment = _select(catalog, base_pin, result_pin)
    raw = audit.capture(source, retain=True)
    cm = read_json(raw)
    require(raw == canonical_json(cm) + b"\n", "Noncanonical native CultureMech result")
    manifest, members = _read_base(audit.capture(base, retain=True))
    legacy_base = manifest["profile"] == "kg-microbe-reviewed-identifier-kgx/v2"
    require(
        read_json(members["prefix-map.json"]) == (CONTEXT if legacy_base else COMPLETE_CONTEXT),
        "Different original identifier prefix map",
    )
    require(complete_prefixes or legacy_base, "Legacy output requires a legacy MediaDive base")
    members["base-identifier-prefix-map.json"] = members["prefix-map.json"]
    members["prefix-map.json"] = _json(COMPLETE_CM_CONTEXT if complete_prefixes else CM_CONTEXT)
    registry = read_json(members["registry/manifest.json"])
    require(
        registry["release_manifest_sha256"] == RELEASE_SHA256
        and registry["members"]
        == {name: digest(members["registry/" + name]) for name in REGISTRY_MEMBERS - {"manifest.json"}},
        "Different owner registry release or tables",
    )
    owner_rows = list(_rows(members["registry/registered-ingredients.tsv"]))
    owners = {row["kgm_id"] for row in owner_rows}
    require(
        len(owners) == len(owner_rows) == registry["counts"]["registry_owners"]
        and all(OWNER.fullmatch(row["kgm_id"]) and row["record_mapping_status"] in STATUSES for row in owner_rows),
        "Invalid registered owner declarations",
    )
    nodes = {r["id"]: r for r in _rows(members["nodes.tsv"])}
    edges = {(r["subject"], r["predicate"], r["object"]): r for r in _rows(members["edges.tsv"])}
    require(
        owners <= nodes.keys()
        and len(owners) == manifest["counts"]["registered_owners"]
        and len(nodes) == manifest["counts"]["nodes"]
        and len(edges) == manifest["counts"]["edges"]
        and all(s in nodes and o in nodes for s, _, o in edges)
        and members["nodes.tsv"] == _table(canonical_header([], True), (nodes[i] for i in sorted(nodes)))
        and members["edges.tsv"] == _table(CANONICAL_EDGE_HEADER, (edges[t] for t in sorted(edges))),
        "Incomplete original owner declarations",
    )
    sources, supported, observations = _decisions(cm, enrollment, owners)
    require(sources.isdisjoint(nodes), "CultureMech source already appears in the base graph")
    for identifier in sources:
        nodes[identifier] = {"id": identifier, "category": "biolink:NamedThing", "provided_by": MIM_KNOWLEDGE_SOURCE}
    for triple in supported:
        edges[triple] = reviewed_identity_edge(triple[0], triple[2])
    members["nodes.tsv"] = _table(canonical_header([], True), (nodes[i] for i in sorted(nodes)))
    members["edges.tsv"] = _table(CANONICAL_EDGE_HEADER, (edges[t] for t in sorted(edges)))
    members["culturemech/reviewed-identifiers.json"] = raw
    counts = {
        **manifest["counts"],
        "nodes": len(nodes),
        "edges": len(edges),
        "culturemech_reviewed_sources": len(sources),
        "culturemech_supported_links": len(supported),
        "culturemech_withheld_sources": len(sources) - len(supported),
        "culturemech_observations": observations,
    }
    members["manifest.json"] = _json(
        {
            "profile": COMPLETE_PROFILE if complete_prefixes else PROFILE,
            "production_authorized": False,
            "registry_sha256": REGISTRY_PIN,
            "release_sha256": RELEASE_SHA256,
            "base_graph_sha256": base_pin,
            "culturemech_result": enrollment,
            "counts": counts,
            "members": {name: digest(data) for name, data in members.items()},
        }
    )
    return members, nodes.keys(), edges.keys(), audit


def main():
    """Build or read back a new isolated KGX archive using the versioned release catalog."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "culturemech-identifiers", "archive"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument(
        "--legacy-prefixes", action="store_true", help="Reproduce the original v1 archive with a v2 MediaDive base"
    )
    args = parser.parse_args()
    audit = SourceAdmission()
    context = selected_context(
        args.archive, CM_CONTEXT, COMPLETE_CM_CONTEXT, audit, verify=args.verify, legacy_prefixes=args.legacy_prefixes
    )
    inputs = assemble(
        args.base, args.culturemech_identifiers, complete_prefixes=context == COMPLETE_CM_CONTEXT, audit=audit
    )
    archive_graph(args.archive, *inputs, verify=args.verify, context=context)


if __name__ == "__main__":
    main()
