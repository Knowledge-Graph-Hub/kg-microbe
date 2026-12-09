"""Check the December ordinary ingredient endpoints against original occurrences and enrolled identity reviews."""

import csv
import io
import tarfile
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

import yaml

from kg_microbe.merge_utils import source_participation
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.constants import HAS_PART, MEDIADIVE, PRIMARY_KNOWLEDGE_SOURCE_COLUMN, RELATION_COLUMN
from kg_microbe.transform_utils.mediadive import input_manifest, nested_material, recipe_identity
from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive import material_coordinates as material
from kg_microbe.transform_utils.mediadive import reviewed_ingredient as jcm
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.transform_utils.mim_registry.graph import external_target
from kg_microbe.transform_utils.mim_registry.registry import LIFECYCLE, REGISTRY, load_registry_release, require
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.stable_ingredient_kgx import stable_graph_id
from kg_microbe.utils.stable_source_candidate import _head

PROFILE = "ordinary-ingredient-release-1985/v1"
COORDINATE_PROFILE = "ordinary-ingredient-release-1985/water-coordinates-v1"
COMBINED_COORDINATE_PROFILE = "ordinary-ingredient-release-1985/water-coordinates-v2"
IRON_COORDINATE_PROFILE = "ordinary-ingredient-release-1985/water-and-ferrous-coordinates-v1"
MATERIAL_COORDINATE_PROFILE = "ordinary-ingredient-release-1985/water-ferrous-and-material-coordinates-v1"
INPUT_MANIFEST_PROFILE = "ordinary-ingredient-release-1985/reviewed-ingredient-inputs-v1"
SOURCE_PROFILES = {
    PROFILE: jcm.PROFILE,
    COORDINATE_PROFILE: water.PROFILE,
    COMBINED_COORDINATE_PROFILE: water.COMBINED_PROFILE,
    IRON_COORDINATE_PROFILE: iron.PROFILE,
    MATERIAL_COORDINATE_PROFILE: material.PROFILE,
    INPUT_MANIFEST_PROFILE: input_manifest.PROFILE,
}
INVENTORY = {
    "aggregate.json": "7360f1fed5daee50d0baae54d16ceceeda8ad5fb0f458a9b8713554e2be636cb",
    "material-source-status.tsv": "762a3c63e0ae63340265da0c0736b14caf10ef8750a1f73c9b9bb2345ede30f4",
}
ORIGINAL = {
    "mediadive_media_list": "454a3d3b5061bd2347f9520dafe2746a50e830611cb8753eb7e8ea4f9bde12f0",
    "mediadive_media_detailed": "82a7d02a5a85378d6acaa535c5d4e07a2fe3ede5c5cb743bee0892eed738bb81",
    "mediadive_solutions": jcm.PINS["mediadive_solutions"],
    "mediadive_compounds": "5401db0bc697249c9b2b0ad0b950fd3c2b7629f0cdd10c7feaf1e40b0a3a4729",
}
OWNER_SHA256 = "a820f607100c9a3767065d463e60a647ceca3caf4f5a66455452459a188a3a8b"
SOURCE_REVISION = "783620bbf7b891aca8e849891b40f255c98f6e98"
ROOT = Path(__file__).resolve().parents[1]
CANONICAL_CONFIG = "926c238e577931db06f6674ec96bdf0d85d185a7bcc5028ed6f5bde293d5d1d2"
ACCEPTED = {"reviewed_permanent_mim", "reviewed_exact_same_material"}


def captured(guard, path, expected):
    """Use one immutable snapshot for digest validation and parsing."""
    data = guard.capture(path, retain=True)
    require(content_sha256(data) == expected, "Different enrolled input: " + str(path))
    return data


def typed_inventory(guard, directory):
    """Read all typed producer/source keys; retain each original material scope separately."""
    data = {name: captured(guard, directory / name, sha) for name, sha in INVENTORY.items()}
    aggregate = read_json(data["aggregate.json"])
    require(aggregate["source_table_sha256"] == INVENTORY["material-source-status.tsv"], "Different source table")
    scopes = defaultdict(Counter)
    media = set()
    rows = csv.DictReader(io.StringIO(data["material-source-status.tsv"].decode()), delimiter="\t")
    for row in rows:
        scopes[row["producer"]][row["material_scope"]] += 1
        if row["producer"] == "MediaDive" and row["material_scope"] == "medium_ingredient":
            media.add(row["source_id"])
    require(sum(sum(counts.values()) for counts in scopes.values()) == aggregate["source_keys"], "Incomplete inventory")
    return scopes, media


def original_occurrences(guard, marker):
    """Rebuild direct materials and nested preparation references from the original bulk data."""
    items = {}
    for role in recipe_identity.RAW_ROLES:
        snapshot = marker["consumed_inputs"][role]
        require(snapshot["sha256"] == ORIGINAL[role], "Different native source role " + role)
        items[role] = read_json(captured(guard, Path(snapshot["path"]), ORIGINAL[role]))
    policy = read_json(captured(guard, recipe_identity.POLICY, recipe_identity.POLICY_SHA256))
    index = recipe_identity._index(policy, *(items[role] for role in recipe_identity.RAW_ROLES))
    return index["occurrences"]


def endpoints(stream, original, nested_positions=None, material_seen=None):
    """Match every ingredient edge by original location, subject and complete source record."""
    found = {}
    native_seen = set()
    material_seen = set() if material_seen is None else material_seen
    require(not material_seen, "Nested material census must start from an empty observation set")
    for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
        locator = row.get("source_assertion_id", "")
        if nested_positions is not None and nested_positions.observe_material(row, material_seen):
            source_locator = locator.removesuffix(nested_material.SUFFIX)
            raw = original.get(source_locator)
            stock = nested_positions.for_locator(source_locator)
            require(
                raw is not None
                and stock is not None
                and recipe_identity.nested_identifier(raw) == stock.source_id
                and content_sha256(canonical_json(raw)) == stock.record_sha(source_locator),
                "Nested material assertion differs from its original ingredient occurrence",
            )
            continue
        if nested_positions is None:
            nested_material.reject_unselected(row)
        else:
            nested_positions.observe_native(row, native_seen)
        ingredient = row["subject"].startswith("mediadive.solution:") and row["predicate"] == "biolink:has_part"
        if locator not in original and not ingredient:
            continue
        require(row.get("source_record") and locator, "MediaDive recipe edge lost its original occurrence")
        raw = read_json(row["source_record"].encode())
        require(
            ingredient
            and locator in original
            and locator not in found
            and locator.split("#")[0] == row["subject"]
            and canonical_json(raw) == canonical_json(original[locator]),
            "Changed, extra or duplicate original occurrence",
        )
        require(
            row.get(RELATION_COLUMN) == HAS_PART and row.get(PRIMARY_KNOWLEDGE_SOURCE_COLUMN) == f"infores:{MEDIADIVE}",
            "Changed ingredient relation or primary knowledge source",
        )
        found[locator] = row["object"]
    require(found.keys() == original.keys(), "Missing original ingredient occurrence")
    if nested_positions is not None:
        by_source = {stock.source_id: set() for stock in nested_positions.enrollments()}
        for locator, raw in original.items():
            if raw.get("solution_id") is not None:
                observations = by_source.get(recipe_identity.nested_identifier(raw))
                if observations is not None:
                    observations.add(content_sha256(locator.encode()))
        require(
            native_seen == material_seen == set(nested_positions.keys())
            and all(stock.keys() == by_source[stock.source_id] for stock in nested_positions.enrollments()),
            "Missing or extra nested material ingredient occurrences",
        )
    return found


def checked_endpoints(raw, expected, original, nested_positions, material_seen=None):
    """Verify the physical graph bytes during the same pass that credits ingredient positions."""
    with jcm._GraphBytes(raw) as binary, io.TextIOWrapper(binary, encoding="utf-8", newline="") as stream:
        actual = endpoints(stream, original, nested_positions, material_seen)
        observed = binary.counted.summary()
        require(
            expected.get("sha256") == observed["sha256"]
            and expected.get("bytes") == observed["bytes"]
            and all(observed.get(key) == value for key, value in expected.items()),
            "Changed physical ingredient census edge input",
        )
    return actual


def nested_mixture_summary(records, actual, material_seen=()):
    """Count original child references and their independently observed whole-material assertions."""
    children = Counter()
    parents = set()
    missing = set()
    endpoints_by_position = {}
    reviewed = Counter()
    for locator, item in records.items():
        if item["cohort"] != "nested":
            continue
        child = item["target"]
        require(actual[locator] == child, "Nested ingredient endpoint differs from original solution identity")
        endpoints_by_position[locator] = child
        if material_seen and content_sha256(locator.encode()) in material_seen:
            require(item["child_status"] == "present", "Nested material references a missing child definition")
            reviewed[child] += 1
        children[child] += 1
        parents.add(item["parent"])
        if item["child_status"] == "missing":
            missing.add(child)
    require(sum(reviewed.values()) == len(material_seen), "Nested material observation has no original position")
    return {
        "source_solution_ids": len(children),
        "referencing_parent_solution_ids": len(parents),
        "occurrences": len(endpoints_by_position),
        "source_solution_ids_with_definition": len(children) - len(missing),
        "missing_child_ids": sorted(missing),
        "missing_child_occurrences": sum(children[child] for child in missing),
        "reviewed_whole_material_occurrences": len(material_seen),
        "unverified_whole_material_occurrences": len(endpoints_by_position) - len(material_seen),
        **({"reviewed_occurrences_by_source_solution": dict(sorted(reviewed.items()))} if reviewed else {}),
        "occurrences_by_source_solution": dict(sorted(children.items())),
        "occurrence_endpoint_sha256": content_sha256(canonical_json(sorted(endpoints_by_position.items()))),
    }


def endpoint_kind(target):
    """Describe the emitted identifier independently of its eligibility for identity credit."""
    if target.startswith("mediadive.ingredient:"):
        return "provider"
    if target.startswith(("kgmicrobe.compound:", "kgmicrobe.ingredient:")):
        return "kg_local"
    if target.startswith("MIM.ingredient:"):
        return "permanent_mim"
    return "external"


def identity_status(source_review, target, exact, eligible_owners=None):
    """Accept only an occurrence-bound whole-material owner or its supported exact target."""
    if source_review is None:
        return "missing_current_source_identity_review"
    if eligible_owners is not None and source_review not in eligible_owners:
        return "reviewed_owner_outside_ingredient_roster"
    if target == source_review:
        return "reviewed_permanent_mim"
    if (source_review, target) in exact and external_target(target):
        return "reviewed_exact_same_material"
    return "endpoint_lacks_reviewed_identity"


def unambiguous_exact(supported, withheld):
    """Exclude every held or nonexact owner/target pair even if an exact row also exists."""
    exact, ineligible = set(), set()
    for row in supported:
        pair = (stable_graph_id(row["subject_id"]), row["object_id"])
        if row["predicate_id"] == "skos:exactMatch":
            exact.add(pair)
        else:
            ineligible.add(pair)
    for row in withheld:
        ineligible.add((stable_graph_id(row["subject_id"]), row["object_id"]))
    return exact - ineligible


def summarize(
    original,
    actual,
    ledger,
    exact,
    coordinates=None,
    iron_positions=None,
    material_positions=None,
    *,
    eligible_owners=None,
):
    """Count every original ingredient position and preserve unresolved cases for curation."""
    table = Counter()
    for locator, target in actual.items():
        raw = original[locator]
        provider = "mediadive.ingredient:" + str(raw["compound_id"])
        owner = None
        if locator in ledger:
            jcm.verify_occurrence(ledger, locator, raw)
            owner = jcm.OWNER
        if coordinates is not None and raw["compound_id"] == 4:
            expected = water.target(coordinates, locator, raw)
            water.require(expected == target, "ingredient census differs from native coordinate decision")
            owner = expected if expected == water.OWNER else None
        if iron_positions is not None and raw["compound_id"] == 12:
            owner = iron.owner_at(iron_positions, locator, raw, target)
        if material_positions is not None:
            selected_material = material_positions.for_source(provider)
            if selected_material is not None:
                owner = selected_material.owner_at(locator, raw, target)
        table[(provider, target, endpoint_kind(target), identity_status(owner, target, exact, eligible_owners))] += 1
    rows = [
        dict(source_id=key[0], endpoint=key[1], emitted_kind=key[2], identity_evidence=key[3], occurrences=n)
        for key, n in sorted(table.items())
    ]
    by_kind, by_status = defaultdict(set), defaultdict(set)
    counts = Counter(dict.fromkeys(sorted(ACCEPTED), 0))
    kind_counts = Counter()
    outstanding = set()
    for row in rows:
        by_kind[row["emitted_kind"]].add(row["source_id"])
        by_status[row["identity_evidence"]].add(row["source_id"])
        counts[row["identity_evidence"]] += row["occurrences"]
        kind_counts[row["emitted_kind"]] += row["occurrences"]
        if row["identity_evidence"] not in ACCEPTED:
            outstanding.add(row["source_id"])
    all_ids = {row["source_id"] for row in rows}
    summary = {
        "source_ids": len(all_ids),
        "source_ids_fully_accepted": len(all_ids - outstanding),
        "source_ids_with_outstanding_occurrences": len(outstanding),
        "occurrences": len(original),
        "source_ids_by_emitted_kind": {k: len(v) for k, v in by_kind.items()},
        "occurrences_by_emitted_kind": dict(kind_counts),
        "source_ids_by_identity_evidence": {k: len(by_status[k]) for k in counts},
        "occurrences_by_identity_evidence": dict(counts),
    }
    return summary, rows


def _archive_evidence(
    path,
    original,
    actual,
    expected_profile=jcm.PROFILE,
    ingredient_manifest_sha=None,
    *,
    download_pair=None,
    nested_positions=None,
):
    """Check the physical archive's original-key/endpoint table without inferring other producers' coverage."""
    if path is None:
        return "unverified", None
    with tarfile.open(path, "r:gz") as archive:
        manifest = read_json(archive.extractfile("manifest.json").read())
        require(
            canonical_json(manifest["provenance"].get("mim_download_pair")) == canonical_json(download_pair),
            "Archived MIM download pair differs from the selected registry",
        )
        require(
            manifest["provenance"]["source_finalization"] == {"required": True, "diagnostic_opt_out": False},
            "Diagnostic archive cannot satisfy production acceptance",
        )
        require(len(archive.getnames()) == len(set(archive.getnames())), "Duplicate archive member")
        names = [name for name in manifest["members"] if name.endswith("_edges.tsv")]
        require(len(names) == 1, "Expected one physical destination edge table")
        if expected_profile == input_manifest.PROFILE:
            reviews = [
                q["reviewed_ingredient"]
                for q in manifest["provenance"]["source_qualifications"]
                if q.get("source") == "mediadive"
                and q.get("participation") == "graph_input"
                and "reviewed_ingredient" in q
            ]
            require(len(reviews) == 1, "Expected one archived MediaDive ingredient input selection")
            descriptor = reviews[0].get("ingredient_input_manifest", {})
            name = names[0].removesuffix("_edges.tsv") + "_mim_material_input_manifest.json"
            require(
                descriptor == {"file": name, "sha256": ingredient_manifest_sha},
                "Archived ingredient input selection differs",
            )
            raw_manifest = archive.extractfile(name).read()
            require(
                content_sha256(raw_manifest) == ingredient_manifest_sha, "Changed physical ingredient input manifest"
            )
            input_manifest.document(raw_manifest)
        with archive.extractfile(names[0]) as raw:
            if nested_positions is not None:
                observed = checked_endpoints(raw, manifest["members"][names[0]], original, nested_positions)
            else:
                with io.TextIOWrapper(raw, encoding="utf-8", newline="") as stream:
                    observed = endpoints(stream, original)
            require(observed == actual, "Archived ingredient endpoints differ from source")
    jcm.verify_archive(path, names[0].removesuffix("_edges.tsv"), expected_profile, ingredient_manifest_sha)
    return "mediadive_occurrences_match", manifest["provenance"]


def archive_result(
    path,
    original,
    actual,
    expected_profile=jcm.PROFILE,
    ingredient_manifest_sha=None,
    *,
    download_pair=None,
    nested_positions=None,
):
    """Report the existing source occurrence result independently of whole-build participation."""
    return _archive_evidence(
        path,
        original,
        actual,
        expected_profile,
        ingredient_manifest_sha,
        download_pair=download_pair,
        nested_positions=nested_positions,
    )[0]


def final_archive_blockers(participation, manifest_selection):
    """Return outstanding final-build proof while preserving a successful source occurrence readback."""
    if participation == "verified_complete_build_inputs":
        return []
    blockers = ["final_archive_ingredient_occurrences_unverified"]
    if manifest_selection is None:
        blockers.append("caller_selected_build_input_manifest_required")
    return blockers


def verify_material_registry(reviewed, owners, registry_receipt, exact, enrollment=None):
    """Authenticate the selected permanent owner and original held row in the census's own registry release."""
    enrollment = enrollment or material.MATERIAL
    require(
        registry_receipt["release_sha256"] == reviewed.manifest_sha256 == iron.MANIFEST_SHA
        and owners.get(enrollment.native_owner, {}).get("sha256") == enrollment.owner_sha
        and stable_graph_id(enrollment.native_owner) == enrollment.graph_owner
        and (enrollment.graph_owner, enrollment.held["object"]) not in exact,
        "Different material registry, owner or formal external hold",
    )
    material.verify_held(reviewed.supported_rows, reviewed.withheld_rows, reviewed.disposition_rows, enrollment)


def verify_nested_registry(positions, reviewed, owners, registry_receipt):
    """Check the stock declaration against both selected MIM downloads and the native owner."""
    pair = registry_receipt.get("download_pair") or {}
    external_subjects = {row["subject_id"] for row in reviewed.disposition_rows}
    for stock in positions.enrollments():
        owner = owners.get(stock.native_owner, {})
        require(
            pair.get("sssom_sha256") == stock.sssom_sha
            and pair.get("companion_sha256") == stock.companion_sha
            and owner.get("ingredient_node") is True
            and owner.get("source_ingredient_type") == "STOCK_SOLUTION"
            and owner.get("sha256") == stock.owner_sha
            and stable_graph_id(stock.native_owner) == stock.owner
            and stock.native_owner not in external_subjects,
            "Different nested stock owner, release pair or external assertions",
        )


def nested_manifest_evidence(doc, positions):
    """Match every stock role and packet to the enrollment, preserving the release's report shape."""
    entries = input_manifest.nested_entries(doc) if doc else ()
    require(bool(entries) == (positions is not None), "Nested material selection and native positions disagree")
    if not entries:
        return {}, set()
    roles = {entry["role"] for entry in entries}
    require(
        len(positions.enrollments()) == len(entries) == len(roles),
        "Different nested material roster in selected manifest",
    )
    for entry in entries:
        stock = positions.for_source(entry["source_id"])
        require(
            stock is not None
            and entry["native_owner"] == stock.native_owner
            and entry["role"] == stock.role
            and doc["artifacts"][stock.role]["sha256"] == stock.packet_sha,
            "Different nested material source, owner or packet in selected manifest",
        )
    return {key: doc[key] for key in ("nested_stock", "nested_stocks") if key in doc}, roles


def manifest_evidence(profile, snapshots, guard, reviewed, registry_receipt, positions, nested_positions=None):
    """Match the selected build manifest to the provider, registry and actual consumed ingredient artifacts."""
    doc = input_manifest.read_recorded(profile, snapshots, guard)
    nested, nested_roles = nested_manifest_evidence(doc, nested_positions)
    if doc is None:
        return {}
    enrollments = positions.enrollments() if positions is not None else ()
    by_compound = {e.compound_id: asdict(e) for e in enrollments}
    entries = doc["materials"]
    require(
        bool(entries)
        and len(entries) == len(by_compound) == len(enrollments)
        and all(
            {key: value for key, value in entry.items() if key not in {"role", "release_role"}}
            == by_compound.get(entry["compound_id"])
            for entry in entries
        ),
        "Ingredient input manifest and authenticated material positions disagree",
    )
    native = registry_receipt["native_authority"]
    actual_release = {
        "mim_revision": registry_receipt["source_commit"],
        "manifest_sha256": reviewed.manifest_sha256,
        "archive_sha256": snapshots[iron.RELEASE_ROLE]["sha256"],
        "source_archive_sha256": registry_receipt["archive_sha256"],
        "registry_sha256": native[REGISTRY],
        "lifecycle_sha256": native[LIFECYCLE],
        "canonical_sha256": reviewed.source_sha256,
        "mapping_review_sha256": reviewed.review_sha256,
    }
    require(
        doc["release"] == actual_release and actual_release["manifest_sha256"] == registry_receipt["release_sha256"],
        "Ingredient input manifest and reopened MIM release or registry disagree",
    )
    roles = set(water.coverage_roles(profile)) | set(iron.selected_roles(profile, snapshots)) | nested_roles
    for entry in entries:
        roles.update((entry["role"], input_manifest.release_role(entry)))
    require(doc["artifacts"].keys() == roles, "Ingredient input manifest and selected native artifact roster disagree")
    bodies = {role: guard.capture(Path(snapshots[role]["path"]), retain=True) for role in {*roles, input_manifest.ROLE}}
    input_manifest.verify_bodies(bodies)
    return {
        "ingredient_input_manifest": {
            "sha256": snapshots[input_manifest.ROLE]["sha256"],
            "source": doc["source"],
            "release": actual_release,
            "provider_inputs": doc["provider_inputs"],
            "artifacts": doc["artifacts"],
            "materials": entries,
            **nested,
        }
    }


def validate_selection(config, config_path, sources):
    """Reject partial, diagnostic or unrelated source selections for a production ingredient check."""
    from kg_microbe.merge_utils.merge_kg import _source_filename_at_original_location

    require(
        not sources and not config["configuration"].get("allow_unfinalized_sources"),
        "A complete strict merge is required",
    )
    graph = config["merged_graph"]
    canonical = (ROOT / "merge.yaml").read_bytes()
    require(content_sha256(canonical) == CANONICAL_CONFIG, "Different enrolled ordinary merge roster")
    roster = yaml.safe_load(canonical)["merged_graph"]["source"]
    ordinary = [(key, value) for key, value in graph["source"].items() if key != "mim_registry"]
    require(ordinary == list(roster.items()), "Incomplete or altered ordinary producer roster")
    require(
        "mediadive" in graph["source"]
        and graph["destination"]
        and all(d.get("compression") == "tar.gz" for d in graph["destination"].values()),
        "Missing ordinary MediaDive or full archive destination",
    )
    names = graph["source"]["mediadive"]["input"]["filename"]
    paths = [Path(_source_filename_at_original_location(name, config_path.resolve().parent)) for name in names]
    require(
        len(paths) == 2
        and {p.name for p in paths} == {"nodes.tsv", "edges.tsv"}
        and paths[0].parent == paths[1].parent,
        "Select both actual MediaDive graph members",
    )
    return paths[0].parent


def assess(selection_path, *, archive=None, expected_source=None, staged_build_manifest=None):
    """Authenticate this successor's inputs, census its emitted ingredients and disclose outstanding scope."""
    guard = SourceAdmission()
    selector = read_json(guard.capture(selection_path, retain=True))
    fields = {"profile", "inventory", "mediadive", "registry"}
    if selector.get("profile") == INPUT_MANIFEST_PROFILE:
        fields.add("ingredient_input_manifest_sha256")
    require(
        set(selector) - {"build_input_manifest"} == fields and selector["profile"] in SOURCE_PROFILES,
        "Wrong ingredient release selection",
    )
    source, inventory, registry = (
        Path(selector[name]).resolve(strict=True) for name in ("mediadive", "inventory", "registry")
    )
    require(
        expected_source is None or source == expected_source.resolve(strict=True),
        "Selected graph differs from production source",
    )
    scopes, inventory_media = typed_inventory(guard, inventory)
    marker = guard.capture(source / "source_finalization.json", retain=True)
    report = read_json(marker)
    source_profile = SOURCE_PROFILES[selector["profile"]]
    require(
        report["source"] == "mediadive"
        and report["producer_native_inputs"].get("reviewed_ingredient_profile") == source_profile,
        "Missing selected native MediaDive profile",
    )
    for role, expected in jcm.PINS.items():
        snap = report["consumed_inputs"][role]
        require(
            snap["sha256"] == expected and guard.capture(Path(snap["path"]))["sha256"] == expected,
            "Wrong source or resolver input " + role,
        )
    ledger = jcm.positions(captured(guard, jcm.FILES[jcm.LEDGER_ROLE], jcm.PINS[jcm.LEDGER_ROLE]))
    for name in ("nodes.tsv", "edges.tsv"):
        require(
            guard.capture(source / name)["sha256"] == report["members"][name]["sha256"], "Changed physical graph member"
        )
    coordinates = water.read_recorded(source_profile, report["consumed_inputs"], guard)
    iron_positions = iron.read_recorded(source_profile, report["consumed_inputs"], guard)
    material_positions = material.read_recorded(source_profile, report["consumed_inputs"], guard)
    nested_positions = nested_material.read_recorded(source_profile, report["consumed_inputs"], guard)
    jcm.verify_directory(source, ledger, coordinates, iron_positions, material_positions, nested_positions)
    records = original_occurrences(guard, report)
    all_original = {loc: item["raw"] for loc, item in records.items()}
    material_seen = set()
    with (source / "edges.tsv").open("rb") as raw:
        all_actual = checked_endpoints(
            raw, report["members"]["edges.tsv"], all_original, nested_positions, material_seen
        )
    nested = nested_mixture_summary(records, all_actual, material_seen)
    original = {loc: raw for loc, raw in all_original.items() if raw.get("compound_id") is not None}
    actual = {loc: all_actual[loc] for loc in original}
    require(
        {"mediadive.ingredient:" + str(raw["compound_id"]) for raw in original.values()} == inventory_media,
        "Typed source IDs differ from the original selected population",
    )
    reviewed, owners, registry_receipt, bindings = load_registry_release(registry)
    require(
        registry_receipt["source_commit"] == SOURCE_REVISION and owners["MIM:0002625"]["sha256"] == OWNER_SHA256,
        "Changed MIM source review owner or registry",
    )
    for name, binding in bindings.items():
        require(
            guard.capture(Path(binding["path"]))["sha256"] == binding["sha256"], "Changed bound registry input " + name
        )
    exact = unambiguous_exact(reviewed.supported_rows, reviewed.withheld_rows)
    if coordinates is not None:
        require(
            owners[water.NATIVE_OWNER]["sha256"] == water.OWNER_SHA
            and any(
                row["subject_id"] == water.NATIVE_OWNER
                and row["object_id"] == water.HELD
                and row["predicate_id"] == "skos:exactMatch"
                for row in reviewed.withheld_rows
            )
            and (water.OWNER, water.HELD) not in exact,
            "Water owner or formal external hold differs",
        )
    if iron_positions is not None:
        iron.require(
            registry_receipt["release_sha256"] == reviewed.manifest_sha256 == iron.MANIFEST_SHA
            and owners[iron.NATIVE_OWNER]["sha256"] == iron.OWNER_SHA
            and (iron.OWNER, iron.EXTERNAL) in exact,
            "different selected registry, owner or unambiguous exact mapping",
        )
        iron.verify_exact(reviewed.supported_rows, reviewed.withheld_rows, reviewed.disposition_rows)
    if material_positions is not None:
        for enrollment in material_positions.enrollments():
            verify_material_registry(reviewed, owners, registry_receipt, exact, enrollment)
    if nested_positions is not None:
        verify_nested_registry(nested_positions, reviewed, owners, registry_receipt)
    input_evidence = manifest_evidence(
        source_profile,
        report["consumed_inputs"],
        guard,
        reviewed,
        registry_receipt,
        material_positions,
        nested_positions,
    )
    selected_manifest_sha = selector.get("ingredient_input_manifest_sha256")
    if input_evidence:
        require(
            selected_manifest_sha == input_evidence["ingredient_input_manifest"]["sha256"],
            "Caller-selected ingredient input manifest differs from the native source",
        )
    material_roles = (material.ROLE,) if material_positions is not None else ()
    if input_evidence:
        material_roles = input_evidence["ingredient_input_manifest"]["artifacts"]
    download_pair = registry_receipt.get("download_pair")
    eligible_owners = None
    if download_pair is not None:
        eligible_owners = {stable_graph_id(mid) for mid, owner in owners.items() if owner["ingredient_node"]}
        consumed_sssom = report["consumed_inputs"].get(iron.RELEASE_ROLE)
        require(
            consumed_sssom
            and consumed_sssom["sha256"] == download_pair["sssom_sha256"]
            and guard.capture(Path(consumed_sssom["path"]))["sha256"] == download_pair["sssom_sha256"],
            "MediaDive must consume the SSSOM download from the selected registry pair",
        )
    summary, rows = summarize(
        original,
        actual,
        ledger,
        exact,
        coordinates,
        iron_positions,
        material_positions,
        eligible_owners=eligible_owners,
    )
    archive_identity = guard.capture(archive) if archive else None
    archived, archive_provenance = _archive_evidence(
        archive,
        all_original,
        all_actual,
        source_profile,
        selected_manifest_sha,
        download_pair=download_pair,
        nested_positions=nested_positions,
    )
    fingerprint = guard.capture(source / "source_fingerprint.json")
    build_manifest, manifest_sha = source_participation.selected_manifest(
        selector.get("build_input_manifest"), guard, staged_build_manifest
    )
    participation = "unverified"
    if archive_provenance is not None:
        canonical = captured(guard, ROOT / "merge.yaml", CANONICAL_CONFIG)
        participation = source_participation.archive_scope(
            archive_provenance,
            archive_identity,
            build_manifest,
            yaml.safe_load(canonical)["merged_graph"]["source"],
            {"members": report["members"], "completion": content_sha256(marker), "fingerprint": fingerprint["sha256"]},
            registry_receipt,
        )
    blockers = []
    if summary["source_ids_with_outstanding_occurrences"]:
        blockers.append("unverified_ingredient_occurrence_identities")
    if nested["unverified_whole_material_occurrences"]:
        blockers.append("unverified_nested_solution_material_identities")
    # This inventory supplies occurrence-level MediaDive evidence only. Its other roles
    # cannot establish which graph producers actually emit media ingredients or mixtures.
    if scopes.keys() - {"MediaDive"}:
        blockers.append("complete_build_producer_ingredient_role_coverage_unverified")
    blockers.extend(final_archive_blockers(participation, selector.get("build_input_manifest")))
    source_root = Path(report["producer_code"]["directory"]).resolve().parents[2]
    code_revision, producer_revision = _head(ROOT), _head(source_root)
    guard.verify()
    return {
        "profile": selector["profile"],
        "production_ready": not blockers,
        "blockers": blockers,
        "inventory_sha256": INVENTORY,
        "typed_source_keys": sum(sum(v.values()) for v in scopes.values()),
        "typed_keys_by_producer_and_scope": scopes,
        "mediadive": summary,
        "mediadive_nested_solutions": nested,
        "mediadive_recipe_ingredient_occurrences": len(all_original),
        "archive": archived,
        "archive_sha256": archive_identity["sha256"] if archive_identity else None,
        "archive_input_participation": participation,
        "build_input_manifest_sha256": manifest_sha,
        "kgm_gate_revision": code_revision,
        "kgm_producer_checkout_revision": producer_revision,
        "kgm_producer_fingerprint": report["producer_code"]["fingerprint"],
        "source_fingerprint_sha256": fingerprint["sha256"],
        "source_finalization_sha256": content_sha256(marker),
        "release_selection_sha256": registry_receipt["selection_sha256"],
        "canonical_merge_config_sha256": CANONICAL_CONFIG,
        "mim_revision": SOURCE_REVISION,
        "registry_manifest_sha256": registry_receipt["release_sha256"],
        **({"mim_download_pair": download_pair} if download_pair is not None else {}),
        **input_evidence,
        "original_input_sha256": ORIGINAL,
        "selected_mapping_and_review_sha256": {
            **jcm.PINS,
            **{role: report["consumed_inputs"][role]["sha256"] for role in water.coverage_roles(source_profile)},
            **{
                role: report["consumed_inputs"][role]["sha256"]
                for role in iron.selected_roles(source_profile, report["consumed_inputs"])
            },
            **{role: report["consumed_inputs"][role]["sha256"] for role in material_roles},
        },
        "source_members": report["members"],
        "occurrence_endpoint_sha256": content_sha256(canonical_json(sorted(actual.items()))),
    }, rows
