"""
Audit historical MediaDive gaps against CultureMech (#2213, 2027-01-01).

Read the frozen catalog and normalized Git tree, KG-Microbe source
generation and optional CultureMech API snapshots. Report evidence for
unlinked provider IDs. No recipe or ingredient decisions.
"""

import argparse
import csv
import hashlib
import io
import json
import os
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

import yaml

MEDIUM = "mediadive.medium:"
STOCK = "mediadive.solution:"
PILOT = STOCK + "2269"
COMMIT = "5430a6f98c45d75cc277b24e85f0d3632e334b97"
CATALOG_PATH = "data/culturemech_recipe_catalog.tsv"
NORMALIZED_PATH = "data/normalized_yaml"
ACTIVE_COUNT = 15915
GAP_COUNTS = {"mediadive.solution": 671, "mediadive.medium": 13}
TREE = "51a8acb97ff9b29f1615e49895c29cd453b63a9f"
CATALOG = "555255b82afab978aa7de3393b29a9cf48a490ff"
CATALOG_HASH = "1afa4c9798851b24b5442d76ab55bb1cd0bbddc6d4ba63759c85d39f90817b31"
LINKED_HASH = "a8b7446afc3653eaf56cda7fe5a2f0e97571d76872793c4fe1549729938a6b91"
RAW = {
    "media_detailed.json": "82a7d02a5a85378d6acaa535c5d4e07a2fe3ede5c5cb743bee0892eed738bb81",
    "solutions.json": "5b136571fa52fb2a698069d6ce7117717bb6eb4c572fa3b9a6af167e7d054e63",
}
API = {
    "mediadive_api_media.json": "d123d6dd165dd72966fc0e6740d2a2808a2846fbca82188524766c2b9e51a100",
    "mediadive_api_solutions.json": "87647a69b5573b119dedf6cb1c8c76129b3e8b3a43eaae2d1cabf99519bb24c2",
}


def check(condition, reason):
    """Fail on evidence drift."""
    if not condition:
        raise ValueError(reason)


def sha(data):
    """Return a digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def encode(value):
    """Use the same stable encoding as the MediaDive recipe assertions."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def captures(folder, manifest):
    """Only parse bytes that passed the historical digest check."""
    result = []
    for name, expected in manifest.items():
        data = (folder / name).read_bytes()
        check(sha(data) == expected, f"Unexpected bytes for {name}")
        result.append(json.loads(data))
    return result


def catalog(repo):
    """Check active catalog membership against the pinned normalized Git tree."""
    git = ["git", "--no-replace-objects", "-C", str(repo)]
    resolved = (
        subprocess.check_output(  # noqa: S603 - fixed revision and paths
            [*git, "rev-parse", f"{COMMIT}:{CATALOG_PATH}", f"{COMMIT}:{NORMALIZED_PATH}"]
        )
        .decode()
        .splitlines()
    )
    check(resolved == [CATALOG, TREE], "CultureMech revision and paths disagree with pinned objects")
    raw = subprocess.check_output([*git, "cat-file", "blob", CATALOG])  # noqa: S603 - pinned Git blob, no shell
    check(sha(raw) == CATALOG_HASH, "Catalog changed")
    active, seen = {}, set()
    for row in csv.DictReader(io.StringIO(raw.decode()), delimiter="\t"):
        name, owner = row["file_path"], row["culturemech_id"]
        check(owner and owner not in seen, "Duplicate catalog ID")
        seen.add(owner)
        if row["lifecycle_status"] == "ACTIVE":
            check(name and name not in active, "Duplicate catalog path")
            active[name] = owner
    blobs = {}
    listing = subprocess.check_output([*git, "ls-tree", "-rz", TREE])  # noqa: S603 - pinned Git tree, no shell
    for item in listing.decode().split("\0"):
        if item.endswith((".yaml", ".yml")):
            head, path = item.split("\t", 1)
            mode, kind, oid = head.split()
            check(kind == "blob" and mode in {"100644", "100755"}, "Unexpected catalog member")
            blobs[NORMALIZED_PATH + "/" + path] = oid
    check(len(active) == ACTIVE_COUNT and active.keys() == blobs.keys(), "Catalog and normalized paths differ")
    return git, active, blobs


def project(name, owner, data):
    """Only explicit structured references can count toward coverage."""
    row = yaml.load(data, Loader=yaml.CSafeLoader) if hasattr(yaml, "CSafeLoader") else yaml.safe_load(data)
    check(row["id"] == owner, "Mismatched CultureMech owner")
    medium = ((row.get("media_term") or {}).get("term") or {}).get("id") or ""
    stock = (row.get("term") or {}).get("id") or ""
    check(not (medium and stock), "Mixed record types")
    primary = medium or stock
    source = primary if primary.startswith("mediadive.") else ""
    similar = row.get("kg_microbe_match") or ""
    if source:
        check(source.startswith(MEDIUM if medium else STOCK), "Wrong source role")
    return dict(file=name, record_id=owner, sha256=sha(data), source_ref=source, ingredient_match=similar)


def references(git, active, blobs):
    """Check the historical direct and ingredient-match fields against the original audit."""
    linked = hashlib.sha256()
    refs = defaultdict(list)
    with subprocess.Popen(  # noqa: S603 - fixed Git arguments, only blob IDs from the pinned tree go to stdin
        [*git, "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        for name, owner in sorted(active.items()):
            oid = blobs[name]
            proc.stdin.write(oid.encode() + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().decode().split()
            check(len(header) == 3, "Unexpected Git response")
            got, kind, size = header
            check((got, kind) == (oid, "blob"), "Unexpected Git response")
            check(size.isdecimal(), "Invalid Git blob size")
            data = proc.stdout.read(int(size))
            check(len(data) == int(size) and proc.stdout.read(1) == b"\n", "Truncated Git response")
            item = project(name, owner, data)
            if item["source_ref"]:
                refs[item["source_ref"]].append(owner)
            if item["source_ref"] or item["ingredient_match"]:
                linked.update((json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n").encode())
        proc.stdin.close()
        check(proc.wait() == 0, "Git failed")
    check(linked.hexdigest() == LINKED_HASH, "Linked catalog projection changed")
    return refs


def verify_copies(records, embedded):
    """Count nested positions from a single parent only after checking the complete ordered recipe."""
    for key, copies in embedded.items():
        parent = records.get(key)
        for _, _, copy in copies:
            if parent is None:
                # Keep standalone absence explicit for a leaf with only an embedded definition.
                check(
                    not any(is_child(item) for item in copy.get("recipe") or []),
                    "Embedded child without a standalone parent",
                )
            else:
                check(
                    encode(copy.get("recipe")) == encode(parent.get("recipe")),
                    "Embedded recipe differs from standalone parent",
                )


def index_api(media, solutions):
    """Keep standalone definitions separate from copies embedded in media."""
    records = {}
    embedded = defaultdict(list)
    for prefix, packet in ((MEDIUM, media), (STOCK, solutions)):
        check(packet["count"] == len(packet["data"]), "Partial API capture")
        for entry in packet["data"]:
            key = prefix + str((entry["medium"] if prefix == MEDIUM else entry)["id"])
            check(key not in records, "Duplicate API key")
            records[key] = entry
            if prefix == MEDIUM:
                for position, child in enumerate(entry.get("solutions", []), 1):
                    embedded[STOCK + str(child["id"])].append((key, position, child))
            else:
                shape(entry, key)
    verify_copies(records, embedded)
    return records, embedded


def shape(record, key):
    """Distinguish a missing record from a record without a named compound."""
    if record is None:
        return "missing"
    if key.startswith(MEDIUM):
        return "medium"
    if not record.get("recipe"):
        return "no_recipe"
    children = [is_child(item) for item in record["recipe"]]
    if all(children):
        return "nested_only"
    if any(item.get("compound") for item in record["recipe"]):
        return "named_compound"
    return "no_named_compound"


def is_child(item):
    """Distinguish a solution reference from a compound or an untyped recipe item."""
    if item.get("solution_id") is None:
        return False
    check(item.get("compound_id") is None and not item.get("compound"), "Ambiguous component")
    return True


def inventory(media, solutions):
    """Use one-based array positions for raw recipe coordinates."""
    records = {}
    embedded, nested = defaultdict(list), defaultdict(list)
    for mid, medium in media.items():
        check(str(medium["medium"]["id"]) == mid, "Wrong medium ID")
        records[MEDIUM + mid] = medium
        for position, item in enumerate(medium.get("solutions", []), 1):
            embedded[STOCK + str(item["id"])].append((MEDIUM + mid, position, item))
    for sid, solution in solutions.items():
        parent = STOCK + sid
        check(str(solution["id"]) == sid, "Wrong solution ID")
        records[parent] = solution
        for position, item in enumerate(solution.get("recipe") or [], 1):
            if is_child(item):
                nested[STOCK + str(item["solution_id"])].append(
                    dict(parent=parent, coordinate=f"{parent}#recipe/{position}", item=item)
                )
    verify_copies(records, embedded)
    return records, embedded, nested


def gaps(native, refs, api=None, pilot=False):
    """Retain all nested references to missing IDs, including parent context."""
    records, embedded, nested = native
    targets = (records.keys() | embedded.keys() | nested.keys()) - refs.keys()
    if pilot:
        check(PILOT in targets, "Expected pilot gap missing")
        targets = {PILOT}
    for key in sorted(targets):
        source = records.get(key)
        linked = []
        for item in nested.get(key, []):
            parent = item["parent"]
            raw_parent = encode(records[parent])
            edge = dict(**item, parent_ids=refs.get(parent, []), parent_sha256=sha(raw_parent))
            if api is not None:
                older = api[0].get(parent)
                old_parent = encode(older) if older is not None else None
                edge["parent_cm_sha256"] = sha(old_parent) if old_parent is not None else None
                edge["parent_same_payload"] = old_parent == raw_parent if old_parent is not None else None
            linked.append(edge)
        result = dict(
            source=key,
            definition=shape(source, key),
            source_sha256=sha(encode(source)) if source else None,
            nested=linked,
            assignment_authorized=False,
        )
        for label, copies in (("kgm", embedded), ("cm", None if api is None else api[1])):
            if copies is None:
                continue
            result[label + "_embedded"] = [
                dict(
                    medium=mid,
                    medium_ids=refs.get(mid, []),
                    shape=shape(row, key),
                    sha256=sha(encode(row)),
                    coordinate=f"{mid}#solutions/{position}",
                    item=row,
                )
                for mid, position, row in copies.get(key, [])
            ]
        if api is not None:
            other = api[0].get(key)
            result["cm_capture"] = shape(other, key)
            result["cm_sha256"] = sha(encode(other)) if other else None
            result["same_payload"] = encode(other) == encode(source) if other and source else None
        yield result


def summarize(rows, compared):
    """Report aggregate gap evidence without exposing recipe contents."""
    stocks = [r for r in rows if r["source"].startswith(STOCK)]
    totals, occurrences = Counter(), Counter()
    for row in stocks:
        totals[row["definition"]] += 1
        occurrences[row["definition"]] += len(row["nested"])
    result = dict(
        solution_shapes=dict(totals),
        nested_positions=dict(occurrences),
        referenced_children=sum(bool(row["nested"]) for row in stocks),
        kgm_embedded_positions=sum(len(row["kgm_embedded"]) for row in stocks),
    )
    if compared:
        result["cm_embedded_positions"] = sum(len(row["cm_embedded"]) for row in stocks)
        parents = Counter(edge["parent_same_payload"] for row in stocks for edge in row["nested"])
        result["nested_parent_comparison"] = dict(equal=parents[True], different=parents[False], missing=parents[None])
        result["different_standalone_solutions"] = sum(row["same_payload"] is False for row in stocks)
        media = (row for row in rows if row["source"].startswith(MEDIUM))
        result["identical_media"] = sum(row["same_payload"] is True for row in media)
    return result


def run(args):
    """Plan without writing, or emit one complete report to a new file."""
    check(not args.pilot or args.output is not None, "--pilot requires --output")
    if args.output is not None:
        check(args.output.parent.is_dir(), "Output directory missing")
        check(not args.output.exists() and not args.output.is_symlink(), "Use a new output")
    native = inventory(*captures(args.generation, RAW))
    api = index_api(*captures(args.capture, API)) if args.capture else None
    inputs = catalog(args.culturemech)
    report = dict(
        culturemech_commit=COMMIT,
        catalog_path=CATALOG_PATH,
        catalog_oid=CATALOG,
        catalog=CATALOG_HASH,
        normalized_path=NORMALIZED_PATH,
        tree=TREE,
        kgm=RAW,
        cm=API if api else None,
        assignment_authorized=False,
        cross_audit_lineage_verified=False,
    )
    if not args.output:
        return dict(**report, mode="plan", catalog_records=len(inputs[1]))
    refs = references(*inputs)
    rows = list(gaps(native, refs, api, args.pilot))
    counts = Counter(row["source"].split(":")[0] for row in rows)
    expected = {"mediadive.solution": 1} if args.pilot else GAP_COUNTS
    check(counts == expected, "Unexpected gap set")
    report.update(pilot=args.pilot, linked=LINKED_HASH, counts=counts, summary=summarize(rows, api is not None))
    payload = encode(dict(**report, rows=rows)) + b"\n"
    with open(args.output, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as handle:
        handle.write(payload)
    check(args.output.read_bytes() == payload, "Report did not persist")
    return dict(**report, sha256=sha(payload))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generation", type=Path, required=True)
    parser.add_argument("--culturemech", type=Path, required=True)
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--output", type=Path)
    print(json.dumps(run(parser.parse_args()), sort_keys=True))
