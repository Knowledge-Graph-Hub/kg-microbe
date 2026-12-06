"""Build or verify an identifier-only ingredient graph from explicitly selected scientific reviews."""

import argparse
import csv
import ctypes
import io
import json
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

from kg_microbe.ingredient_identifier_sources import (
    PACKAGES,
    decision_rows,
    digest,
    material_coordinates,
    package_decisions,
    safe_root,
)
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.mim_registry.registry import load_registry_release, require
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, read_json
from kg_microbe.utils.stable_ingredient_kgx import stable_graph_id

PROFILE = "kg-microbe-reviewed-ingredient-identifiers/v1"
FIELDS = {
    "nodes.tsv": ("id", "kind", "record_mapping_status"),
    "edges.tsv": ("subject", "predicate", "object"),
    "decisions.tsv": (
        "source",
        "disposition",
        "owner",
        "native_source_position",
        "source_manifest_sha256",
        "target_sha256",
        "decision_sha256",
        "primary_report_sha256",
        "skeptic_report_sha256",
    ),
    "occurrences.tsv": (
        "source",
        "native_occurrence_position",
        "ordinary_node_row",
        "ordinary_edge_row",
        "original_record_sha256",
        "ordinary_edge_sha256",
    ),
}
OWNER = re.compile(r"MIM\.ingredient:(?!0000000)[0-9]{7}")
SOURCE = re.compile(r"mediadive\.ingredient:[1-9][0-9]*")
HASH = re.compile(r"[0-9a-f]{64}")
STATUSES = {"AMBIGUOUS", "MAPPED", "UNMAPPED", "REJECTED"}


def _table(name, rows):
    """Write only the fixed scalar fields for this identifier table."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter="\t", quoting=csv.QUOTE_NONE, lineterminator="\n")
    writer.writerow(FIELDS[name])
    writer.writerows(rows)
    return stream.getvalue().encode()


def verify(directory, manifest_sha256):
    """Verify a transported identifier graph's exact inventory, external hash, schema, and graph closure."""
    directory = safe_root(directory)
    members = [*FIELDS, "manifest.json"]
    require(set(p.name for p in directory.iterdir()) == set(members), "Unexpected identifier graph inventory")
    audit = SourceAdmission()
    require(all((directory / name).resolve(strict=True) == directory / name for name in members), "Aliased output")
    content = audit.capture(directory / "manifest.json", retain=True)
    require(digest(content) == manifest_sha256, "Changed manifest")
    manifest = read_json(content)
    require(
        set(manifest) == {"profile", "selection_sha256", "release_sha256", "production_authorized", "files", "counts"}
        and manifest["profile"] == PROFILE
        and manifest["production_authorized"] is False,
        "Different identifier profile",
    )
    require(
        all(HASH.fullmatch(manifest[field]) for field in ("selection_sha256", "release_sha256"))
        and set(manifest["files"]) == set(FIELDS),
        "Invalid identifier manifest",
    )
    tables = {}
    for name, fields in FIELDS.items():
        raw = audit.capture(directory / name, retain=True)
        require(digest(raw) == manifest["files"][name], "Changed identifier table")
        reader = csv.reader(io.StringIO(raw.decode(), newline=""), delimiter="\t", quoting=csv.QUOTE_NONE)
        require(tuple(next(reader)) == fields, "Unexpected identifier columns")
        rows = list(reader)
        require(
            all(len(row) == len(fields) for row in rows) and raw == _table(name, rows), "Noncanonical identifier rows"
        )
        tables[name] = rows
    sources, owners = set(), {}
    for identifier, kind, status in tables["nodes.tsv"]:
        if kind == "permanent_ingredient":
            require(OWNER.fullmatch(identifier) and status in STATUSES and identifier not in owners, "Invalid owner")
            owners[identifier] = status
        else:
            require(
                kind == "reviewed_provider"
                and SOURCE.fullmatch(identifier)
                and not status
                and identifier not in sources,
                "Invalid provider",
            )
            sources.add(identifier)
    reviewed, accepted = set(), set()
    for source, status, owner, position, *pins in tables["decisions.tsv"]:
        require(
            source in sources
            and source not in reviewed
            and re.fullmatch("[1-9][0-9]*", position)
            and all(HASH.fullmatch(pin) for pin in pins)
            and pins[-1] != pins[-2],
            "Invalid decision evidence",
        )
        reviewed.add(source)
        if status == "SUPPORTED":
            # The native source assessment permits a positive claim for these two record statuses.
            require(owners.get(owner) in {"MAPPED", "UNMAPPED"}, "Unsupported or missing registered owner")
            accepted.add((source, "skos:exactMatch", owner))
        else:
            require(status == "WITHHOLD" and owner == "", "Invalid withheld subject")
    require(
        sources == reviewed and Counter(map(tuple, tables["edges.tsv"])) == Counter(accepted),
        "Identifier edge closure differs",
    )
    occurrence_keys, ordinals = set(), set()
    observed_sources = set()
    for source, position, node, edge, *pins in tables["occurrences.tsv"]:
        require(
            source in sources
            and all(re.fullmatch("[1-9][0-9]*", n) for n in (position, node, edge))
            and all(HASH.fullmatch(pin) for pin in pins),
            "Invalid evidence coordinate",
        )
        require((source, position) not in occurrence_keys and edge not in ordinals, "Duplicate original coordinate")
        occurrence_keys.add((source, position))
        ordinals.add(edge)
        observed_sources.add(source)
    require(observed_sources == sources, "Reviewed source lacks original observations")
    counts = {
        "registered_owners": len(owners),
        "reviewed_sources": len(sources),
        "supported": len(accepted),
        "withheld": len(sources) - len(accepted),
        "original_occurrences": len(occurrence_keys),
    }
    require(counts == manifest["counts"], "Identifier graph counts differ")
    audit.verify()
    return counts


def build(selector, output):
    """Revalidate the source and release authorities and write only identifiers and hashed evidence."""
    selector = Path(selector).absolute()
    audit = SourceAdmission()
    selection = read_json(audit.capture(selector, retain=True))
    require(
        set(selection) == {"profile", "registry", "ordinary_mediadive", "provider_solutions", "packages"}
        and selection["profile"] == PROFILE,
        "Unexpected identifier selector",
    )
    options = selection["packages"]
    require(
        isinstance(options, dict)
        and options
        and options.keys() <= (PACKAGES.keys() | {"native-original-kg-positions"}),
        "Unexpected reviewed scopes",
    )
    registry_selection = Path(selection["registry"])
    require(
        registry_selection.is_absolute() and registry_selection.resolve(strict=True) == registry_selection,
        "Invalid standalone registry selector",
    )
    _, owners, receipt, registry = load_registry_release(registry_selection)
    for ref in registry.values():
        require(audit.capture(ref["path"])["sha256"] == ref["sha256"], "Registry changed during admission")
    cases = []
    for scope, option in options.items():
        if scope == "native-original-kg-positions":
            from kg_microbe.original_ingredient_subset import subset_decisions

            cases.extend(subset_decisions(option, registry, audit))
        else:
            cases.extend(package_decisions(scope, option, registry, audit))
    decisions, edges = decision_rows(cases, owners)
    coordinates = material_coordinates(
        safe_root(selection["ordinary_mediadive"]), selection["provider_solutions"], cases, audit
    )
    nodes = [(stable_graph_id(owner), "permanent_ingredient", data["mapping_status"]) for owner, data in owners.items()]
    nodes.extend((row[0], "reviewed_provider", "") for row in decisions)
    rows = {"nodes.tsv": sorted(nodes), "edges.tsv": edges, "decisions.tsv": decisions, "occurrences.tsv": coordinates}
    products = {name: _table(name, table) for name, table in rows.items()}
    counts = {
        "registered_owners": len(owners),
        "reviewed_sources": len(decisions),
        "supported": len(edges),
        "withheld": len(decisions) - len(edges),
        "original_occurrences": len(coordinates),
    }
    manifest = {
        "profile": PROFILE,
        "selection_sha256": audit.capture(selector)["sha256"],
        "release_sha256": receipt["release_sha256"],
        "production_authorized": False,
        "files": {k: digest(raw) for k, raw in products.items()},
        "counts": counts,
    }
    products["manifest.json"] = canonical_json(manifest) + b"\n"
    audit.verify()
    return _publish(output, products)


def _publish(output, products):
    """Read back private staged files before atomically publishing a previously absent directory."""
    output = Path(output).absolute()
    require(
        not output.exists() and not output.is_symlink() and output.parent.resolve(strict=True) == output.parent,
        "A new unaliased destination is required",
    )
    pin = digest(products["manifest.json"])
    with tempfile.TemporaryDirectory(prefix=".ingredient-ids-", dir=output.parent) as temporary:
        stage = Path(temporary) / "graph"
        stage.mkdir(mode=0o700)
        for name, raw in products.items():
            with (stage / name).open("xb") as stream:
                stream.write(raw)
        verify(stage, pin)
        # POSIX rename(2) can replace an existing empty directory. Use the
        # platform's exclusive rename so concurrent writers cannot displace it.
        if os.name == "nt":
            stage.rename(output)
        else:
            libc = ctypes.CDLL(None, use_errno=True)
            old, new = os.fsencode(stage), os.fsencode(output)
            if sys.platform == "darwin":
                result = libc.renamex_np(old, new, 4)  # RENAME_EXCL
            elif sys.platform.startswith("linux"):
                result = libc.renameat2(-100, old, -100, new, 1)  # AT_FDCWD / RENAME_NOREPLACE
            else:
                raise OSError("Exclusive directory rename unavailable")
            if result:
                error = ctypes.get_errno()
                raise OSError(error, os.strerror(error), output)
    verify(output, pin)
    return pin


def main():
    """Write a new identifier graph or verify an independently pinned transport."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--selection", type=Path)
    action.add_argument("--readback", metavar="MANIFEST_SHA256")
    args = parser.parse_args()
    print(
        json.dumps(
            verify(args.output, args.readback)
            if args.readback
            else {"manifest_sha256": build(args.selection, args.output)},
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
