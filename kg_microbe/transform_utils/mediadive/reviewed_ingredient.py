"""Apply the separately enrolled JCM 403 stock review to its original MediaDive positions."""

import csv
import io
import re
import tarfile
from contextlib import contextmanager
from pathlib import Path

from kg_microbe.ingredient_review_profiles import IRON_PROFILES, PROFILES
from kg_microbe.ingredient_review_profiles import JCM as PROFILE
from kg_microbe.transform_utils.constants import HAS_PART, HAS_PART_PREDICATE
from kg_microbe.transform_utils.mediadive import input_manifest, nested_material
from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive import material_coordinates as material
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.utils.graph_canonicalization import compact_identifier
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from kg_microbe.utils.stable_ingredient_kgx import STABLE_PREFIX

SOURCE = "mediadive.ingredient:1855"
OWNER = "MIM.ingredient:0002625"
NAME = "JCM 403 vitamin solution"
EVIDENCE = Path(__file__).resolve().parents[3] / "docs/reviews" / PROFILE
LEDGER_ROLE = "reviewed_jcm_403_source_ledger"
NATIVE_ROLE = "reviewed_jcm_403_native_readback"
PINS = {
    "mediadive_solutions": "5b136571fa52fb2a698069d6ce7117717bb6eb4c572fa3b9a6af167e7d054e63",
    "material_scope_supported": "7700a8fca989c00997ee1de7923953a0ed6c795b2ac3e4dc13af29b89d0ff429",
    "material_scope_unified": "da54d6dbc483f42594567f9d52e7a705ed8a87ca824e763bb03222709c24e8e7",
    LEDGER_ROLE: "f4f27b7cb36ccb73dee15ca10e999f8db82d05be1ae869ec70b251b21ff9da68",
    NATIVE_ROLE: "ba87b536fff82ef5afef5c79e94b2b0f114e92a2eef87803778a5e72f40809d0",
}
FILES = {LEDGER_ROLE: EVIDENCE / "source-ledger.tsv", NATIVE_ROLE: EVIDENCE / "native-readback.json"}
RECIPE_HAS_PART = {
    HAS_PART,
    HAS_PART_PREDICATE,
    "http://w3id.org/biolink/vocab/has_part",
    "https://w3id.org/biolink/vocab/has_part",
}


def require(condition, reason):
    """Reject a different source, release or review before graph publication."""
    if not condition:
        raise SourceFinalizationRequired("Reviewed JCM 403 ingredient: " + reason)


def check_inputs(snapshots):
    """Bind the explicitly selected scope to the actual MediaDive and ordinary mapping reads."""
    for role, expected in PINS.items():
        require(snapshots.get(role, {}).get("sha256") == expected, "different or missing " + role)
    for role, path in FILES.items():
        require(snapshots[role]["path"] == str(path), "unexpected review path for " + role)


def require_selection(profile, qualifications):
    """Require the explicit candidate profile in an admitted participating source."""
    selected = [
        q.get("reviewed_ingredient_profile")
        for q in qualifications
        if q.get("source") == "mediadive" and q.get("participation") == "graph_input"
    ]
    require(profile in PROFILES and selected == [profile], "required reviewed MediaDive source did not participate")


def positions(data):
    """Read only the authenticated eleven-coordinate native review export."""
    require(content_sha256(data) == PINS[LEDGER_ROLE], "changed native review ledger")
    rows = csv.DictReader(io.StringIO(data.decode("utf-8"), newline=""), delimiter="\t")
    return {row["source_assertion_id"]: row["complete_source_row_sha256"] for row in rows}


def load(transform):
    """Read the selected documents through the ordinary producer's durable source admission."""
    content = {}
    for role, path in FILES.items():
        with transform.consume_input(role, path) as stream:
            content[role] = stream.buffer.read()
    check_inputs(transform.consumed_input_snapshots)
    return positions(content[LEDGER_ROLE])


def verify_occurrence(ledger, locator, original):
    """Bind the actual physical recipe position and complete original record before using the owner."""
    require(
        original.get("compound_id") == 1855 and ledger.get(locator) == content_sha256(canonical_json(original)),
        "unreviewed provider record or recipe position " + str(locator),
    )


def permanent_recipe_ingredient(row):
    """Recognize permanent MIM endpoints in MediaDive recipe assertions, including expanded identifiers."""
    endpoint = row["object"]
    if not (endpoint.startswith(("MIM.ingredient:", STABLE_PREFIX)) or re.fullmatch(r"MIM:[0-9]{7}", endpoint)):
        return False
    subject = row["subject"]
    if not (
        subject.startswith("https://mediadive.dsmz.de/rest/solution/")
        or compact_identifier(subject).startswith("mediadive.solution:")
    ):
        return False
    return any(compact_identifier(row.get(field) or "") in RECIPE_HAS_PART for field in ("predicate", "relation"))


def verify_members(
    nodes, edges, ledger, coordinates=None, iron_positions=None, material_positions=None, nested_positions=None
):
    """Check the emitted owner and every original position in ordinary graph members."""
    owner_rows = 0
    water_owners = 0
    water_seen = set()
    iron_seen = set()
    material_owners = set()
    if material_positions is not None:
        material_keys = set(material_positions.keys())
        require(
            all(material_keys.isdisjoint(other or ()) for other in (ledger, coordinates, iron_positions)),
            "material coordinate overlaps another reviewed input",
        )
    material_seen = set()
    nested_owner_rows = 0
    native_stock_seen = set()
    material_stock_seen = set()
    for row in nodes:
        if nested_positions is not None:
            nested_owner_rows += nested_positions.observe_node(row)
        if coordinates is not None:
            water_owners += water.observe_node(row)
        if material_positions is not None:
            if material_positions.observe_node(row):
                require(row["id"] not in material_owners, "duplicate native material owner node")
                material_owners.add(row["id"])
        if row["id"] == OWNER:
            owner_rows += 1
            require(
                row["name"] == NAME and not any(row.get(key) for key in ("synonym", "xref", "same_as")),
                "owner acquired an unreviewed name or alias",
            )
        if row["id"] == SOURCE:
            require(
                not any(row.get(key) for key in ("name", "synonym", "xref", "same_as")),
                "provider pointer became a resolving node label",
            )
    require(owner_rows == 1, "missing or duplicate qualified owner")
    seen = set()
    for row in edges:
        permanent = permanent_recipe_ingredient(row)
        if permanent:
            require(row.get("source_record"), "permanent recipe ingredient lacks its original position evidence")
        reviewed_stock = False
        if nested_positions is None:
            nested_material.reject_unselected(row)
        else:
            nested_positions.observe_native(row, native_stock_seen)
            reviewed_stock = nested_positions.observe_material(row, material_stock_seen)
        if coordinates is not None:
            water.observe_edge(row, coordinates, water_seen)
        if iron_positions is not None:
            iron.observe_edge(row, iron_positions, iron_seen)
        if material_positions is not None:
            material_positions.observe_edge(row, material_seen)
        if OWNER in {row["subject"], row["object"]} and {row["subject"], row["object"]} & {
            "MICRO:0000460",
            "kgmicrobe.ingredient:vitamin_solution_see_medium_no_403",
        }:
            require(
                row["predicate"]
                not in {"skos:exactMatch", "skos:closeMatch", "skos:broadMatch", "skos:narrowMatch", "biolink:same_as"},
                "withheld mapping became active",
            )
        locator = row.get("source_assertion_id", "")
        recipe_ingredient = row["predicate"] == "biolink:has_part" and row["subject"].startswith("mediadive.solution:")
        if permanent:
            require(
                reviewed_stock or locator in water_seen or locator in material_seen or locator in ledger,
                "permanent recipe ingredient has no enrolled coordinate and owner",
            )
        if locator not in ledger and not (recipe_ingredient and row["object"] in {SOURCE, OWNER}):
            continue
        require(
            recipe_ingredient
            and locator in ledger
            and locator not in seen
            and row["subject"] == locator.split("#")[0]
            and row["object"] == OWNER,
            "wrong endpoint, unexpected or duplicate occurrence " + locator,
        )
        verify_occurrence(ledger, locator, read_json(row["source_record"].encode()))
        seen.add(locator)
    require(seen == set(ledger), "missing a reviewed graph occurrence")
    if nested_positions is not None:
        require(nested_owner_rows == 1, "missing or duplicate nested stock owner")
        require(native_stock_seen == nested_positions.keys(), "incomplete native nested stock references")
        require(material_stock_seen == nested_positions.keys(), "incomplete reviewed nested stock assertions")
    if coordinates is not None:
        water.require(
            water_owners == 1 and water_seen == coordinates.keys(), "incomplete water owner or coordinate coverage"
        )
    if iron_positions is not None:
        require(iron_seen == iron_positions.keys(), "incomplete ferrous sulfate coordinate coverage")
    if material_positions is not None:
        require(
            material_owners == {entry.graph_owner for entry in material_positions.enrollments()}
            and material_seen == material_positions.keys(),
            "incomplete native material owner or coordinate coverage",
        )


def _graph_rows(stream):
    """Reject ambiguous column names before selecting graph evidence by field."""
    rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
    header = rows.fieldnames or ()
    require(header and len(header) == len(set(header)), "missing or duplicate graph header")
    return rows


def verify_directory(
    directory, ledger, coordinates=None, iron_positions=None, material_positions=None, nested_positions=None
):
    """Read the physical finalized TSV pair and check its ingredient declarations and occurrences."""
    with (directory / "nodes.tsv").open(newline="") as nodes, (directory / "edges.tsv").open(newline="") as edges:
        verify_members(
            _graph_rows(nodes),
            _graph_rows(edges),
            ledger,
            coordinates,
            iron_positions,
            material_positions,
            nested_positions,
        )


def water_artifacts(profile, base):
    """Exact native evidence files and consumer claim digests for an enrolled graph profile."""
    specs = {
        water.ROLE: ("water_coordinate_coverage", "coordinates", "coordinate", water.COVERAGE_SHA, water.CLAIMS_SHA),
        water.ADDITIONAL_ROLE: (
            "additional_water_coordinate_coverage",
            "additional_coordinates",
            "additional_coordinate",
            water.ADDITIONAL_COVERAGE_SHA,
            water.ADDITIONAL_CLAIMS_SHA,
        ),
    }
    declarations = {}
    for role in water.coverage_roles(profile):
        snapshot, key, stem, coverage, claims = specs[role]
        descriptor = {
            "file": f"{base}_mim_water_{stem}_coverage.json",
            "sha256": coverage,
            "consumer_claims_sha256": claims,
        }
        declarations[role] = snapshot, key, descriptor
    return declarations


def ingredient_artifacts(profile, base, manifest_sha=None):
    """Describe the native evidence packaged for the selected ordinary source profile."""
    declarations = water_artifacts(profile, base)
    if profile in IRON_PROFILES:
        declarations[iron.ROLE] = (
            "iron_coordinate_coverage",
            "iron_coordinates",
            {
                "file": f"{base}_mim_iron_coordinate_coverage.json",
                "sha256": iron.COVERAGE_SHA,
                "consumer_claims_sha256": iron.CLAIMS_SHA,
            },
        )
        declarations[iron.RELEASE_ROLE] = (
            "iron_mapping_release",
            "iron_mapping_release",
            {
                "file": f"{base}_mim_iron_mapping_release.tar.gz",
                "sha256": iron.RELEASE_SHA,
                "supported_mapping_row_sha256": iron.ROW_SHA,
            },
        )
    if profile == material.PROFILE:
        declarations[material.ROLE] = (
            "material_coordinate_coverage",
            "material_coordinates",
            {
                "file": f"{base}_mim_material_coordinate_coverage.json",
                "sha256": material.COVERAGE_SHA,
                "consumer_claims_sha256": material.CLAIMS_SHA,
            },
        )
    if profile == input_manifest.PROFILE:
        digest = manifest_sha or input_manifest.SHA256
        roster = input_manifest.registered(digest)
        if "nested_stock" in roster:
            role = nested_material.ROLE
            declarations[role] = (
                "material_member_" + role,
                "nested_stock",
                {"file": f"{base}_mim_nested_stock_intake.json", "sha256": roster["artifacts"][role]["sha256"]},
            )
        for role, artifact in roster["artifacts"].items():
            if not (input_manifest.material_role(role) or role.startswith(input_manifest.MATERIAL_RELEASE)):
                continue
            if role == material.ROLE:
                snapshot, key, filename = (
                    "material_coordinate_coverage",
                    "material_coordinates",
                    f"{base}_mim_material_coordinate_coverage.json",
                )
            else:
                snapshot = key = "material_member_" + role
                extension = ".json" if input_manifest.material_role(role) else ".tar.gz"
                filename = f"{base}_mim_material_{role}{extension}"
            descriptor = {"file": filename, "sha256": artifact["sha256"]}
            if input_manifest.material_role(role):
                descriptor["consumer_claims_sha256"] = artifact["claims_sha256"]
            declarations[role] = snapshot, key, descriptor
        declarations[input_manifest.ROLE] = (
            "ingredient_input_manifest",
            "ingredient_input_manifest",
            {"file": f"{base}_mim_material_input_manifest.json", "sha256": digest},
        )
    return declarations


def _shared_source_inputs(first, second, roles):
    """Require that distinct reviewed products used the same original source files for each shared role."""
    first_inputs = read_json(first)["source_inputs"]
    second_inputs = read_json(second)["source_inputs"]
    for role in roles:
        shared_sha = first_inputs.get(role, {}).get("sha256")
        require(
            isinstance(shared_sha, str)
            and len(shared_sha) == 64
            and second_inputs.get(role, {}).get("sha256") == shared_sha,
            "coordinate evidence selects different " + role,
        )


def coordinate_evidence(bodies):
    """Reconstruct each separate source decision from its enrolled physical evidence."""
    water_positions = None
    if water.ROLE in bodies:
        water_positions = water.positions(bodies[water.ROLE], additional_data=bodies.get(water.ADDITIONAL_ROLE))
    iron_positions = None
    if iron.ROLE in bodies:
        iron_positions = iron.positions(bodies[iron.ROLE], bodies[iron.RELEASE_ROLE])
        _shared_source_inputs(bodies[water.ROLE], bodies[iron.ROLE], (*water.ORIGINAL_ROLES, "registry", "lifecycle"))
    return water_positions, iron_positions


def material_evidence(bodies):
    """Read the permanent material coverage against the same archived release and source as the iron selection."""
    if input_manifest.ROLE in bodies:
        input_manifest.verify_bodies(bodies)
        return material.selected_positions(input_manifest.document(bodies[input_manifest.ROLE]), bodies)
    if material.ROLE not in bodies:
        return None
    require(iron.ROLE in bodies and iron.RELEASE_ROLE in bodies, "missing shared mapping release or iron coverage")
    _shared_source_inputs(
        bodies[iron.ROLE],
        bodies[material.ROLE],
        (*water.ORIGINAL_ROLES, "registry", "lifecycle", "archive", "canonical", "mapping_review"),
    )
    return material.positions(bodies[material.ROLE], bodies[iron.RELEASE_ROLE])


class _GraphBytes(io.BufferedIOBase):
    """Let the CSV decoder consume the same counted binary stream as the manifest writer."""

    def __init__(self, stream):
        """Track the physical identity of the underlying graph input."""
        from kg_microbe.merge_utils.artifact_manifest import _CountedReader

        super().__init__()
        self.counted = _CountedReader(stream)

    def readable(self):
        """Expose the graph member as a readable binary stream to the CSV decoder."""
        return True

    def read1(self, size=-1):
        """Read and count the next binary chunk requested by the text decoder."""
        return self.counted.read(size)


@contextmanager
def _graph_member(open_member, members, name):
    """Verify the identity of every byte while consuming the graph rows once."""
    with open_member(name) as raw, _GraphBytes(raw) as binary:
        with io.TextIOWrapper(binary, encoding="utf-8", newline="") as text:
            yield _graph_rows(text)
            require(members.get(name) == binary.counted.summary(), "physical member identity differs: " + name)


def _verify_package(manifest, base, open_member, physical_names, expected_profile=None, expected_manifest_sha=None):
    """Reopen the published bodies through the same contract for tar and loose TSV outputs."""
    from kg_microbe.merge_utils.artifact_manifest import stream_identity

    provenance = manifest["provenance"]
    require(provenance["source_finalization"] == {"required": True, "diagnostic_opt_out": False}, "unfinalized archive")
    reviews = [
        item
        for item in provenance["source_qualifications"]
        if item.get("source") == "mediadive"
        and item.get("participation") == "graph_input"
        and "reviewed_ingredient" in item
    ]
    ledger_name = f"{base}_reviewed_mediadive_ingredients.tsv"
    require(len(reviews) == 1, "archive requires one selected review")
    qualification = reviews[0]
    profile = qualification["reviewed_ingredient"].get("profile")
    require(
        profile in PROFILES and (expected_profile is None or profile == expected_profile),
        "different archived selection",
    )
    expected = {"profile": profile, "ledger": ledger_name, "input_sha256": PINS}
    manifest_sha = None
    if profile == input_manifest.PROFILE:
        with open_member(f"{base}_mim_material_input_manifest.json") as stream:
            manifest_bytes = stream.read()
        input_manifest.document(manifest_bytes)
        manifest_sha = input_manifest.content_sha256(manifest_bytes)
    if expected_manifest_sha is not None:
        require(
            manifest_sha == expected_manifest_sha, "physical input manifest differs from the admitted source version"
        )
    declarations = ingredient_artifacts(profile, base, manifest_sha)
    coordinate_names = {spec["file"] for _, _, spec in declarations.values()}
    for names in (physical_names, manifest["members"]):
        found = {
            name
            for name in names
            if (name.startswith(base + "_mim_water_") and name.endswith(".json"))
            or name.startswith(base + "_mim_iron_")
            or name.startswith(base + "_mim_material_")
            or name.startswith(base + "_mim_nested_stock_")
        }
        require(found == coordinate_names, "archive ingredient evidence members differ from the selected profile")
    bodies = {}
    if declarations:
        from kg_microbe.merge_utils.source_qualifications import QUALIFICATION_SUFFIX

        audit_name = f"{base}{QUALIFICATION_SUFFIX}"
        with open_member(audit_name) as stream:
            audit = stream_identity(stream)
        require(
            qualification.get("audit") == {"name": audit_name, **audit}
            and manifest["members"].get(audit_name) == audit,
            "endpoint audit identity differs from its physical member",
        )
        for role, (_, key, spec) in declarations.items():
            name = spec["file"]
            with open_member(name) as stream:
                body = stream.read()
            identity = stream_identity(io.BytesIO(body))
            require(
                identity["sha256"] == spec["sha256"] and manifest["members"].get(name) == identity,
                "coordinate coverage identity differs from its physical member",
            )
            expected[key] = spec
            bodies[role] = body
    coordinates, iron_positions = coordinate_evidence(bodies)
    material_positions = material_evidence(bodies)
    nested_positions = nested_material.from_bodies(bodies)
    require(
        qualification["reviewed_ingredient"] == expected,
        "archive lost its selected review",
    )
    with open_member(ledger_name) as ledger_handle:
        ledger_data = ledger_handle.read()
    ledger = positions(ledger_data)
    members = manifest["members"]
    require(
        members.get(ledger_name) == stream_identity(io.BytesIO(ledger_data)),
        "physical member identity differs: " + ledger_name,
    )
    with (
        _graph_member(open_member, members, f"{base}_nodes.tsv") as nodes,
        _graph_member(open_member, members, f"{base}_edges.tsv") as edges,
    ):
        verify_members(nodes, edges, ledger, coordinates, iron_positions, material_positions, nested_positions)


def verify_archive(path, base, expected_profile=None, expected_manifest_sha=None):
    """Read the physical compressed destination before publication."""
    with tarfile.open(path, "r:gz") as archive:
        members = archive.getmembers()
        names = {member.name for member in members}
        require(
            len(members) == len(names) and "manifest.json" in names and all(m.isfile() for m in members),
            "duplicate, missing or nonregular archive member",
        )
        with archive.extractfile("manifest.json") as stream:
            manifest = read_json(stream.read())
        require(names - {"manifest.json"} == set(manifest["members"]), "physical archive inventory differs")
        _verify_package(manifest, base, archive.extractfile, names, expected_profile, expected_manifest_sha)


def verify_loose(manifest_path, base, expected_profile=None, expected_manifest_sha=None):
    """Read the physical loose graph destination before publication."""

    def open_member(name):
        """Open the named regular file from the loose manifest's own directory."""
        path = manifest_path.parent / name
        require(path.is_file() and not path.is_symlink(), "missing or nonregular loose member")
        return path.open("rb")

    require(not manifest_path.is_symlink(), "symlinked graph manifest")
    _verify_package(
        read_json(manifest_path.read_bytes()),
        base,
        open_member,
        {path.name for path in manifest_path.parent.iterdir()},
        expected_profile,
        expected_manifest_sha,
    )
