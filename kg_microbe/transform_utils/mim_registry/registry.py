"""Authenticate the permanent MIM registry and all official row dispositions."""

import hashlib
import re
import runpy
import tarfile
import tempfile
from collections import Counter
from pathlib import Path

import yaml
from lxml import etree

from kg_microbe.utils.ingredient_bundle_contract import read_json
from kg_microbe.utils.stable_ingredient_kgx import STABLE_PREFIX
from scripts import mim_conservative_refresh, mim_reviewed_release, refresh_reviewed_mim

NATIVE_VALIDATOR = "src/mediaingredientmech/stable_ids.py"
# Reviewed standalone native implementation. Its only non-stdlib import is PyYAML.
NATIVE_VALIDATOR_SHA256 = "9261173f4a9f5d9ed52f034d5a27308e1a44978aa58a9b47aa5a2294c2ce1e1b"
REGISTRY = "data/ids/mim_id_registry.tsv"
LIFECYCLE = "data/ids/mim_id_lifecycle.tsv"
SOURCE = "mim_registry"
PROFILE = "mimprofile:reviewed-registry/v1"
INVENTORY_CATEGORIES = frozenset({"BIOCHEMICAL_REACTION_SUBSTRATE"})
EXTERNAL = frozenset({"CHEBI", "cas", "mesh", "NCIT", "MICRO", "FOODON", "ENVO", "UBERON", "BTO"})
# This initial candidate is qualified only for the independently audited December release.
RELEASE_SHA256 = "686f09628ae60a102af2e7199bf366663d1c90fd2672aa6470a65ad388423579"
ARCHIVE_SHA256 = "27d5a1fa8a21b52e7d4583806f6fd92e7d9fa96f3bafdee316d7de4da2646501"
MICRO_SHA256 = "ef21dbfab755143a9c390ad274d4e1405f344f6a8dbfbd749de09af0b4b54910"


def require(value, message):
    """Reject inconsistent authority, graph content or selection."""
    if not value:
        raise ValueError(message)


def sha(raw):
    """Return the SHA-256 of exact input bytes."""
    return hashlib.sha256(raw).hexdigest()


def inventory_categories(record):
    """Read the optional native material categories from their controlled vocabulary."""
    values = record.get("inventory_categories", [])
    require(
        isinstance(values, list)
        and all(isinstance(value, str) and value in INVENTORY_CATEGORIES for value in values)
        and len(set(values)) == len(values),
        "Invalid native MIM inventory categories",
    )
    return sorted(values)


def reviewed_inventory_categories(record):
    """Require native source and identity evidence for every current material category."""
    values = inventory_categories(record)
    supported = set()
    mapping = record.get("ontology_mapping") or {}
    for event in record.get("curation_history") or []:
        if not isinstance(event, dict) or event.get("action") != "RECORDED_REACTION_INPUT_CATEGORY":
            continue
        evidence = event.get("inventory_category_evidence")
        require(isinstance(evidence, dict), "Missing native inventory category evidence")
        category = evidence.get("category")
        source_id = evidence.get("source_material_id")
        require(
            category == "BIOCHEMICAL_REACTION_SUBSTRATE"
            and evidence.get("source") == "Rhea"
            and evidence.get("source_role") == "reaction_input"
            and isinstance(source_id, str)
            and re.fullmatch(r"[^\s:|]+:[^\s:|]+", source_id)
            and all(
                isinstance(evidence.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", evidence[key])
                for key in ("source_evidence_sha256", "identity_evidence_sha256")
            ),
            "Invalid native inventory category evidence",
        )
        target = mapping.get("ontology_id", "")
        if (
            mapping.get("mapping_quality") == "EXACT_MATCH"
            and target.startswith("CHEBI:")
            and source_id.startswith("CHEBI:")
        ):
            require(target == source_id, "Native category evidence conflicts with the reviewed chemical identity")
        supported.add(category)
    require(set(values) <= supported, "Native inventory category lacks reviewed material evidence")
    return values


def micro_declarations(raw, rows):
    """Bind each selected MICRO endpoint to one original OWL declaration and its released label."""
    standard = "http://purl.obolibrary.org/obo/"
    owl = "{http://www.w3.org/2002/07/owl#}"
    selected = {}
    for row in rows:
        identifier = row["object_id"]
        if not identifier.startswith("MICRO:"):
            continue
        local = identifier.replace(":", "_")
        alternate = standard + "MicrO.owl/" + local
        curated_iri = "original IRI " + alternate + "." in row.get("comment", "")
        iri = (
            alternate
            if curated_iri and row["mapping_justification"] == "semapv:ManualMappingCuration"
            else standard + local
        )
        candidate = (identifier, row["object_label"])
        require(iri not in selected or selected[iri] == candidate, "Inconsistent reviewed MICRO declaration")
        selected[iri] = candidate
    parser = etree.XMLParser(resolve_entities="internal", no_network=True)
    document = etree.fromstring(raw, parser=parser)
    result = {}
    for cls in document.iterfind(owl + "Class"):
        iri = cls.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about")
        if iri not in selected:
            continue
        identifier, label = selected[iri]
        labels = [element.text for element in cls.findall("{http://www.w3.org/2000/01/rdf-schema#}label")]
        require(
            identifier not in result and label and labels == [label] and cls.find(owl + "deprecated") is None,
            "Ambiguous, deprecated or changed native MICRO declaration",
        )
        result[identifier] = {"iri": iri, "label": label}
    require(len(result) == len(selected), "Missing explicitly reviewed native MICRO declaration")
    return result


class RecordLoader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    """Read native YAML scalars without losing duplicate keys."""


RecordLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mim_reviewed_release._yaml_mapping)


def registry_records(archive, commit):
    """Read only current records and identity ledgers from the authenticated commit archive."""
    root = "MediaIngredientMech-" + commit + "/"
    required = {REGISTRY, LIFECYCLE, NATIVE_VALIDATOR}
    captured, records, digests = {}, {}, {}
    with tarfile.open(archive, "r|gz") as source:
        for item in source:
            name = item.name.removeprefix(root)
            selected = name in required or re.fullmatch(r"data/ingredients/(?:mapped|unmapped)/[^/]+\.yaml", name)
            if not selected:
                continue
            require(item.name.startswith(root) and item.isfile() and name not in digests, "Invalid registry member")
            raw = source.extractfile(item).read()
            digests[name] = sha(raw)
            if name in required:
                captured[name] = raw
            else:
                loader = RecordLoader(raw)
                try:
                    record = loader.get_single_data()
                finally:
                    loader.dispose()
                require(isinstance(record, dict), "Registry owner is not a YAML record")
                records[name] = record
    require(
        set(captured) == required and digests[NATIVE_VALIDATOR] == NATIVE_VALIDATOR_SHA256,
        "Unreviewed MIM registry validator",
    )
    # Never execute input-selected code. The hash above fixes the exact reviewed, zero-sibling-import module.
    with tempfile.TemporaryDirectory(prefix="kgm-mim-registry-") as temporary:
        checker = Path(temporary) / "stable_ids.py"
        checker.write_bytes(captured[NATIVE_VALIDATOR])
        native = runpy.run_path(str(checker))
    registry = native["parse_registry"](captured[REGISTRY], captured[LIFECYCLE])
    native["validate_records"](registry, records)
    owners = {}
    for path, record in records.items():
        label = record.get("preferred_term")
        require(
            isinstance(label, str) and label.strip() and not any(c in label for c in "\t\r\n\0"),
            "Invalid MIM owner label",
        )
        owners[record["mim_id"]] = {
            "path": path,
            "sha256": digests[path],
            "label": label,
            "mapping_status": record["mapping_status"],
        }
        categories = reviewed_inventory_categories(record)
        if categories:
            owners[record["mim_id"]]["inventory_categories"] = categories
    return owners, {name: digests[name] for name in sorted(required)}


def selected_inputs(selector):
    """Resolve the closed, independently pinned ordinary release and its original source archive."""
    raw = selector.read_bytes()
    spec = read_json(raw)
    require(set(spec) == {"release_pin", "release_pin_sha256", "archive", "release"}, "Invalid MIM registry selection")
    pin_path, archive, release = (Path(spec[key]) for key in ("release_pin", "archive", "release"))
    require(
        all(p.is_absolute() and p.resolve(strict=True) == p for p in (pin_path, archive, release)),
        "Unaliased absolute inputs required",
    )
    require(
        pin_path.parent.name == "mappings" and pin_path.name == refresh_reviewed_mim.PIN_FILE.name,
        "Invalid ordinary pin path",
    )
    require(sha(pin_path.read_bytes()) == spec["release_pin_sha256"], "Reviewed release pin changed")
    pin = refresh_reviewed_mim.load_release_pin(pin_path.parent.parent)
    require(
        pin.get("export_recipe", {}).get("id") == refresh_reviewed_mim.STABLE_RECIPE,
        "Stable withdrawal-aware immutable release required",
    )
    require(
        (pin["manifest_sha256"], pin["source_archive"]["sha256"]) == (RELEASE_SHA256, ARCHIVE_SHA256),
        "Registry scope requires the independently reviewed December generation",
    )
    paths = {
        "registry_selection": selector,
        "registry_release_pin": pin_path,
        "registry_archive": archive,
        "registry_manifest": release / "manifest.json",
    }
    paths.update({"registry_release/" + name: release / name for name in pin["files"]})
    return pin, archive, release, paths, sha(raw), spec["release_pin_sha256"]


def load_registry_release(selector):
    """Bind external decisions to their original native registry owner and exact complete record bytes."""
    pin, archive, directory, paths, selected_sha, pin_sha = selected_inputs(selector)
    broad_owners = {}
    refresh_reviewed_mim.validate_immutable_export(pin, archive, directory, owner_documents=broad_owners)
    reviewed = mim_reviewed_release.validate_reviewed_bundle(
        directory, expected_manifest_sha256=pin["manifest_sha256"], owner_documents=broad_owners
    )
    owners, authority = registry_records(archive, pin["source_commit"])
    hold = mim_conservative_refresh._downstream_hold_policy()
    require(
        owners["MIM:0001438"]["path"] == hold["decision"]["owner_record"]
        and not any(row["subject_id"] == "MIM:0001438" for row in reviewed.supported_rows),
        "Review the independently held MIM owner before projecting this release",
    )
    for decision in reviewed.disposition_rows:
        owner = owners.get(decision["subject_id"])
        require(
            owner and (owner["path"], owner["sha256"]) == (decision["owner_record"], decision["owner_record_sha256"]),
            "Released decision does not bind the exact active MIM owner",
        )
    hashes = {
        "registry_selection": selected_sha,
        "registry_release_pin": pin_sha,
        "registry_archive": pin["source_archive"]["sha256"],
        "registry_manifest": pin["manifest_sha256"],
    }
    hashes.update({"registry_release/" + name: digest for name, digest in pin["files"].items()})
    for name, member, digest in (
        ("policy", mim_conservative_refresh.HOLD_POLICY, mim_conservative_refresh.HOLD_POLICY_SHA256),
        ("identity", mim_conservative_refresh.IDENTITY_POLICY, hold["identity_policy_sha256"]),
        ("fixture", mim_conservative_refresh.HOLD_FIXTURE, hold["fixture_sha256"]),
        ("review", mim_conservative_refresh.HOLD_REVIEW, hold["review_document_sha256"]),
    ):
        paths["registry_hold/" + name] = member
        hashes["registry_hold/" + name] = digest
    receipt = {
        "source": SOURCE,
        "profile": PROFILE,
        "source_commit": pin["source_commit"],
        "native_authority": authority,
        "selection_sha256": selected_sha,
        "release_sha256": pin["manifest_sha256"],
        "archive_sha256": hashes["registry_archive"],
        "registry_owners": len(owners),
        "registered_owner_mapping_status": dict(Counter(r["mapping_status"] for r in owners.values())),
        "curie_map": {"MIM.ingredient": STABLE_PREFIX},
        "supported": len(reviewed.supported_rows),
        "withheld": len(reviewed.withheld_rows),
        "external_namespaces": sorted(EXTERNAL),
        "production_authorized": False,
        "source_identity_authorized": False,
    }
    bindings = {name: {"path": str(path), "sha256": hashes[name]} for name, path in paths.items()}
    micro = selector.parent.parent / "micro.owl"
    require(micro.resolve(strict=True) == micro, "Unaliased native MICRO source required")
    raw = micro.read_bytes()
    require(sha(raw) == MICRO_SHA256, "Changed December MICRO source")
    receipt["native_micro_declarations"] = micro_declarations(raw, reviewed.supported_rows)
    receipt["native_micro_sha256"] = MICRO_SHA256
    bindings["registry_micro"] = {"path": str(micro), "sha256": MICRO_SHA256}
    return reviewed, owners, receipt, bindings
