"""Replay one previously admitted native ingredient coordinate for KG-Microbe #2037, 2026-12-09."""

import argparse
import json
from pathlib import Path

from kg_microbe.transform_utils.mediadive import input_manifest, material_coordinates
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json


def canary(manifest, previous, coordinate):
    """Resolve one original row with the ordinary producer and verify its immutable contextual inputs."""
    marker = read_json((previous / "source_finalization.json").read_bytes())
    input_manifest.require(
        marker["producer_native_inputs"]["reviewed_ingredient_profile"] == material_coordinates.PROFILE,
        "different preceding profile",
    )
    original_snapshots = marker["consumed_inputs"]
    manifest_bytes = manifest.read_bytes()
    bodies = {role: path.read_bytes() for role, path in input_manifest.artifact_paths(manifest).items()}
    bodies[input_manifest.ROLE] = manifest_bytes
    input_manifest.verify_bodies(bodies)
    snapshots = dict(original_snapshots)
    for role, path in input_manifest.artifact_paths(manifest).items():
        snapshots[role] = {"path": str(path), "sha256": content_sha256(bodies[role])}
    snapshots[input_manifest.ROLE] = {"path": str(manifest.absolute()), "sha256": content_sha256(manifest_bytes)}
    spec = input_manifest.document(manifest_bytes)
    input_manifest.validate_snapshots(spec, snapshots, content_sha256(manifest_bytes))
    materials = material_coordinates.selected_positions(spec, bodies, snapshots)
    solution = snapshots["mediadive_solutions"]
    data = Path(solution["path"]).read_bytes()
    input_manifest.require(content_sha256(data) == solution["sha256"], "different original provider file")
    parent, index = coordinate.split("#recipe/")
    row = read_json(data)[parent.removeprefix("mediadive.solution:")]["recipe"][int(index) - 1]
    producer = MediaDiveTransform.__new__(MediaDiveTransform)
    positions = materials.for_source("mediadive.ingredient:" + str(row["compound_id"]))
    input_manifest.require(positions is not None, "source material is outside the selected roster")
    producer._reviewed_material_positions = materials
    target = producer.standardize_compound_id(
        str(positions.enrollment.compound_id), row["compound"], source_record=row, source_assertion_id=coordinate
    )
    input_manifest.require(target == positions.enrollment.graph_owner, "canary is outside selected scope")
    return {
        "profile": input_manifest.PROFILE,
        "manifest_sha256": content_sha256(manifest_bytes),
        "native_artifacts": len(bodies) - 1,
        "source_row_sha256": content_sha256(canonical_json(row)),
        "material_owner": target,
        "external_mapping_disposition": positions.enrollment.held["disposition"],
    }


def main():
    """Persist and reread the finite canary's non-recipe audit summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "previous", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--coordinate", default="mediadive.solution:1176#recipe/2")
    args = parser.parse_args()
    result = canary(args.manifest, args.previous, args.coordinate)
    with args.output.open("x") as stream:
        stream.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    input_manifest.require(read_json(args.output.read_bytes()) == result, "canary readback differs")


if __name__ == "__main__":
    main()
