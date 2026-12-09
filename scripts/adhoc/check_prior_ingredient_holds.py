"""Read a pinned archive's physical KG node and edge tables for the two known holds, issue #2039, 2026-12-09."""

import argparse
import json
import tarfile
from pathlib import Path

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.mediadive import reviewed_ingredient as jcm
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.utils.ingredient_bundle_contract import read_json


def inspect(path, expected_sha):
    """Verify one unambiguous physical graph pair and report hits without copying source records."""
    guard = SourceAdmission()
    identity = guard.capture(path)
    jcm.require(identity["sha256"] == expected_sha, "different selected physical archive")
    counts = {}
    with tarfile.open(path, mode="r:gz") as archive:
        names = archive.getnames()
        jcm.require(len(set(names)) == len(names) and all(item.isfile() for item in archive), "invalid archive members")
        manifest = read_json(archive.extractfile("manifest.json").read())
        members = manifest["members"]
        jcm.require(set(names) == set(members) | {"manifest.json"}, "different physical member set")
        nodes = [name for name in members if name == "nodes.tsv" or name.endswith("_nodes.tsv")]
        edges = [name for name in members if name == "edges.tsv" or name.endswith("_edges.tsv")]
        jcm.require(
            len(nodes) == len(edges) == 1 and nodes[0][:-9] == edges[0][:-9], "expected one physical graph pair"
        )
        tables = (
            (nodes[0], {"id", "xref", "synonym", "same_as"}, jcm.HELD_IDENTITY.alias, water.HELD_IDENTITY.alias),
            (
                edges[0],
                {"subject", "object", "predicate", "relation"},
                jcm.HELD_IDENTITY.mapping,
                water.HELD_IDENTITY.mapping,
            ),
        )
        for name, required, jcm_check, water_check in tables:
            checks = (("jcm_403", jcm_check), ("water", water_check))
            hits = {owner: 0 for owner, _ in checks}
            with jcm._graph_member(archive.extractfile, members, name) as rows:
                jcm.require(required <= set(rows.fieldnames or []), "different physical graph columns")
                for row in rows:
                    for owner, test in checks:
                        hits[owner] += test(row)
            counts[name] = {"member": members[name], "held_pair_hits": hits}
    guard.verify()
    return {"archive_sha256": expected_sha, "checked_graph": counts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("sha256", help="independently selected physical archive checksum")
    arguments = parser.parse_args()
    result = inspect(arguments.archive, arguments.sha256)
    print(json.dumps(result, sort_keys=True, indent=2))
    raise SystemExit(int(any(sum(item["held_pair_hits"].values()) for item in result["checked_graph"].values())))
