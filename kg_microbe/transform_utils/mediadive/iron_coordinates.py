"""Join original ferrous sulfate heptahydrate occurrences to an expressly reviewed external mapping."""

import csv
import io
import tarfile
from pathlib import Path
from types import MappingProxyType

from kg_microbe.ingredient_review_profiles import IRON_PROFILES, JCM_WATER_AND_IRON
from kg_microbe.transform_utils.mediadive import input_manifest
from kg_microbe.transform_utils.mediadive.water_coordinates import ORIGINAL_ROLES
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired, snapshot_consumed_input

ROLE = "reviewed_ferrous_coordinate_coverage"
PROFILE = JCM_WATER_AND_IRON
RELEASE_ROLE = "reviewed_ferrous_mapping_release"
PATHS = {ROLE: "reviewed_iron_coordinate_path", RELEASE_ROLE: "reviewed_iron_release_path"}
_INPUTS = input_manifest.registered()
COVERAGE_SHA = _INPUTS["artifacts"][ROLE]["sha256"]
CLAIMS_SHA = _INPUTS["artifacts"][ROLE]["claims_sha256"]
RELEASE_SHA = _INPUTS["release"]["archive_sha256"]
MANIFEST_SHA = _INPUTS["release"]["manifest_sha256"]
TARGET_SHA = "24fb8887c55ca37a506c4197ff694db3fe9551155cbbb230fffb05bea3ba3e4d"
OWNER_SHA = "6895354b0f39c8e050d0d434e50a8f3cecf56b111a826d6cd2051e2e35eef8fc"
ROW_SHA = "2b32692cdf3c24a6413e52bcee804f60a343114057deba3ad330bf4013d8ac05"
NATIVE_OWNER = "MIM:0001089"
OWNER = "MIM.ingredient:0001089"
SOURCE = "mediadive.ingredient:12"
EXTERNAL = "CHEBI:75836"
ASSERTION = {
    "position": 1213,
    "sha256": ROW_SHA,
    "predicate": "skos:exactMatch",
    "object": EXTERNAL,
    "disposition": "SUPPORTED",
}


def require(condition, message):
    """Stop the selected producer or consumer on a changed source or external assertion."""
    if not condition:
        raise SourceFinalizationRequired("Reviewed ferrous sulfate heptahydrate: " + message)


def verify_exact(supported, withheld, dispositions):
    """Check complete row, original review position, native owner and the entire pair's dispositions."""

    def pair(rows):
        """Select the exact owner and external target across all predicate and disposition rows."""
        return [row for row in rows if row["subject_id"] == NATIVE_OWNER and row["object_id"] == EXTERNAL]

    rows = pair(supported)
    require(len(rows) == 1 and not pair(withheld), "missing, competing or held external assertion")
    require(
        rows[0]["predicate_id"] == "skos:exactMatch" and content_sha256(canonical_json(rows[0])) == ROW_SHA,
        "different full SSSOM row",
    )
    decisions = pair(dispositions)
    require(len(decisions) == 1, "ambiguous original row disposition")
    decision = decisions[0]
    require(
        decision["source_position"] == str(ASSERTION["position"])
        and decision["owner_record_sha256"] == OWNER_SHA
        and decision["row_sha256"] == ROW_SHA
        and decision["predicate_id"] == "skos:exactMatch"
        and decision["disposition"] == "SUPPORTED",
        "different disposition, canonical position or owner",
    )


def release_tables(data, final, *, archive_sha=None, manifest_sha=None):
    """Read the pinned release in memory and authenticate the supported, held and disposition tables."""
    require(
        content_sha256(data) == (archive_sha or RELEASE_SHA) == final["archive_sha256"],
        "different native mapping archive",
    )
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        names = archive.getnames()
        require(len(names) == len(set(names)), "duplicate mapping archive member")

        def member(name):
            """Read a regular pinned member without extracting archive-supplied paths."""
            entry = archive.getmember(name)
            require(entry.isfile(), "nonregular mapping member")
            return archive.extractfile(entry).read()

        manifest = member("manifest.json")
        require(
            content_sha256(manifest) == final["manifest_sha256"] == (manifest_sha or MANIFEST_SHA),
            "different mapping manifest",
        )
        tables = []
        for name in ("ingredient_mappings.sssom.tsv", "withheld_mappings.sssom.tsv", "mapping-dispositions.tsv"):
            raw = member(name)
            lines = io.StringIO(raw.decode("utf-8"), newline="")
            header = next((line for line in lines if not line.startswith("#")), "")
            reader = csv.DictReader(io.StringIO(header + lines.read(), newline=""), delimiter="\t", strict=True)
            fields = reader.fieldnames or []
            require(fields and all(fields) and len(fields) == len(set(fields)), "invalid mapping table header")
            rows = tuple(reader)
            require(all(None not in row and None not in row.values() for row in rows), "invalid mapping table width")
            tables.append(rows)
    return tuple(tables)


def positions(coverage_bytes, release_bytes, snapshots=None):
    """Verify four native material claims and the external assertion over all 409 original positions."""
    require(content_sha256(coverage_bytes) == COVERAGE_SHA, "different native coordinate coverage")
    doc = read_json(coverage_bytes)
    inputs = doc["source_inputs"]
    final = doc["final_mapping"]
    require(
        doc["source_id"] == SOURCE
        and doc["target"]["semantic_digest"]["sha256"] == TARGET_SHA
        and inputs["owner"]["sha256"] == OWNER_SHA
        and inputs["archive"]["sha256"] == RELEASE_SHA
        and final["owner_assertions"] == [ASSERTION],
        "different native target, owner or assertion",
    )
    if snapshots is not None:
        for original, role in ORIGINAL_ROLES.items():
            require(snapshots.get(role, {}).get("sha256") == inputs[original]["sha256"], "changed native input " + role)
        for role, digest in ((ROLE, COVERAGE_SHA), (RELEASE_ROLE, RELEASE_SHA)):
            require(snapshots.get(role, {}).get("sha256") == digest, "changed selected input " + role)
    verify_exact(*release_tables(release_bytes, final))
    claims, result = [], {}
    for row in doc["coverage"]:
        key = row["coordinate"]
        selected = row["scope"] == "SELECTED"
        require(
            key not in result
            and (
                (selected and row["disposition"] == "SUPPORTED" and row["owner_id"] == NATIVE_OWNER)
                or (row["scope"] == row["disposition"] == "OPEN" and row["owner_id"] is None)
            ),
            "duplicate, held or unverified coordinate",
        )
        if selected:
            claims.append({**row, "source_id": SOURCE, "graph_id": OWNER, "scope": "listed_source_coordinate"})
        result[key] = (row["source_row_sha256"], selected)
    require(
        len(result) == 409 and len(claims) == 4 and content_sha256(canonical_json(claims)) == CLAIMS_SHA,
        "incomplete population or different native consumer claims",
    )
    return MappingProxyType(result)


def owner_at(coverage, key, row, endpoint):
    """Require an identical original row and credit the selected exact external endpoint only."""
    entry = coverage.get(key)
    require(
        entry is not None
        and type(row.get("compound_id")) is int
        and row["compound_id"] == 12
        and entry[0] == content_sha256(canonical_json(row)),
        "different original ingredient or coordinate",
    )
    # The preceding source graph already emits this same ChEBI ID at all 409 positions.
    require(endpoint == EXTERNAL, "iron endpoint differs from the enrolled ordinary source")
    return OWNER if entry[1] else None


def observe_edge(row, coverage, seen):
    """Match every original iron row while leaving unrelated occurrences of the external ID unrestricted."""
    key = row.get("source_assertion_id", "")
    ingredient = row["predicate"] == "biolink:has_part" and row["subject"].startswith("mediadive.solution:")
    if key not in coverage:
        if ingredient and row.get("source_record"):
            require(read_json(row["source_record"].encode()).get("compound_id") != 12, "extra original iron position")
        return
    require(ingredient and key not in seen and row["subject"] == key.split("#")[0], "unexpected or duplicate position")
    owner_at(coverage, key, read_json(row["source_record"].encode()), row["object"])
    seen.add(key)


def selected_roles(profile, snapshots):
    """Require both iron inputs exactly when the original source profile declares them."""
    roles = set(PATHS) if profile in IRON_PROFILES else set()
    require(roles == set(PATHS).intersection(snapshots), "selected profile and recorded iron evidence disagree")
    return roles


def load(transform):
    """Consume both exact inputs through the ordinary transform's immutable binary snapshots."""
    bodies = {}
    for role, attr in PATHS.items():
        path = getattr(transform, attr)
        require(path is not None, "missing native input " + role)
        with snapshot_consumed_input(transform, role, Path(path).absolute(), binary=True) as stream:
            bodies[role] = stream.read()
    return positions(bodies[ROLE], bodies[RELEASE_ROLE], transform.consumed_input_snapshots)


def read_recorded(profile, snapshots, guard):
    """Reopen both original reviewed artifacts under the source-finalization guard."""
    if selected_roles(profile, snapshots):
        bodies = {role: guard.capture(Path(snapshots[role]["path"]), retain=True) for role in PATHS}
        return positions(bodies[ROLE], bodies[RELEASE_ROLE], snapshots)
    return None
