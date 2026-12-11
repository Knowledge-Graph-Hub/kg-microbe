"""Authenticate the permanent MIM registry and all official row dispositions."""

import hashlib
import re
import runpy
import tarfile
import tempfile
from collections import Counter
from importlib.resources import files
from pathlib import Path

import yaml
from lxml import etree

from kg_microbe.utils.ingredient_bundle_contract import read_json
from kg_microbe.utils.stable_ingredient_kgx import STABLE_PREFIX
from scripts import mim_conservative_refresh, mim_reviewed_release, mim_successor_release, refresh_reviewed_mim

NATIVE_VALIDATOR = "src/mediaingredientmech/stable_ids.py"
NATIVE_CATEGORY_VALIDATOR = "src/mediaingredientmech/inventory_categories.py"
NATIVE_SCHEMA = "src/mediaingredientmech/schema/mediaingredientmech.yaml"
CLASS_SCHEMA_SHA256 = "746cdf68eb0c5b7aeac116f0877dbe2a4e35154886dce9e4f2d3f9e14471e87e"
LOCAL_POLYMER_SCHEMA_SHA256 = "5d23a1fe91588652321f36317c8894b6699e002e122915e9d1e59d7f3c3e2cfb"
FIRST_CATEGORY_VALIDATOR = "4ac48db9d01e44a75bafbd449b1ed8060f7159477a5a233ab69fac7ef08dea68"
CATEGORY_VALIDATOR_SHA256 = "6c6cc31ed977f896e15861b2fcc60f66fd15cc7eb3ba4eae7ac78840cc5e8a16"
LOCAL_POLYMER_VALIDATOR_SHA256 = "9d8b35f16058df01e29c890e17b1b7e10361827c24b3c703aa25ee123f262e0d"
# Reviewed standalone native implementation. Its only non-stdlib import is PyYAML.
NATIVE_VALIDATOR_SHA256 = "9261173f4a9f5d9ed52f034d5a27308e1a44978aa58a9b47aa5a2294c2ce1e1b"
REGISTRY = "data/ids/mim_id_registry.tsv"
LIFECYCLE = "data/ids/mim_id_lifecycle.tsv"
SOURCE = "mim_registry"
PROFILE = "mimprofile:reviewed-registry/v1"
INVENTORY_CATEGORIES = frozenset({"BIOCHEMICAL_REACTION_SUBSTRATE"})
EXTERNAL = frozenset({"CHEBI", "cas", "mesh", "NCIT", "MICRO", "FOODON", "ENVO", "UBERON", "BTO"})
# Keep each reviewed generation's manifest paired with its own producer archive and recipe.
RELEASE_SHA256 = "686f09628ae60a102af2e7199bf366663d1c90fd2672aa6470a65ad388423579"
ARCHIVE_SHA256 = "27d5a1fa8a21b52e7d4583806f6fd92e7d9fa96f3bafdee316d7de4da2646501"
SUCCESSOR_GENERATION = (
    "9948440dff7f71e883689d5521186b0cf021de36b53755fff745effbeb00c86a",
    "6d2bd025582b894e0db3bfcadc6ac7a6f8b6c83403daa0ae7a41e46978f04260",
)
# Reviewed separately in #2196; never infer registry admission from equal SSSOM bytes.
NATIVE_OWNER_GENERATION = (
    "55f29309edbf171d7c8c47bb3bb63c5689473a36",
    "9948440dff7f71e883689d5521186b0cf021de36b53755fff745effbeb00c86a",
    "c2d80ac150ea1f002b330a5ae4d1392fd6982a4e810b61a9a144ce1082dedc26",
)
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


def native_category_validator(raw, directory):
    """Load the reviewed native implementation for the archive's category evidence."""
    if sha(raw) == FIRST_CATEGORY_VALIDATOR:
        # The first native intake validated event attribution separately through the schema.
        # Use its reviewed successor to apply those same requirements to retained archives.
        raw = files("kg_microbe").joinpath("profiles/mim_inventory_categories.txt").read_bytes()
        require(sha(raw) == CATEGORY_VALIDATOR_SHA256, "Changed historical MIM category validator")
    else:
        require(
            sha(raw) in (CATEGORY_VALIDATOR_SHA256, LOCAL_POLYMER_VALIDATOR_SHA256), "Unreviewed MIM category validator"
        )
    checker = directory / "inventory_categories.py"
    checker.write_bytes(raw)
    return runpy.run_path(str(checker))["validate_inventory_categories"]


def reviewed_inventory_categories(record, validator):
    """Use the original reviewed validator for any generation declaring category evidence."""
    values = inventory_categories(record)
    if validator is None:
        history = record.get("curation_history") or []
        has_evidence = any(
            isinstance(event, dict)
            and ("inventory_category_evidence" in event or event.get("action") == "RECORDED_REACTION_INPUT_CATEGORY")
            for event in history
        )
        require(not (values or has_evidence), "Missing native MIM category validator")
    else:
        validator(record)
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


def registry_records(archive, commit, *, native_ledgers=None):
    """Read only current records and identity ledgers from the authenticated commit archive."""
    root = "MediaIngredientMech-" + commit + "/"
    required = {REGISTRY, LIFECYCLE, NATIVE_VALIDATOR}
    modules_and_ledgers = required | {NATIVE_CATEGORY_VALIDATOR, NATIVE_SCHEMA}
    captured, records, digests = {}, {}, {}
    with tarfile.open(archive, "r|gz") as source:
        for item in source:
            name = item.name.removeprefix(root)
            selected = name in modules_and_ledgers or re.fullmatch(
                r"data/ingredients/(?:mapped|unmapped)/[^/]+\.yaml", name
            )
            if not selected:
                continue
            require(item.name.startswith(root) and item.isfile() and name not in digests, "Invalid registry member")
            raw = source.extractfile(item).read()
            digests[name] = sha(raw)
            if name in modules_and_ledgers:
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
        required <= set(captured) and digests[NATIVE_VALIDATOR] == NATIVE_VALIDATOR_SHA256,
        "Unreviewed MIM registry validator",
    )
    local_polymer_schema = digests.get(NATIVE_SCHEMA) == LOCAL_POLYMER_SCHEMA_SHA256
    require(
        local_polymer_schema == (digests.get(NATIVE_CATEGORY_VALIDATOR) == LOCAL_POLYMER_VALIDATOR_SHA256),
        "Source-defined polymer evidence requires its reviewed native schema and validator together",
    )
    # Never execute input-selected code. The hash above fixes the exact reviewed, zero-sibling-import module.
    with tempfile.TemporaryDirectory(prefix="kgm-mim-registry-") as temporary:
        checker = Path(temporary) / "stable_ids.py"
        checker.write_bytes(captured[NATIVE_VALIDATOR])
        native = runpy.run_path(str(checker))
        category_validator = (
            native_category_validator(captured[NATIVE_CATEGORY_VALIDATOR], Path(temporary))
            if NATIVE_CATEGORY_VALIDATOR in captured
            else None
        )
    registry = native["parse_registry"](captured[REGISTRY], captured[LIFECYCLE])
    native["validate_records"](registry, records)
    owners = {}
    authority = {name: digests[name] for name in sorted(captured.keys() - {NATIVE_SCHEMA})}
    if local_polymer_schema:
        authority[NATIVE_SCHEMA] = digests[NATIVE_SCHEMA]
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
        if native_ledgers is not None:
            owners[record["mim_id"]]["source_ingredient_type"] = record.get("ingredient_type") or ""
            owners[record["mim_id"]]["ingredient_node"] = record["mapping_status"] != "REJECTED"
        categories = reviewed_inventory_categories(record, category_validator)
        if categories:
            owners[record["mim_id"]]["inventory_categories"] = categories
        if record.get("ingredient_type") == "CHEMICAL_CLASS":
            require(
                local_polymer_schema or digests.get(NATIVE_SCHEMA) == CLASS_SCHEMA_SHA256,
                "Unreviewed native chemical class schema",
            )
            authority[NATIVE_SCHEMA] = digests[NATIVE_SCHEMA]
            owners[record["mim_id"]]["ingredient_type"] = "CHEMICAL_CLASS"
    if native_ledgers is not None:
        native_ledgers.update({name: captured[name] for name in (REGISTRY, LIFECYCLE)})
    return owners, authority


def native_owner_generation(pin):
    """Recognize the exact reviewed source edition with native nonrejected owner admission."""
    return (
        pin["export_recipe"]["id"] == mim_successor_release.RECIPE
        and (pin["source_commit"], pin["manifest_sha256"], pin["source_archive"]["sha256"]) == NATIVE_OWNER_GENERATION
    )


def selected_inputs(selector):
    """Resolve the closed, independently pinned ordinary release and its original source archive."""
    raw = selector.read_bytes()
    spec = read_json(raw)
    required = {"release_pin", "release_pin_sha256", "archive", "release"}
    require(
        isinstance(spec, dict) and set(spec) in (required, required | {"download_pair"}),
        "Invalid MIM registry selection",
    )
    pin_path, archive, release = (Path(spec[key]) for key in ("release_pin", "archive", "release"))
    require(
        all(p.is_absolute() and p.resolve(strict=True) == p for p in (pin_path, archive, release)),
        "Unaliased absolute inputs required",
    )
    pin_file = Path(pin_path.parent.name) / pin_path.name
    require(
        pin_file in (refresh_reviewed_mim.PIN_FILE, refresh_reviewed_mim.SUCCESSOR_PIN_FILE),
        "Invalid ordinary pin path",
    )
    require(sha(pin_path.read_bytes()) == spec["release_pin_sha256"], "Reviewed release pin changed")
    pin = refresh_reviewed_mim.load_release_pin(pin_path.parent.parent, pin_file)
    recipe = pin.get("export_recipe", {}).get("id")
    require(
        recipe in (refresh_reviewed_mim.STABLE_RECIPE, mim_successor_release.RECIPE),
        "Stable withdrawal-aware immutable release required",
    )
    require(
        (pin["manifest_sha256"], pin["source_archive"]["sha256"])
        == (SUCCESSOR_GENERATION if recipe == mim_successor_release.RECIPE else (RELEASE_SHA256, ARCHIVE_SHA256))
        or native_owner_generation(pin),
        "Registry scope requires an independently reviewed release generation",
    )
    paths = {
        "registry_selection": selector,
        "registry_release_pin": pin_path,
        "registry_archive": archive,
        "registry_manifest": release / "manifest.json",
    }
    paths.update({"registry_release/" + name: release / name for name in pin["files"]})
    if "download_pair" in spec:
        pair = spec["download_pair"]
        require(
            recipe == mim_successor_release.RECIPE and isinstance(pair, dict) and set(pair) == {"sssom", "companion"},
            "Select both downloads for the reviewed successor edition",
        )
        for kind, raw_path in pair.items():
            require(isinstance(raw_path, str) and raw_path, "Invalid MIM download path")
            path = Path(raw_path)
            require(
                path.is_absolute() and path.resolve(strict=True) == path and path.is_file(),
                "Unaliased MIM download file required",
            )
            paths[f"registry_{kind}_download"] = path
    return pin, archive, release, paths, sha(raw), spec["release_pin_sha256"]


def verify_held_owner(owner, reviewed, hold, recipe):
    """Keep P3556's independent hold through the reviewed change of native record and status."""
    require(
        not any(row["subject_id"] == "MIM:0001438" for row in reviewed.supported_rows),
        "Review the independently held MIM owner before projecting this release",
    )
    if recipe == mim_successor_release.RECIPE:
        path = "data/ingredients/unmapped/L-alpha-Phosphatidylcholine.yaml"
        checksum = "4a0a3a11a53a36eca399af556aefaaae8ffdd271db0cd3222e8e465500ac6d41"
        # The migrated December assertion includes the permanent subject in its complete row hash.
        expected = (
            "1614",
            hold["decision"]["predicate_id"],
            hold["decision"]["object_id"],
            "WITHHOLD",
            path,
            checksum,
            "6ad59107f36e31bab8cc5a439b29f86824c1b909c898b287fd8c8ef86acaf1ac",
        )
        keys = (
            "source_position",
            "predicate_id",
            "object_id",
            "disposition",
            "owner_record",
            "owner_record_sha256",
            "row_sha256",
        )
        decisions = [
            tuple(row[key] for key in keys) for row in reviewed.disposition_rows if row["subject_id"] == "MIM:0001438"
        ]
        require(
            owner["path"] == path
            and owner["sha256"] == checksum
            and owner["mapping_status"] == "UNMAPPED"
            and decisions == [expected],
            "Unreviewed successor transition of the independently held MIM owner",
        )
    else:
        require(
            owner["path"] == hold["decision"]["owner_record"],
            "Review the independently held MIM owner before projecting this release",
        )


def load_registry_release(selector):
    """Bind external decisions to their original native registry owner and exact complete record bytes."""
    pin, archive, directory, paths, selected_sha, pin_sha = selected_inputs(selector)
    broad_owners = {}
    refresh_reviewed_mim.validate_immutable_export(pin, archive, directory, owner_documents=broad_owners)
    reviewed = mim_reviewed_release.validate_reviewed_bundle(
        directory, expected_manifest_sha256=pin["manifest_sha256"], owner_documents=broad_owners
    )
    paired = "registry_sssom_download" in paths
    native_eligibility = native_owner_generation(pin)
    native_ledgers = {} if paired or native_eligibility else None
    owners, authority = registry_records(archive, pin["source_commit"], native_ledgers=native_ledgers)
    hold = mim_conservative_refresh._downstream_hold_policy()
    verify_held_owner(owners["MIM:0001438"], reviewed, hold, pin["export_recipe"]["id"])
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
    if native_eligibility:
        receipt["native_owner_eligibility"] = {
            "profile": "reviewed-nonrejected-native-owners/v1",
            "ingredient_nodes": sum(owner["ingredient_node"] for owner in owners.values()),
            "rejected_owners": sorted(mid for mid, owner in owners.items() if not owner["ingredient_node"]),
        }
    if paired:
        from kg_microbe.transform_utils.mim_registry.download_pair import verify_pair

        pair = verify_pair(
            paths["registry_sssom_download"],
            paths["registry_companion_download"],
            reviewed,
            owners,
            authority,
            directory,
            pin,
            native_ledgers=native_ledgers,
        )
        receipt["download_pair"] = {
            **pair,
            "registry_selection_sha256": selected_sha,
            "release_pin_sha256": pin_sha,
            "source_archive_sha256": hashes["registry_archive"],
        }
        hashes["registry_sssom_download"] = pair["sssom_sha256"]
        hashes["registry_companion_download"] = pair["companion_sha256"]
    bindings = {name: {"path": str(path), "sha256": hashes[name]} for name, path in paths.items()}
    micro = selector.parent.parent / "micro.owl"
    require(micro.resolve(strict=True) == micro, "Unaliased native MICRO source required")
    raw = micro.read_bytes()
    require(sha(raw) == MICRO_SHA256, "Changed December MICRO source")
    receipt["native_micro_declarations"] = micro_declarations(raw, reviewed.supported_rows)
    receipt["native_micro_sha256"] = MICRO_SHA256
    bindings["registry_micro"] = {"path": str(micro), "sha256": MICRO_SHA256}
    return reviewed, owners, receipt, bindings
