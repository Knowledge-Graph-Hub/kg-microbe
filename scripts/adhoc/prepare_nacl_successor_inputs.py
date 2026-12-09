"""
Enroll and canary the reviewed NaCl material successor (MIM #1933, 2026-12-09).

Inputs are the actual native MIM export/readback and the saved v5 KG inputs.
Outputs are an immutable v6 roster, a private input directory and material-only
receipts. Original provider files, mapping assertions and v1-v5 remain fixed.
"""

import argparse
import json
from pathlib import Path

from kg_microbe.transform_utils.mediadive import input_manifest, material_coordinates
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json

ROOT = Path(__file__).resolve().parents[2]
V5 = "18b5119f0f931cad20a355cab334a1a7c8f17cf272145ae091350607e5635305"
MARKER = "80163e4f644b9164a48fa4f9f1cf5ec18535c72bda1537737632dc08e31ab77d"
TARGET = "12c3bd33f0c688c83acc52eb901a51279622ce35f9c31441b591130df9e9e4a9"
ROLE = "reviewed_permanent_material_coordinate_coverage_nacl"
REVIEW_HASHES = {
    "primary": "a3caf2b40285b5bed1b482d56e55c14d34d997fa53eec5c8f9ada5c92a64f94c",
    "skeptic": "cf968289674b43511eea4cde9d5b5c59a50814e068f9c07cbabcec5c859bbe5e",
}
require = input_manifest.require


def write(path, body):
    """Persist exclusively and verify the bytes from disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(body)
    require(path.read_bytes() == body, "persisted input differs")


def json_bytes(value):
    """Use the roster's existing human-readable JSON encoding."""
    return (json.dumps(value, indent=2) + "\n").encode()


def enroll(args):
    """Retain the v5 material roster and replace only the precisely reviewed NaCl selection."""
    previous = args.previous / "reviewed_ingredient_inputs_v5.json"
    raw = previous.read_bytes()
    require(content_sha256(raw) == V5, "different original v5 selection")
    spec = read_json(raw)
    package = args.native / "native-package"
    native_manifest = read_json((package / "manifest.json").read_bytes())
    for name, digest in native_manifest["files"].items():
        require(Path(name).name == name, "unsafe native package member")
        require(content_sha256((package / name).read_bytes()) == digest, "changed native package member")
    coverage = (package / "source-coordinate-coverage.json").read_bytes()
    doc = read_json(coverage)
    claims = read_json((args.native / "consumer-readback.json").read_bytes())
    require(
        claims["coverage_sha256"] == content_sha256(coverage)
        and claims["target"] == TARGET
        and claims["source_occurrences"] == 1654
        and claims["selected_supported"] == 1582
        and claims["remaining_open"] == 72,
        "different native consumer readback",
    )
    require(
        {role: pin["sha256"] for role, pin in doc["native_reviews"].items()} == REVIEW_HASHES,
        "different immutable review pair",
    )
    (material,) = [item for item in spec["materials"] if item["role"] == ROLE]
    require(material["compound_id"] == 43 and material["native_owner"] == "MIM:0001837", "different material")
    require(material["selected"] == 1 and material["total"] == 1654, "different preceding scope")
    require(doc["final_mapping"]["owner_assertions"] == [material["held"]], "changed external mapping hold")
    artifacts = input_manifest.artifact_paths(previous)
    input_manifest.verify_bodies({**{r: p.read_bytes() for r, p in artifacts.items()}, input_manifest.ROLE: raw})
    for role, path in artifacts.items():
        write(args.output / path.name, coverage if role == ROLE else path.read_bytes())
    material.update(target_sha=TARGET, selected=1582)
    spec["artifacts"][ROLE].update(sha256=content_sha256(coverage), claims_sha256=claims["consumer_claims_sha256"])
    body = json_bytes(spec)
    name = "reviewed_ingredient_inputs_v6.json"
    write(ROOT / "kg_microbe/profiles" / name, body)
    index_path = ROOT / "kg_microbe/profiles" / input_manifest.INDEX
    index = read_json(index_path.read_bytes())
    index["versions"][content_sha256(body)] = name
    index_path.write_bytes(json_bytes(index))
    require(read_json(index_path.read_bytes()) == index, "changed version index")
    write(args.output / name, body)
    selected = input_manifest.document(body)
    input_manifest.verify_bodies(
        {
            **{r: p.read_bytes() for r, p in input_manifest.artifact_paths(args.output / name).items()},
            input_manifest.ROLE: body,
        }
    )
    require(selected == spec, "different enrolled manifest")
    return {
        "previous_manifest_sha256": V5,
        "manifest_sha256": content_sha256(body),
        "native_manifest_sha256": content_sha256((package / "manifest.json").read_bytes()),
        "native_consumer_readback_sha256": content_sha256((args.native / "consumer-readback.json").read_bytes()),
        "coverage_sha256": content_sha256(coverage),
        "native_reviews": doc["native_reviews"],
        "source_id": "mediadive.ingredient:43",
        "owner_id": "MIM:0001837",
        "selected": 1582,
        "proposed_additions": 1581,
        "retained_control": 1,
        "remaining_open": 72,
        "external_mapping_disposition": material["held"]["disposition"],
        "production_authorized": False,
    }


def canary(args):
    """Resolve one original physical coordinate through the ordinary KG material path and registry."""
    from kg_microbe import ingredient_release_acceptance as gate

    raw = (args.previous / "source_finalization.json").read_bytes()
    require(content_sha256(raw) == MARKER, "different actual predecessor source")
    marker = read_json(raw)
    snapshots = dict(marker["consumed_inputs"])
    manifest = args.manifest.resolve(strict=True)
    manifest_bytes = manifest.read_bytes()
    spec = input_manifest.document(manifest_bytes)
    paths = input_manifest.artifact_paths(manifest)
    bodies = {r: p.read_bytes() for r, p in paths.items()}
    bodies[input_manifest.ROLE] = manifest_bytes
    input_manifest.verify_bodies(bodies)
    for role, path in {**paths, input_manifest.ROLE: manifest}.items():
        snapshots[role] = {"path": str(path), "sha256": content_sha256(bodies[role])}
    input_manifest.validate_snapshots(spec, snapshots, content_sha256(manifest_bytes))
    cohort = material_coordinates.selected_positions(spec, bodies, snapshots)
    positions = cohort.for_source("mediadive.ingredient:43")
    require(positions is not None, "missing selected material")
    solution = snapshots["mediadive_solutions"]
    original = Path(solution["path"]).read_bytes()
    require(content_sha256(original) == solution["sha256"], "changed original provider file")
    coordinate = "mediadive.solution:1004#recipe/8"
    row = read_json(original)["1004"]["recipe"][7]
    producer = MediaDiveTransform.__new__(MediaDiveTransform)
    producer._reviewed_material_positions = cohort
    result = producer.standardize_compound_id("43", row["compound"], source_record=row, source_assertion_id=coordinate)
    require(result == positions.enrollment.graph_owner, "ordinary canary did not select the reviewed owner")
    reviewed, owners, receipt, bindings = gate.load_registry_release(args.registry.resolve(strict=True))
    guard = gate.SourceAdmission()
    for binding in bindings.values():
        require(guard.capture(Path(binding["path"]))["sha256"] == binding["sha256"], "changed registry input")
    exact = gate.unambiguous_exact(reviewed.supported_rows, reviewed.withheld_rows)
    gate.verify_material_registry(reviewed, owners, receipt, exact, positions.enrollment)
    guard.verify()
    return {
        "coordinate": coordinate,
        "source_record_sha256": content_sha256(canonical_json(row)),
        "manifest_sha256": content_sha256(manifest_bytes),
        "previous_source_finalization_sha256": MARKER,
        "native_artifacts": len(paths),
        "material_owner": result,
        "registry_owner_verified": True,
        "external_mapping_disposition": positions.enrollment.held["disposition"],
        "production_authorized": False,
    }


def main():
    """Record one bounded acquisition or ordinary physical canary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("enroll", "canary"))
    for name in ("previous", "native", "output", "manifest", "registry"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    receipt = enroll(args) if args.mode == "enroll" else canary(args)
    write(args.receipt, json_bytes(receipt))
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
