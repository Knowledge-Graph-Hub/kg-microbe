"""Authenticate and replay the reviewed MediaDive ingredient input selection."""

import re
from importlib.resources import files
from pathlib import Path

from kg_microbe.ingredient_review_profiles import INPUT_MANIFEST as PROFILE
from kg_microbe.utils.ingredient_bundle_contract import content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired, snapshot_consumed_input

ROLE = "reviewed_ingredient_input_manifest"
SHA256 = "c7cbd0604d3ec2194cb3691e345882b302c1fbfef1f9caa689669363b6e365a2"
RESOURCE = "reviewed_ingredient_inputs_v1.json"
INDEX = "reviewed_ingredient_input_versions.json"
MATERIAL_ROLE = "reviewed_permanent_material_coordinate_coverage"
MATERIAL_RELEASE = "reviewed_material_mapping_release_"
NESTED_ROLE = "reviewed_nested_stock_intake"
SHARED_RELEASE = "reviewed_ferrous_mapping_release"
FIXED_ROLES = {
    "reviewed_distilled_water_coordinate_coverage",
    "reviewed_distilled_water_additional_coordinate_coverage",
    "reviewed_ferrous_coordinate_coverage",
    SHARED_RELEASE,
}


def material_role(role):
    """Recognize only safe member identifiers in the registered permanent-material namespace."""
    return re.fullmatch(MATERIAL_ROLE + r"(?:_[a-z0-9_]+)?", role) is not None


def nested_role(role):
    """Recognize the original or source-qualified nested stock packet role."""
    return re.fullmatch(NESTED_ROLE + r"(?:_[1-9][0-9]*)?", role) is not None


def nested_entries(doc):
    """Read the separately supported single-stock and multiple-stock selections."""
    if "nested_stocks" in doc:
        entries = doc["nested_stocks"]
        require("nested_stock" not in doc and isinstance(entries, list) and entries, "ambiguous nested stock roster")
        return tuple(entries)
    return (doc["nested_stock"],) if "nested_stock" in doc else ()


def release_role(entry):
    """Return the original physical archive role selected by one enrollment."""
    return entry.get("release_role", SHARED_RELEASE)


def version_index():
    """Read the release's packaged table of immutable digests and version-specific resource names."""
    index = read_json(files("kg_microbe").joinpath("profiles", INDEX).read_bytes())
    require(index["schema_version"] == 1 and index["versions"], "invalid version index")
    return index["versions"]


def require(condition, message):
    """Reject an unenrolled selection or a change to its source, coverage or release."""
    if not condition:
        raise SourceFinalizationRequired("Reviewed ingredient input manifest: " + message)


def document(content):
    """Recognize the immutable build input and reject alternative or self-certified rosters."""
    digest = content_sha256(content)
    if digest != SHA256:
        resource = version_index().get(digest)
        require(
            resource and re.fullmatch(r"reviewed_ingredient_inputs_[a-z0-9_]+\.json", resource),
            "unrecognized manifest digest",
        )
        require(
            files("kg_microbe").joinpath("profiles", resource).read_bytes() == content, "registered version differs"
        )
    doc = read_json(content)
    require(doc["schema_version"] == 1 and doc["profile"] == PROFILE and doc["source"] == "mediadive", "unknown schema")
    roles, sources, owners = set(), set(), set()
    archives = {SHARED_RELEASE}
    for entry in doc["materials"]:
        role = entry["role"]
        source = entry["compound_id"]
        owner = entry["native_owner"]
        require(
            material_role(role)
            and role not in roles
            and type(source) is int
            and source > 0
            and source not in sources
            and owner not in owners,
            "duplicate or invalid material enrollment",
        )
        archive = release_role(entry)
        require(
            archive == SHARED_RELEASE or re.fullmatch(MATERIAL_RELEASE + r"[a-z0-9_]+", archive),
            "invalid material release role",
        )
        require(
            source not in {4, 12, 1855} and owner not in {"MIM:0000963", "MIM:0001089", "MIM:0002625"},
            "material overlaps an existing review",
        )
        roles.add(role)
        sources.add(source)
        owners.add(owner)
        archives.add(archive)
    artifacts = doc["artifacts"]
    nested_sources = set()
    for index, nested in enumerate(nested_entries(doc)):
        source = nested["source_id"]
        owner = nested["native_owner"]
        role = nested["role"]
        require(
            re.fullmatch(r"mediadive\.solution:[1-9][0-9]*", source)
            and role == (NESTED_ROLE if index == 0 else NESTED_ROLE + "_" + source.split(":")[1])
            and role not in roles
            and source not in nested_sources
            and re.fullmatch(r"MIM:[0-9]{7}", owner)
            and owner not in owners | {"MIM:0000963", "MIM:0001089", "MIM:0002625"}
            and type(nested["positions"]) is int
            and nested["positions"] > 0,
            "invalid or duplicated nested stock enrollment",
        )
        roles.add(role)
        owners.add(owner)
        nested_sources.add(source)
    names = [item["filename"] for item in artifacts.values()]
    require(
        set(artifacts) == FIXED_ROLES | roles | archives
        and len(set(names)) == len(names)
        and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) for name in names),
        "conflicting artifact roster",
    )
    for entry in doc["materials"]:
        require(
            artifacts[entry["role"]]["source_archive_sha256"] == artifacts[release_role(entry)]["sha256"],
            "material coverage selects different release",
        )
    return doc


def registered(digest=None):
    """Reopen the immutable version shipped in the KG package."""
    name = RESOURCE if digest is None or digest == SHA256 else version_index().get(digest)
    require(name is not None and Path(name).name == name, "unknown registered version")
    body = files("kg_microbe").joinpath("profiles", name).read_bytes()
    require(content_sha256(body) == (digest or SHA256), "registered version differs from selection")
    return document(body)


def artifact_paths(path):
    """Resolve portable member names beside the manifest and check the ordinary transform has each file."""
    path = Path(path).absolute()
    spec = document(path.read_bytes())
    members = {}
    for role, artifact in spec["artifacts"].items():
        member = path.parent / artifact["filename"]
        require(member.parent == path.parent and member.is_file() and not member.is_symlink(), "missing member " + role)
        members[role] = member
    return members


def validate_snapshots(spec, snapshots, digest=None):
    """Bind the ordinary read receipts to the actual provider and every reviewed input member."""
    expected = {role: entry["sha256"] for role, entry in spec["artifacts"].items()}
    expected.update({"mediadive_" + role: digest for role, digest in spec["provider_inputs"].items()})
    expected[ROLE] = digest or SHA256

    def enrolled_role(role):
        """Identify material and stock inputs selected by this manifest version."""
        return material_role(role) or role.startswith(MATERIAL_RELEASE) or nested_role(role)

    observed = {role for role in snapshots if enrolled_role(role)}
    require(
        observed == {role for role in spec["artifacts"] if enrolled_role(role)},
        "native material roster differs",
    )
    for role, digest in expected.items():
        require(snapshots.get(role, {}).get("sha256") == digest, "different or missing native input " + role)
    # The source checkpoint must retain the same physical selection the writer was asked to consume.
    parent = Path(snapshots[ROLE]["path"]).parent
    for role, entry in spec["artifacts"].items():
        require(Path(snapshots[role]["path"]) == parent / entry["filename"], "different physical member " + role)


def verify_bodies(bodies):
    """Reconcile the authenticated coordinate and release files with their portable roster."""
    spec = document(bodies[ROLE])
    require(set(bodies) == {*spec["artifacts"], ROLE}, "unexpected member roster")
    release = spec["release"]
    for role, entry in spec["artifacts"].items():
        body = bodies[role]
        require(content_sha256(body) == entry["sha256"], "different artifact " + role)
        if "claims_sha256" not in entry:
            if role == SHARED_RELEASE:
                require(entry["sha256"] == release["archive_sha256"], "different shared release archive")
            continue
        coverage = read_json(body)
        originals = coverage["source_inputs"]
        expected = {**spec["provider_inputs"], "archive": entry["source_archive_sha256"]}
        expected.update(
            {key: release[key + "_sha256"] for key in ("registry", "lifecycle", "canonical", "mapping_review")}
        )
        for key, digest in expected.items():
            require(originals.get(key, {}).get("sha256") == digest, "different native " + role + "/" + key)
        final = coverage["final_mapping"]
        require(
            final["manifest_sha256"] == release["manifest_sha256"]
            and final["archive_sha256"] == entry["source_archive_sha256"],
            "different original archive or canonical manifest",
        )


def selected(profile, snapshots):
    """Require the native selection and its retained receipt to agree in both directions."""
    active = profile == PROFILE
    require(active == (ROLE in snapshots), "manifest and source profile disagree")
    return active


def load(transform):
    """Record the actual selected manifest, then match the producer's already captured native reads."""
    path = Path(transform.reviewed_ingredient_manifest_path).absolute()
    with snapshot_consumed_input(transform, ROLE, path, binary=True) as stream:
        spec = document(stream.read())
    validate_snapshots(spec, transform.consumed_input_snapshots, transform.consumed_input_snapshots[ROLE]["sha256"])


def read_recorded(profile, snapshots, guard):
    """Verify a persisted input roster using the ordinary immutable admission guard."""
    if selected(profile, snapshots):
        body = guard.capture(Path(snapshots[ROLE]["path"]), retain=True)
        spec = document(body)
        validate_snapshots(spec, snapshots, content_sha256(body))
        return spec
    return None
