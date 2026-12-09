"""Carry admitted source coverage limitations into every graph release artifact."""

import csv
import json
import shutil
from pathlib import Path

from kg_microbe.merge_utils.artifact_manifest import file_identity

QUALIFICATION_SUFFIX = "_mediadive_endpoint_outcomes.tsv"
STATES = {"nonempty", "explicit_empty", "unknown_unavailable"}
INGREDIENT_SNAPSHOTS = {
    "water_coordinate_coverage",
    "additional_water_coordinate_coverage",
    "iron_coordinate_coverage",
    "iron_mapping_release",
    "material_coordinate_coverage",
    "ingredient_input_manifest",
}


def _ingredient_snapshots(record):
    """Identify fixed and independently enrolled permanent material snapshot roles."""
    return INGREDIENT_SNAPSHOTS.intersection(record) | {key for key in record if key.startswith("material_member_")}


def admitted_ingredient_selection(records):
    """Retain the source-selected identity independently of every generated loose or compressed archive."""
    sources = [
        record
        for record in records
        if record.get("source") == "mediadive"
        and record.get("participation") == "graph_input"
        and record.get("reviewed_ingredient_profile")
    ]
    if not sources:
        return None, None
    from kg_microbe.transform_utils.mediadive import input_manifest

    input_manifest.require(len(sources) == 1, "multiple ingredient selections admit the same graph")
    selected = sources[0]
    profile = selected["reviewed_ingredient_profile"]
    if profile != input_manifest.PROFILE:
        input_manifest.require("ingredient_input_manifest" not in selected, "unexpected manifest on earlier source")
        return profile, None
    digest = selected.get("ingredient_input_manifest", {}).get("sha256")
    input_manifest.require(isinstance(digest, str) and len(digest) == 64, "missing admitted input manifest")
    input_manifest.registered(digest)
    return profile, digest


def selected_qualifications(admission, selected_paths):
    """Detach only admitted source/dependency qualifications before invoking KGX."""
    selected = {str(Path(path).resolve()) for path in selected_paths}
    values = getattr(admission, "source_qualifications", {}) if admission is not None else {}
    result = []
    for marker, entry in sorted(values.items()):
        record = json.loads(json.dumps(entry, allow_nan=False))
        if record.get("source") != "mediadive":
            raise ValueError("Unsupported admitted source qualification")
        if not record.get("graph_paths") or not isinstance(record.get("summary"), dict):
            raise ValueError("Incomplete admitted source qualification")
        record["participation"] = (
            "graph_input" if selected.intersection(record["graph_paths"]) else "admitted_dependency"
        )
        record["source_finalization"] = str(marker)
        result.append(record)
    if len(result) > 1:
        raise ValueError("Multiple MediaDive generations cannot share a release qualification")
    return result


def _selected_ingredient_sources(record, output_dir, base):
    """Authenticate the complete profile before writing any qualification members."""
    from kg_microbe.transform_utils.mediadive import reviewed_ingredient

    profile = record.get("reviewed_ingredient_profile")
    from kg_microbe.transform_utils.mediadive import input_manifest

    manifest_sha = None
    if profile == input_manifest.PROFILE:
        evidence = record.get("ingredient_input_manifest", {})
        manifest_sha = evidence.get("sha256")
        reviewed_ingredient.require(
            isinstance(manifest_sha, str) and len(manifest_sha) == 64, "missing source manifest fingerprint"
        )
    declarations = reviewed_ingredient.ingredient_artifacts(profile, base, manifest_sha)
    expected_snapshots = {snapshot for snapshot, _, _ in declarations.values()}
    received = _ingredient_snapshots(record)
    reviewed_ingredient.require(
        received == expected_snapshots, "source ingredient evidence differs from selected profile"
    )
    bodies = {}
    for role, (snapshot, _, spec) in declarations.items():
        source_input = record[snapshot]
        path = Path(source_input["path"])
        destination = Path(output_dir) / spec["file"]
        reviewed_ingredient.require(
            path.is_file() and not path.is_symlink() and source_input["sha256"] == spec["sha256"],
            "missing or different selected coordinate evidence",
        )
        reviewed_ingredient.require(
            not destination.exists() and not destination.is_symlink(), "coordinate destination exists"
        )
        bodies[role] = path.read_bytes()
    reviewed_ingredient.coordinate_evidence(bodies)
    reviewed_ingredient.material_evidence(bodies)
    from kg_microbe.transform_utils.mediadive import nested_material

    nested_material.from_bodies(bodies)
    return [(key, spec, bodies[role]) for role, (_, key, spec) in declarations.items()]


def package_qualifications(records, output_dir, base):
    """Copy the required endpoint audit and preserve its scientific limitations."""
    members, expected, portable = [], {}, []
    for record in records:
        ingredient_sources = []
        if record["participation"] == "graph_input" and (
            record.get("reviewed_ingredient_profile") or _ingredient_snapshots(record)
        ):
            ingredient_sources = _selected_ingredient_sources(record, output_dir, base)
        audit = record["audit"]
        source = Path(audit["path"])
        identity = file_identity(source)
        if any(identity[key] != audit[key] for key in ("bytes", "sha256")):
            raise ValueError("Admitted MediaDive endpoint audit changed before packaging")
        counts = dict.fromkeys(sorted(STATES), 0)
        endpoints = set()
        with source.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
                if row.get("state") not in STATES or not row.get("endpoint") or row["endpoint"] in endpoints:
                    raise ValueError("Unresolved or duplicate endpoint in admitted MediaDive audit")
                endpoints.add(row["endpoint"])
                counts[row["state"]] += 1
        summary = record["summary"]
        if summary.get("association_coverage_complete") is not (counts["unknown_unavailable"] == 0):
            raise ValueError("MediaDive coverage qualification disagrees with endpoint outcomes")
        destination = Path(output_dir) / f"{base}{QUALIFICATION_SUFFIX}"
        if destination.exists():
            raise ValueError("MediaDive qualification destination already exists")
        shutil.copyfile(source, destination)
        if file_identity(destination) != identity:
            raise ValueError("MediaDive endpoint audit changed while copying")
        members.append(destination)
        expected[destination.name] = identity
        ingredient = {}
        if record.get("reviewed_ingredient_profile") and record["participation"] == "graph_input":
            from kg_microbe.transform_utils.mediadive import reviewed_ingredient

            profile = record["reviewed_ingredient_profile"]
            reviewed_ingredient.require(profile in reviewed_ingredient.PROFILES, "unknown archive selection")
            source_ledger = reviewed_ingredient.FILES[reviewed_ingredient.LEDGER_ROLE]
            ledger = Path(output_dir) / f"{base}_reviewed_mediadive_ingredients.tsv"
            reviewed_ingredient.require(not ledger.exists(), "archive ledger destination exists")
            shutil.copyfile(source_ledger, ledger)
            ledger_identity = file_identity(ledger)
            reviewed_ingredient.require(
                ledger_identity["sha256"] == reviewed_ingredient.PINS[reviewed_ingredient.LEDGER_ROLE],
                "archived source ledger changed",
            )
            members.append(ledger)
            expected[ledger.name] = ledger_identity
            ingredient = {
                "reviewed_ingredient": {
                    "profile": profile,
                    "ledger": ledger.name,
                    "input_sha256": dict(reviewed_ingredient.PINS),
                }
            }
            for key, spec, body in ingredient_sources:
                coverage = Path(output_dir) / spec["file"]
                with coverage.open("xb") as stream:
                    stream.write(body)
                coverage_identity = file_identity(coverage)
                reviewed_ingredient.require(
                    coverage_identity["sha256"] == spec["sha256"],
                    "physical archive coverage differs",
                )
                members.append(coverage)
                expected[coverage.name] = coverage_identity
                ingredient["reviewed_ingredient"][key] = spec
        portable.append(
            {
                **ingredient,
                "source": record["source"],
                "participation": record["participation"],
                "generation": record["generation"],
                "summary": summary,
                "endpoint_state_counts": counts,
                "audit": {"name": destination.name, **identity},
                "interpretation": (
                    "Endpoint accounting is distinct from association completeness. "
                    "Unknown/unavailable endpoints support neither positive nor negative strain-growth assertions."
                ),
            }
        )
    return members, expected, portable
