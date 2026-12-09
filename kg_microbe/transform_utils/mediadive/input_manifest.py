"""Authenticate and replay the reviewed MediaDive ingredient input selection."""

from importlib.resources import files
from pathlib import Path

from kg_microbe.ingredient_review_profiles import INPUT_MANIFEST as PROFILE
from kg_microbe.utils.ingredient_bundle_contract import content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired, snapshot_consumed_input

ROLE = "reviewed_ingredient_input_manifest"
SHA256 = "c7cbd0604d3ec2194cb3691e345882b302c1fbfef1f9caa689669363b6e365a2"
RESOURCE = "reviewed_ingredient_inputs_v1.json"


def require(condition, message):
    """Reject an unenrolled selection or a change to its source, coverage or release."""
    if not condition:
        raise SourceFinalizationRequired("Reviewed ingredient input manifest: " + message)


def document(content):
    """Recognize the immutable build input and reject alternative or self-certified rosters."""
    require(content_sha256(content) == SHA256, "unrecognized manifest digest")
    doc = read_json(content)
    require(doc["schema_version"] == 1 and doc["profile"] == PROFILE and doc["source"] == "mediadive", "unknown schema")
    return doc


def registered():
    """Reopen the immutable version shipped in the KG package."""
    return document(files("kg_microbe").joinpath("profiles", RESOURCE).read_bytes())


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


def validate_snapshots(spec, snapshots):
    """Bind the ordinary read receipts to the actual provider and every reviewed input member."""
    expected = {role: entry["sha256"] for role, entry in spec["artifacts"].items()}
    expected.update({"mediadive_" + role: digest for role, digest in spec["provider_inputs"].items()})
    expected[ROLE] = SHA256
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
            require(entry["sha256"] == release["archive_sha256"], "different release archive")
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
    validate_snapshots(spec, transform.consumed_input_snapshots)


def read_recorded(profile, snapshots, guard):
    """Verify a persisted input roster using the ordinary immutable admission guard."""
    if selected(profile, snapshots):
        spec = document(guard.capture(Path(snapshots[ROLE]["path"]), retain=True))
        validate_snapshots(spec, snapshots)
        return spec
    return None
