"""Verify the December public MIM downloads against the independently admitted native source."""

import csv
import io
import tarfile
from collections import Counter
from pathlib import Path

from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.stable_ingredient_kgx import stable_identifier_uri
from scripts import mim_reviewed_release as release

SSSOM_SHA256 = "1e5357160774064ae652e6494dbc20cc3906a70117019b8be526053847c16ea9"
COMPANION_SHA256 = "a34f256f107a92147cbc081a5dcd2239b514b66be5e8f3541f39aefd1459144c"
SOURCE_COMMIT = "783620bbf7b891aca8e849891b40f255c98f6e98"
SOURCE_SHA256 = "6d2bd025582b894e0db3bfcadc6ac7a6f8b6c83403daa0ae7a41e46978f04260"
PRODUCER_COMMIT = "3d44f8229e58e9d35783473b71ba2435095e088a"
MANIFEST_SHA256 = "9948440dff7f71e883689d5521186b0cf021de36b53755fff745effbeb00c86a"
MINT = "data/ids/mim_id_registry.tsv"
LIFECYCLE = "data/ids/mim_id_lifecycle.tsv"
INNER = "mim-reviewed-sssom.tar.gz"
MANIFEST = "manifest.json"
IDENTITIES = "registered-identities.tsv"
NODES = "mim_nodes.tsv"
EDGES = "mim_edges.tsv"
TABLES = {"ingredient_mappings.sssom.tsv", "withheld_mappings.sssom.tsv", "mapping-dispositions.tsv"}
SSSOM_MEMBERS = TABLES | {MANIFEST, "LICENSE-DATA", "README.md", "SHA256SUMS", "subject-id-migration.tsv"}
COMPANION_MEMBERS = {MANIFEST, INNER, IDENTITIES, NODES, EDGES}
IDENTITY_FIELDS = (
    "mim_id resolver_uri registry_status replaced_by mapping_status ingredient_type ingredient_inventory_categories "
    "ingredient_node source_record owner_sha256 supported_sssom_rows withheld_sssom_rows"
).split()
NODE_FIELDS = (
    "id name category provided_by node_kind source_record record_identifier mapping_status ingredient_type "
    "review_status record_json review_json definition_json reference_labels_json ingredient_inventory_categories"
).split()
EDGE_FIELDS = (
    "id subject predicate object relation primary_knowledge_source provided_by assertion_type source_record "
    "source_position confidence publications metabolic_context reference_scope concentration_value concentration_unit "
    "completeness assertion_method assertion_json"
).split()


def require(condition, message):
    """Fail closed when the public download and its native authority differ."""
    if not condition:
        raise ValueError(message)


def archive_members(path, digest, names):
    """Authenticate a regular download before opening its finite set of regular tar members."""
    path = Path(path)
    require(path.absolute() == path.resolve(strict=True), "Aliased MIM download")
    raw = release._snapshot(path.parent, path.name)
    require(content_sha256(raw) == digest, "Different MIM download SHA-256")
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
        members = archive.getmembers()
        require(len(members) == len(names) and {m.name for m in members} == names, "Different MIM archive members")
        require(all(member.isfile() for member in members), "Nonregular MIM archive member")
        return raw, {member.name: archive.extractfile(member).read() for member in members}


def native_rows(raw, fields):
    """Read the unquoted MIM registry/node dialect with its exact header and record widths."""
    rows = csv.DictReader(io.StringIO(raw.decode(), newline=""), delimiter="\t", quoting=csv.QUOTE_NONE)
    require(rows.fieldnames == fields, "Different native MIM table header")
    for row in rows:
        require(None not in row and None not in row.values(), "Malformed native MIM tabular row")
        yield row


def index_rows(rows, key):
    """Index original declarations without silently dropping duplicate identities."""
    indexed = {}
    for row in rows:
        identifier = row[key]
        require(identifier and identifier not in indexed, "Duplicate or missing MIM identity")
        indexed[identifier] = row
    return indexed


def native_states(ledgers, authority, manifest):
    """Recover the state and replacement of each mint from the already validated original ledgers."""
    for name, field in ((MINT, "registry_sha256"), (LIFECYCLE, "lifecycle_sha256")):
        require(content_sha256(ledgers[name]) == authority[name] == manifest[field], "Different MIM identity ledger")
    mints = index_rows(
        native_rows(ledgers[MINT], "mim_id label_at_minting minted_on status replaced_by".split()), "mim_id"
    )
    states = {identifier: (row["status"], row["replaced_by"]) for identifier, row in mints.items()}
    for event in native_rows(ledgers[LIFECYCLE], "mim_id status replaced_by changed_at reason".split()):
        require(event["mim_id"] in states, "Lifecycle statement for unknown MIM identity")
        states[event["mim_id"]] = (event["status"], event["replaced_by"])
    return states


def released_counts(reviewed, standalone, release_directory, pin):
    """Bind each physical table to its separately admitted loose release and full scientific decisions."""
    raw = standalone[MANIFEST]
    require(
        content_sha256(raw) == reviewed.manifest_sha256 == pin["manifest_sha256"] == MANIFEST_SHA256
        and canonical_json(read_json(raw)) == canonical_json(reviewed.manifest)
        and set(pin["files"]) == TABLES,
        "Different paired MIM mapping selection",
    )
    for name in TABLES | {MANIFEST}:
        require(
            standalone[name] == release._snapshot(release_directory, name), "Different native loose MIM file: " + name
        )
    for name in TABLES:
        require(content_sha256(standalone[name]) == pin["files"][name], "Different native MIM table: " + name)
    _, dispositions = release._table(standalone["mapping-dispositions.tsv"].decode(), "MIM public dispositions")
    require(dispositions == reviewed.disposition_rows, "Different complete MIM disposition rows")
    release._validate_partition(reviewed.supported_rows, reviewed.withheld_rows, dispositions, len(dispositions))
    return Counter((row["subject_id"], row["disposition"]) for row in dispositions)


def owner_rows(identifier, state, owner, counts):
    """Derive the expected registry and optional node row solely from native evidence for one mint."""
    status, replacement = state
    row = dict.fromkeys(IDENTITY_FIELDS, "")
    row.update(
        mim_id=identifier,
        resolver_uri=stable_identifier_uri(identifier),
        registry_status=status,
        replaced_by=replacement,
        ingredient_node="false",
        supported_sssom_rows=str(counts[identifier, "SUPPORTED"]),
        withheld_sssom_rows=str(counts[identifier, "WITHHOLD"]),
    )
    if status != "active":
        require(owner is None, "Inactive registry identity has current native owner")
        return row, None
    require(owner is not None, "Active registry identity lacks original native owner")
    categories = "|".join(sorted(owner.get("inventory_categories", ())))
    material = owner["source_ingredient_type"]
    mapping_status = owner["mapping_status"]
    require(mapping_status in {"MAPPED", "UNMAPPED", "AMBIGUOUS", "REJECTED"}, "Unknown native MIM status")
    require(owner["ingredient_node"] is (mapping_status != "REJECTED"), "Different native node admission")
    row.update(
        mapping_status=mapping_status,
        ingredient_type=material,
        ingredient_inventory_categories=categories,
        source_record=owner["path"],
        owner_sha256=owner["sha256"],
    )
    if mapping_status == "REJECTED":
        return row, None
    row["ingredient_node"] = "true"
    node = dict.fromkeys(NODE_FIELDS, "")
    node.update(
        id=identifier,
        name=owner["label"],
        category="biolink:NamedThing",
        provided_by="MIM:ingredients",
        node_kind="ingredient",
        source_record=owner["path"],
        ingredient_type=material,
        ingredient_inventory_categories=categories,
    )
    return row, node


def verify_owner_rosters(companion, states, owners, counts):
    """Match every registry declaration and all active nodes with their independently read native owners."""
    identities = index_rows(native_rows(companion[IDENTITIES], IDENTITY_FIELDS), "mim_id")
    nodes = index_rows(native_rows(companion[NODES], NODE_FIELDS), "id")
    require(identities.keys() == states.keys(), "Different registered MIM identities")
    require(
        set(owners) == {key for key, (state, _) in states.items() if state == "active"},
        "Different complete native MIM owner roster",
    )
    expected_nodes = set()
    for identifier, state in states.items():
        row, node = owner_rows(identifier, state, owners.get(identifier), counts)
        require(identities[identifier] == row, "Different registered MIM row: " + identifier)
        if node is not None:
            expected_nodes.add(identifier)
            require(nodes.get(identifier) == node, "Different MIM node declaration: " + identifier)
    require(nodes.keys() == expected_nodes, "Different complete MIM node roster")
    return len(nodes)


def verify_pair(sssom_path, companion_path, reviewed, owners, authority, release_directory, pin, *, native_ledgers):
    """Verify both fixed public downloads against the original source without granting any graph assertion."""
    require(
        pin["source_commit"] == SOURCE_COMMIT
        and pin["source_archive"]["sha256"] == SOURCE_SHA256
        and pin["export_recipe"]["id"] == "reviewed_sssom_successor_v1",
        "Different original MIM source edition",
    )
    inner, standalone = archive_members(sssom_path, SSSOM_SHA256, SSSOM_MEMBERS)
    _, companion = archive_members(companion_path, COMPANION_SHA256, COMPANION_MEMBERS)
    require(companion[INNER] == inner, "Different embedded reviewed MIM download")
    manifest = read_json(companion[MANIFEST])
    require(
        manifest["profile"] == "mim-registered-owner-declarations/v1"
        and manifest["scope"] == "complete_registry"
        and manifest["selected_owner"] is None
        and manifest["source_revision"] == PRODUCER_COMMIT
        and manifest["sssom_package_sha256"] == SSSOM_SHA256
        and manifest["canonical_sha256"] == reviewed.source_sha256
        and manifest["sssom_review_sha256"] == reviewed.review_sha256
        and manifest["semantic_graph_review"] == "separate_current_review_required",
        "Different registered-owner edition or scope",
    )
    require(
        manifest["files"] == {n: content_sha256(companion[n]) for n in (IDENTITIES, NODES, EDGES)},
        "Different declaration files",
    )
    require(
        not tuple(native_rows(companion[EDGES], EDGE_FIELDS)) and manifest["graph_edges"] == 0,
        "Unexpected registry edges",
    )
    counts = released_counts(reviewed, standalone, release_directory, pin)
    states = native_states(native_ledgers, authority, manifest)
    node_count = verify_owner_rosters(companion, states, owners, counts)
    for declaration in reviewed.disposition_rows:
        owner = owners[declaration["subject_id"]]
        require(
            (declaration["owner_record"], declaration["owner_record_sha256"]) == (owner["path"], owner["sha256"]),
            "Different mapped MIM owner",
        )
    scientific = {
        "supported": len(reviewed.supported_rows),
        "withhold": len(reviewed.withheld_rows),
        "source": len(reviewed.disposition_rows),
    }
    require(
        manifest["registered_identities"] == len(states)
        and manifest["ingredient_nodes"] == node_count
        and manifest["source_sssom_counts"] == scientific,
        "Different MIM archive counts",
    )
    return {
        "profile": "reviewed-mim-download-pair/v1",
        "sssom_sha256": SSSOM_SHA256,
        "companion_sha256": COMPANION_SHA256,
        "source_commit": SOURCE_COMMIT,
        "sssom_producer_commit": PRODUCER_COMMIT,
        "manifest_sha256": MANIFEST_SHA256,
        "registry_sha256": authority[MINT],
        "lifecycle_sha256": authority[LIFECYCLE],
        "registered_identities": len(states),
        "ingredient_nodes": node_count,
        "source_sssom_counts": scientific,
        "registry_graph_edges": 0,
    }
