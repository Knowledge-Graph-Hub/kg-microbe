"""Read the authenticated December ingredient reviews and locate their original observations."""

import hashlib
import json
import re
from pathlib import Path

from kg_microbe.transform_utils.mim_registry.registry import require
from kg_microbe.utils.graph_schema import canonical_tsv_rows
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, read_json
from kg_microbe.utils.stable_ingredient_kgx import stable_graph_id
from kg_microbe.utils.stable_source_candidate import REGISTERED_OWNER_CONTRACT, StableSourceCandidate

PACKAGES = {
    "mediadive-1977-2024": (
        "a33b02a5f1787fb1b010b8df00d638c51c811a1847e3db63bc85d84376a6769e",
        {"mediadive.ingredient:1977", "mediadive.ingredient:2024"},
    ),
    "mediadive-1315": (
        "08d40211ab71394e12d25b12b9d93db3035b8f1d865140675f16b2bc068030ec",
        {"mediadive.ingredient:1315"},
    ),
    "mediadive-2364": (
        "a9343479e8c207bea9dd790523c5731247f54f6afc8b367c815f1c854b4c95e9",
        {"mediadive.ingredient:2364"},
    ),
}
ORDINARY = {
    "nodes.tsv": "ad522f2857bb5069a14f8c5fff80b696d2103a11fc901cac141351bf1f899ef9",
    "edges.tsv": "495957b8c4b0866bd1295aeaef6b93607171652454d4aa29d246afc8bbfe8e90",
    "source_finalization.json": "5e073c131f40b60ce153feaa560af483247c7b2bd17eaad5e456fa87a1777856",
}
PROVIDER = "5b136571fa52fb2a698069d6ce7117717bb6eb4c572fa3b9a6af167e7d054e63"


def digest(raw):
    """Return the SHA-256 of the exact bytes."""
    return hashlib.sha256(raw).hexdigest()


def safe_root(value):
    """Require an existing, unaliased directory."""
    path = Path(value)
    require(path.is_absolute() and path.resolve(strict=True) == path and path.is_dir(), "Invalid input directory")
    return path


def external_partition(manifest, directory, registry, audit):
    """Match the native release manifest and every external data member to the standalone registry."""
    for name in (
        "manifest.json",
        "ingredient_mappings.sssom.tsv",
        "withheld_mappings.sssom.tsv",
        "mapping-dispositions.tsv",
    ):
        member = "external-" + name
        key = "registry_manifest" if name == "manifest.json" else "registry_release/" + name
        require(
            audit.capture(directory / member)["sha256"] == manifest["files"][member] == registry[key]["sha256"],
            "Different external release",
        )


def package_decisions(scope, option, registry, audit):
    """Validate the original signed product by invoking the normal KGM native candidate reader."""
    expected, ids = PACKAGES[scope]
    require(
        set(option) == {"directory", "manifest_sha256"} and option["manifest_sha256"] == expected,
        "Unexpected scientific package",
    )
    candidate = StableSourceCandidate.reload(safe_root(option["directory"]), manifest_sha256=expected)
    require(candidate.selection["contract"] == REGISTERED_OWNER_CONTRACT, "Registered owner contract required")
    native_pin = candidate.selection["source_output"]["manifest_sha256"]
    manifest = read_json(audit.capture(candidate.source_output / "manifest.json", retain=True))
    require(audit.capture(candidate.source_output / "manifest.json")["sha256"] == native_pin, "Changed source manifest")
    external_partition(manifest, candidate.source_output, registry, audit)
    # The native reader regenerates all report/decision bytes and independently
    # verifies a one-to-one supported source claim through the standard projector.
    candidate.graph_rows()
    decisions = candidate.payload()["source_decisions"]
    require(
        len(decisions) == len(ids) and {row["payload"]["source_id"] for row in decisions} == ids,
        "Changed reviewed scope",
    )
    return [(row, manifest, native_pin) for row in decisions]


def verified_record_hashes(raw, candidates, expected):
    """Verify all original records at their immutable one-based physical array positions."""
    found = {}
    for solution, data in raw.items():
        for index, record in enumerate(data.get("recipe") or []):
            identifier = "mediadive.ingredient:" + str(record.get("compound_id"))
            if identifier not in candidates:
                continue
            locator = f"mediadive.solution:{solution}#recipe/{index + 1}"
            require(locator in expected and locator not in found, "Unexpected original provider occurrence")
            origin, _, actual, native = expected[locator]
            require(origin == identifier and record == actual, "Different original provider record")
            if "original_provider_pointer" in native:
                require(
                    native["original_provider_pointer"] == f"/{solution}/recipe/{index}",
                    "Original provider pointer changed",
                )
            found[locator] = digest(canonical_json(record))
    require(expected.keys() == found.keys(), "Missing original provider occurrence")
    return found


def material_coordinates(media, provider_override, cases, audit):
    """Verify current declaration and occurrence coordinates using original source rows and raw provider bytes."""
    for name, pin in ORDINARY.items():
        require(audit.capture(media / name)["sha256"] == pin, "Wrong ordinary MediaDive input")
    marker = audit.read_json(media / "source_finalization.json")
    source = marker["consumed_inputs"]["mediadive_solutions"]
    require(source["sha256"] == PROVIDER, "Wrong provider generation")
    source_path = Path(provider_override or source["path"])
    require(source_path.is_absolute() and source_path.resolve(strict=True) == source_path, "Aliased provider file")
    require(audit.capture(source_path)["sha256"] == PROVIDER, "Changed provider generation")
    raw = audit.read_json(source_path)
    candidates = {case["payload"]["source_id"]: case["payload"] for case, _, _ in cases}
    require(len(candidates) == len(cases), "Source selected in multiple reviews")
    expected = {}
    for identifier, payload in candidates.items():
        for occurrence in payload["occurrences"]:
            row = occurrence["row"]
            locator = row.get("source_locator") or row.get("original_assertion")
            require(
                locator not in expected and row["source_id"] == identifier, "Duplicate or misbound source occurrence"
            )
            require(
                (row.get("original_input_sha256") or row.get("original_provider_sha256")) == PROVIDER,
                "Different native provider generation",
            )
            expected[locator] = identifier, occurrence["position"], json.loads(row["source_record_json"]), row
    found = verified_record_hashes(raw, candidates, expected)
    declared = {}
    with (media / "nodes.tsv").open(encoding="utf-8", newline="") as stream:
        for pos, row in enumerate(canonical_tsv_rows(stream, path=media / "nodes.tsv", is_node=True), 1):
            identifier = row["id"]
            if identifier not in candidates:
                continue
            require(identifier not in declared, "Duplicate ordinary provider declaration")
            original = candidates[identifier]["source_row"]
            if "complete_physical_node_json" in original:
                declared_row = json.loads(original["complete_physical_node_json"])
                require(int(original["ordinary_node_row"]) == pos, "Ordinary node coordinate changed")
            else:
                historical = json.loads(original["current_graph_node_rows_json"])
                require(len(historical) == 1, "Ambiguous native provider declaration")
                declared_row = historical[0]["row"]
            require(dict(row) == declared_row, "Different ordinary provider declaration")
            declared[identifier] = pos
    require(declared.keys() == candidates.keys(), "Missing ordinary provider declaration")
    graph = {}
    with (media / "edges.tsv").open(encoding="utf-8", newline="") as stream:
        for pos, row in enumerate(canonical_tsv_rows(stream, path=media / "edges.tsv", is_node=False), 1):
            identifier = row["object"]
            if (
                identifier not in candidates
                or row["predicate"] != "biolink:has_part"
                or not row["subject"].startswith("mediadive.solution:")
            ):
                continue
            locator = row["source_assertion_id"]
            require(locator in expected and locator not in graph, "Unexpected ordinary occurrence")
            origin, native_position, record, native = expected[locator]
            require(
                origin == identifier
                and locator.startswith(row["subject"] + "#recipe/")
                and json.loads(row["source_record"]) == record,
                "Different current provider occurrence",
            )
            if "ordinary_edge_json" in native:
                require(
                    int(native["ordinary_edge_row"]) == pos and json.loads(native["ordinary_edge_json"]) == row,
                    "Changed complete ordinary occurrence",
                )
            require(type(native_position) is int and native_position > 0, "Invalid native occurrence position")
            graph[locator] = (
                identifier,
                native_position,
                declared[identifier],
                pos,
                found[locator],
                digest(canonical_json(row)),
            )
    require(graph.keys() == expected.keys(), "Missing ordinary occurrence")
    return sorted(graph.values())


def decision_rows(cases, owners):
    """Produce only identifier decisions and cryptographic evidence references."""
    decisions, edges = [], []
    for decision, manifest, pin in cases:
        payload = decision["payload"]
        source, status = payload["source_id"], decision["disposition"]
        require(
            re.fullmatch(r"mediadive\.ingredient:[1-9][0-9]*", source) and status in {"SUPPORTED", "WITHHOLD"},
            "Unexpected source or disposition",
        )
        require(type(payload["source_position"]) is int and payload["source_position"] > 0, "Invalid source coordinate")
        require(digest(canonical_json(payload)) == decision["payload_sha256"], "Different scientific target")
        owner = ""
        if status == "SUPPORTED":
            owner = payload["mim_id"]
            require(
                owner in owners
                and decision["binding"]["subject_id"] == source
                and decision["binding"]["object_id"] == owner
                and decision["binding"]["predicate_id"] == "skos:exactMatch",
                "Unknown provider-to-owner binding",
            )
            record = owners[owner]
            require(
                record["path"] == payload["owner_record"]
                and record["sha256"] == payload["owner_record_sha256"]
                and record["mapping_status"] == payload["mapping_status"],
                "Different current owner",
            )
            owner = stable_graph_id(owner)
            edges.append((source, "skos:exactMatch", owner))
        roles = [manifest["inputs"][decision[role]["reference"]["path"]] for role in ("primary", "skeptic")]
        pins = [pin, decision["payload_sha256"], digest(canonical_json(decision)), *roles]
        require(
            all(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) for value in pins),
            "Invalid scientific evidence digest",
        )
        decisions.append((source, status, owner, payload["source_position"], *pins))
    return sorted(decisions), sorted(edges)
