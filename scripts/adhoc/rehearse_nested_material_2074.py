"""Register the 5980 intake or replay one native stock reference and its derived role (KG #2074, 2026-12-09)."""

import argparse
import csv
import io
import json
import tarfile
from pathlib import Path

from kg_microbe.transform_utils.mediadive import input_manifest as roster
from kg_microbe.transform_utils.mediadive import nested_material as nested
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, read_json
from kg_microbe.utils.ingredient_bundle_contract import content_sha256 as sha

PREVIOUS = "7794f6dbe6db8a5442f04b02b1a365f78cd05ff2bfbdbff1eb11a6e7ed3e4ac6"
PACKET = "4defd66ae7c1441c1d6b22c6c385c202f3e3b87bcd167af889fec4706f7acf97"
COMPANION = "a34f256f107a92147cbc081a5dcd2239b514b66be5e8f3541f39aefd1459144c"


def register(args):
    """Retain the predecessor version and select the one new reviewed stock from the physical downloads."""
    base, body, companion = (p.read_bytes() for p in (args.previous, args.packet, args.companion))
    roster.require(
        (sha(base), sha(body), sha(companion)) == (PREVIOUS, PACKET, COMPANION), "different intake acquisition"
    )
    packet = read_json(body)
    owner = packet["owner"]
    spec = roster.document(base)
    with tarfile.open(fileobj=io.BytesIO(companion), mode="r:gz") as archive:
        records = csv.DictReader(io.TextIOWrapper(archive.extractfile("mim_nodes.tsv")), delimiter="\t")
        (node,) = (record for record in records if record["id"] == owner["mim_id"])
    roster.require(sha(canonical_json(node)) == owner["ingredient_node_sha256"], "different registered stock node")
    spec["nested_stock"] = {
        "role": nested.ROLE,
        "source_id": packet["source_id"],
        "native_owner": owner["mim_id"],
        "owner_sha256": owner["owner_sha256"],
        "owner_name": node["name"],
        "positions": packet["packet_positions"],
        "coordinate_set_sha256": packet["coordinates_sha256"],
        "definition_sha256": packet["source_definition_sha256"],
        "companion_sha256": COMPANION,
    }
    spec["artifacts"][nested.ROLE] = {"filename": "stock-5980-intake.json", "sha256": PACKET}
    nested.Positions(spec, body)
    return spec


def canary(args):
    """Read the authentic original and persist one pair of role assertions checked by ordinary source readers."""
    marker = read_json((args.source / "source_finalization.json").read_bytes())
    snapshots = marker["consumed_inputs"]
    roles = roster.artifact_paths(args.manifest)
    bodies = {role: path.read_bytes() for role, path in roles.items()}
    bodies[roster.ROLE] = args.manifest.read_bytes()
    roster.verify_bodies(bodies)
    positions = nested.from_bodies(bodies)
    original = Path(snapshots["mediadive_solutions"]["path"]).read_bytes()
    roster.require(sha(original) == snapshots["mediadive_solutions"]["sha256"], "different native solutions")
    data = read_json(original)
    positions.check_definition(data)
    edges = (args.source / "edges.tsv").read_bytes()
    roster.require(sha(edges) == marker["members"]["edges.tsv"]["sha256"], "different finalized graph")
    for row in csv.DictReader(io.StringIO(edges.decode()), delimiter="\t", quoting=csv.QUOTE_NONE):
        locator = row.get("source_assertion_id", "")
        if positions.record_sha(locator) is None:
            continue
        parent, pos = locator.split("#recipe/")
        raw = data[parent.split(":")[1]]["recipe"][int(pos) - 1]
        roster.require(row["source_record"].encode() == canonical_json(raw), "different authentic original")
        native_seen, derived_seen = set(), set()
        positions.observe_native(row, native_seen)
        result = positions.edge(locator, row["source_record"])
        positions.observe_material(result, derived_seen)
        roster.require(len(native_seen) == 1 and native_seen == derived_seen, "different test claim")
        return {
            "manifest_sha256": sha(bodies[roster.ROLE]),
            "packet_sha256": PACKET,
            "native_child": positions.source_id,
            "owner": positions.owner,
            "coordinate_sha256": native_seen.pop(),
            "source_record_sha256": sha(canonical_json(raw)),
            "derived_edge": result,
            "graph_positions_admitted": 0,
        }
    raise ValueError("No authentic selected source occurrence")


def main():
    """Create and reopen the versioned roster or a one-position physical canary."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, fields in (("register", ("previous", "packet", "companion")), ("canary", ("source", "manifest"))):
        case = sub.add_parser(name)
        for key in (*fields, "output"):
            case.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    result = register(args) if args.command == "register" else canary(args)
    raw = json.dumps(result, indent=2, ensure_ascii=False).encode() + b"\n"
    with args.output.open("xb") as stream:
        stream.write(raw)
    roster.require(args.output.read_bytes() == raw, "different persisted output")
    print(sha(raw))


if __name__ == "__main__":
    main()
