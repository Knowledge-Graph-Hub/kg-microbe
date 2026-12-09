"""Register a reviewed stock or replay one original position and its derived role (KG #2074, 2026-12-09)."""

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
from kg_microbe.utils.source_finalization import SourceFinalizationRequired

PREVIOUS = "7794f6dbe6db8a5442f04b02b1a365f78cd05ff2bfbdbff1eb11a6e7ed3e4ac6"
PACKET = "4defd66ae7c1441c1d6b22c6c385c202f3e3b87bcd167af889fec4706f7acf97"
STOCK_777 = "f00c3a0649b7e537c0372d986bfb9dca7b619fb4b7c7d3f4846afa7d4b1252a4"
V3 = "053eb2855359a810cefb31f20311f17ccc4e4ae309d11f637a0dc1d9324a5009"
V3_MARKER = "163a8e723fb1784bc036444d53946903d6209d947fba4e28ddd162bfa376a5f7"
COMPANION = "a34f256f107a92147cbc081a5dcd2239b514b66be5e8f3541f39aefd1459144c"
V4 = "6b50e9e1374aef6f0e5fcaf7db47c3481cb78e04a9eb8b92edb80f8f70d5c63a"
V4_MARKER = "a3a9534d3bc597d6731786a24b3906386b28b35d78e669eda828a103eef87a5d"
STOCK_241 = "0e2d05b50c26103af76cc3a25b4e17465e180acfdd8a3b90d1b18fc6242dc964"
V6 = "336cfed81544dc31795fbe56bb7fa0f03b40a341fb67322fab899312373a58a6"
V6_MARKER = "16ee32e192b1b859f356893adeb3371babdb52fabad00b488d0aa1810d66a260"
STOCK_4178 = "c296287fd98694ff2c1b63ee36ef71e98791d4e58b6be057084c69d33c4bb1ec"
REGISTRATION = {5980: (PREVIOUS, PACKET), 777: (V3, STOCK_777), 241: (V4, STOCK_241), 4178: (V6, STOCK_4178)}
CANARY_MARKERS = {777: (V3_MARKER, "5980"), 241: (V4_MARKER, "777"), 4178: (V6_MARKER, "v6")}


def check_provider_urls(stock):
    """Exercise URL-form homonym edges and resolving node aliases against the selected native packet."""
    roster.require(stock.source_id == "mediadive.solution:4178", "expected stock 4178")
    checked = 0
    for source_id in stock.same_name_ids:
        number = source_id.split(":")[1]
        for path in (f"solution/{number}/", f"download/solution/{number}", f"download/solution/{number}/pdf"):
            url = "https://mediadive.dsmz.de/" + path
            for left, right in ((stock.owner, url), (url, stock.owner)):
                edge = {"subject": left, "object": right, "predicate": "skos:exactMatch"}
                for operation, arguments, reason in (
                    (stock.observe_material, (edge, set()), "identity mapping"),
                    (stock.observe_node, ({"id": left, "xref": right},), "resolving alias"),
                ):
                    try:
                        operation(*arguments)
                    except SourceFinalizationRequired as exc:
                        roster.require(reason in str(exc), "graph guard rejected a different fact")
                    else:
                        raise ValueError("accepted a homonymous provider URL as an equivalent graph identity")
                    checked += 1
    return checked


def register(args):
    """Retain the predecessor version and select the one new reviewed stock from the physical downloads."""
    base, body, companion = (p.read_bytes() for p in (args.previous, args.packet, args.companion))
    previous_sha, packet_sha = REGISTRATION[args.stock]
    roster.require(
        (sha(base), sha(body), sha(companion)) == (previous_sha, packet_sha, COMPANION), "different intake acquisition"
    )
    packet = read_json(body)
    owner = packet["owner"]
    spec = roster.document(base)
    with tarfile.open(fileobj=io.BytesIO(companion), mode="r:gz") as archive:
        records = csv.DictReader(io.TextIOWrapper(archive.extractfile("mim_nodes.tsv")), delimiter="\t")
        (node,) = (record for record in records if record["id"] == owner["mim_id"])
    roster.require(sha(canonical_json(node)) == owner["ingredient_node_sha256"], "different registered stock node")
    role = nested.ROLE if args.stock == 5980 else f"{nested.ROLE}_{args.stock}"
    entry = {
        "role": role,
        "source_id": packet["source_id"],
        "native_owner": owner["mim_id"],
        "owner_sha256": owner["owner_sha256"],
        "owner_name": node["name"],
        "positions": packet["packet_positions"],
        "coordinate_set_sha256": packet["coordinates_sha256"],
        "definition_sha256": packet["source_definition_sha256"],
        "companion_sha256": COMPANION,
    }
    if args.stock != 5980:
        entry.update({key: packet[key] for key in ("same_name_source_ids", "generic_label_disposition")})
        if "nested_stock" in spec:
            spec["nested_stocks"] = [spec.pop("nested_stock")]
        spec["nested_stocks"].append(entry)
    else:
        spec["nested_stock"] = entry
    spec["artifacts"][role] = {"filename": f"stock-{args.stock}-intake.json", "sha256": packet_sha}
    release_body = None
    if args.stock == 4178:
        roster.require(args.release is not None, "stock 4178 requires the original mapping archive")
        entry["external_mapping_commitments"] = owner["external_mapping_commitments"]
        release_body = args.release.read_bytes()
    nested.Positions(spec, body, entry, release_body)
    return spec


def canary(args):
    """Read the authentic original and persist one pair of role assertions checked by ordinary source readers."""
    marker_bytes = (args.source / "source_finalization.json").read_bytes()
    if args.stock in CANARY_MARKERS:
        expected, previous_stock = CANARY_MARKERS[args.stock]
        roster.require(sha(marker_bytes) == expected, f"different finalized {previous_stock} source canary baseline")
    marker = read_json(marker_bytes)
    snapshots = marker["consumed_inputs"]
    roles = roster.artifact_paths(args.manifest)
    bodies = {role: path.read_bytes() for role, path in roles.items()}
    bodies[roster.ROLE] = args.manifest.read_bytes()
    roster.verify_bodies(bodies)
    positions = nested.from_bodies(bodies)
    stock = positions.for_source(f"mediadive.solution:{args.stock}")
    roster.require(stock is not None, "requested stock is outside the selected roster")
    original = Path(snapshots["mediadive_solutions"]["path"]).read_bytes()
    roster.require(
        sha(original)
        == snapshots["mediadive_solutions"]["sha256"]
        == read_json(bodies[roster.ROLE])["provider_inputs"]["solutions"],
        "different native solutions",
    )
    data = read_json(original)
    positions.check_definition(data)
    edges = (args.source / "edges.tsv").read_bytes()
    roster.require(sha(edges) == marker["members"]["edges.tsv"]["sha256"], "different finalized graph")
    for row in csv.DictReader(io.StringIO(edges.decode()), delimiter="\t", quoting=csv.QUOTE_NONE):
        locator = row.get("source_assertion_id", "")
        if stock.record_sha(locator) is None or (args.locator is not None and locator != args.locator):
            continue
        parent, pos = locator.split("#recipe/")
        raw = data[parent.split(":")[1]]["recipe"][int(pos) - 1]
        roster.require(row["source_record"].encode() == canonical_json(raw), "different authentic original")
        native_seen, derived_seen = set(), set()
        positions.observe_native(row, native_seen)
        result = positions.edge(locator, row["source_record"])
        positions.observe_material(result, derived_seen)
        roster.require(len(native_seen) == 1 and native_seen == derived_seen, "different test claim")
        receipt = {
            "manifest_sha256": sha(bodies[roster.ROLE]),
            "packet_sha256": stock.packet_sha,
            "native_child": stock.source_id,
            "owner": stock.owner,
            "coordinate_sha256": native_seen.pop(),
            "source_record_sha256": sha(canonical_json(raw)),
            "derived_edge": result,
            "graph_positions_admitted": 0,
        }
        if getattr(args, "check_name_scope", False):
            receipt["provider_url_edges_and_aliases_refused"] = check_provider_urls(stock)
        return receipt
    raise ValueError("No authentic selected source occurrence")


def main():
    """Create and reopen the versioned roster or a one-position physical canary."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, fields in (("register", ("previous", "packet", "companion")), ("canary", ("source", "manifest"))):
        case = sub.add_parser(name)
        case.add_argument("--stock", type=int, choices=tuple(REGISTRATION), default=5980)
        if name == "canary":
            case.add_argument("--locator")
            case.add_argument("--check-name-scope", action="store_true")
        else:
            case.add_argument("--release", type=Path)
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
