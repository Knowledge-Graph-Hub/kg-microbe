"""Qualify the complete canonical ordinary KGM graph with the independently reviewed MIM registry."""

import csv
import hashlib
import io
import json
import re
import sqlite3
import tarfile
from pathlib import Path

import yaml

from kg_microbe.transform_utils.mim_registry.graph import external_target
from kg_microbe.transform_utils.mim_registry.overlay import (
    SUPPORTED,
    UNIFIED,
    namespace_readback,
    node_identity,
    read_graph,
)
from kg_microbe.transform_utils.mim_registry.registry import SOURCE, require
from kg_microbe.utils.graph_schema import canonical_header, canonical_tsv_rows
from kg_microbe.utils.tsv_io import tsv_dict_writer

ARCHIVE = "merged-kg-reviewed-registry"
ORDINARY = "ordinary_default_reviewed_mim"
CANONICAL = "926c238e577931db06f6674ec96bdf0d85d185a7bcc5028ed6f5bde293d5d1d2"
TEMPLATE = "2dd530723dd2c119ae075d2564600b8561914ee984019140bd0b47a32bdb5631"
PAIR = {"ingredient_mappings.sssom.tsv": SUPPORTED, "kgmicrobe_unified_entity_mappings.sssom.tsv.gz": UNIFIED}


def _private_identifier(value):
    """Reserve permanent graph IDs and unqualified numerical ingredient aliases in ordinary input."""
    return value.startswith(("MIM.ingredient:", "MIM.assertion:")) or re.fullmatch(r"MIM:[0-9]{7}", value)


def _payload(row, nodes):
    """Compare every nonempty value, including the assertion's native ID, with canonical list semantics."""
    data = node_identity(row) if nodes else {key: value for key, value in row.items() if value}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).digest()


class DefaultRegistryOverlay:
    """Bind a whole ordinary before-image to the exact 15 original producer generations and MIM release."""

    archive_name = ARCHIVE
    template_name = "merge.reviewed-registry.yaml"
    template_sha256 = TEMPLATE
    output_name = "merged-reviewed-registry"
    source_claims = ()

    def __init__(self, config, admission, paths, output):
        """Accept only the canonical generated configuration and actual original producer members."""
        root = Path(__file__).resolve().parents[2]
        canonical = root / "merge.yaml"
        template = root / self.template_name
        require(admission.capture(canonical)["sha256"] == CANONICAL, "Different ordinary default configuration")
        canonical_config = yaml.safe_load(canonical.read_bytes())
        require(
            admission.capture(template)["sha256"] == self.template_sha256, "Different reviewed full registry template"
        )
        require(
            config == yaml.safe_load(template.read_bytes()), "Select the complete generated reviewed registry profile"
        )
        native = getattr(admission, "mim_registry_build", None)
        require(
            native and not config["configuration"].get("allow_unfinalized_sources"),
            "Full registry requires strict native admission",
        )
        directory, build = native
        require(output == root / "data" / self.output_name, "Unqualified full registry destination")
        canonical_sources = canonical_config["merged_graph"]["source"]
        complete = config["merged_graph"]["source"]
        require(
            list(complete) == [*canonical_sources, SOURCE]
            and all(complete[key] == settings for key, settings in canonical_sources.items()),
            "Missing or reordered canonical ordinary graph sources",
        )
        ordinary = [root / name for settings in canonical_sources.values() for name in settings["input"]["filename"]]
        registry_files = [directory / name for name in ("nodes.tsv", "edges.tsv")]
        require(
            [Path(p).resolve() for p in paths] == ordinary + registry_files
            and directory == root.parent / "reviewed-mim-registry/transformed/mim_registry"
            and len(ordinary) == len(set(ordinary)) == 55
            and len({path.parent for path in ordinary}) == 15,
            "Incomplete selection of actual finalized ordinary and reviewed registry members",
        )
        producers = {}
        for parent in sorted({path.parent for path in ordinary}):
            marker = parent / "source_finalization.json"
            source = admission.read_json(marker)
            roles = source.get("consumed_inputs", {})
            for identity in roles.values():
                if (
                    isinstance(identity, dict)
                    and isinstance(identity.get("path"), str)
                    and Path(identity["path"]).name in PAIR
                ):
                    require(identity.get("sha256") == PAIR[Path(identity["path"]).name], "Mixed ordinary mapping epoch")
            if parent.name == "mediadive":
                require(
                    roles["material_scope_supported"]["sha256"] == SUPPORTED
                    and roles["material_scope_unified"]["sha256"] == UNIFIED,
                    "MediaDive requires the corrected December lookup pair",
                )
            members = {path.name: admission.capture(path)["sha256"] for path in ordinary if path.parent == parent}
            require(
                all(source["members"][key]["sha256"] == value for key, value in members.items()),
                "Changed ordinary input member",
            )
            producers[parent.name] = {
                "source_finalization_sha256": admission.capture(marker)["sha256"],
                "source_fingerprint_sha256": admission.capture(parent / "source_fingerprint.json")["sha256"],
                "members": members,
            }
        require(
            build.inputs["registry_release/ingredient_mappings.sssom.tsv"]["sha256"] == SUPPORTED,
            "Wrong registry epoch",
        )
        self.directory = directory
        self.receipt = {
            **build.receipt,
            "full_default": {"canonical_config_sha256": CANONICAL, "ordinary_producers": producers},
        }
        self.generation = 0

    def stage_full(self, config_path, processes):
        """Generate the ordinary before-image through the normal KGX parser and merger on the admitted input set."""
        from kg_microbe.merge_utils.artifact_manifest import file_identity
        from kg_microbe.merge_utils.merge_kg import merge

        config = yaml.safe_load(config_path.read_bytes())
        native = yaml.safe_load(config_path.read_bytes())
        graph = native["merged_graph"]
        registry = graph["source"].pop(SOURCE)
        original = [Path(path) for desc in graph["source"].values() for path in desc["input"]["filename"]]
        graph.pop("operations", None)
        graph["destination"] = {"ordinary": {"format": "tsv", "filename": "ordinary"}}
        before = config_path.parent / "ordinary-before-image"
        native["configuration"]["output_directory"] = str(before)
        private = config_path.parent / "ordinary.yaml"
        private.write_text(yaml.safe_dump(native, sort_keys=False))
        merge(str(private), processes=processes)
        before_files = [before / ("ordinary_" + suffix + ".tsv") for suffix in ("nodes", "edges")]
        self.index = config_path.parent / "registry-membership.sqlite"
        require(not self.index.exists(), "Changed graph comparison workspace")
        staged = []
        owners = set()
        with sqlite3.connect(self.index) as db:
            from kg_microbe.merge_utils.kgx_source import assertion_key

            db.execute(
                "CREATE TABLE members (kind INTEGER, identity, digest BLOB, generation INTEGER DEFAULT 0, "
                "PRIMARY KEY(kind,identity)) WITHOUT ROWID"
            )
            db.execute(
                "CREATE TABLE original (kind INTEGER, identity, seen INTEGER DEFAULT 0, "
                "PRIMARY KEY(kind,identity)) WITHOUT ROWID"
            )
            input_counts = {1: 0, 0: 0}
            for member in original:
                nodes = member.name.endswith("nodes.tsv")
                require(nodes or member.name.endswith("edges.tsv"), "Unknown ordinary member role")
                for row in read_graph(member, nodes=nodes):
                    self._check_scope(row, nodes)
                    identity = row["id"] if nodes else bytes.fromhex(assertion_key(row))
                    db.execute("INSERT OR IGNORE INTO original (kind,identity) VALUES (?,?)", (int(nodes), identity))
                    input_counts[int(nodes)] += 1
            for index, nodes in enumerate((True, False)):
                for row in read_graph(before_files[index], nodes=nodes):
                    db.execute(
                        "INSERT INTO members (kind,identity,digest) VALUES (?,?,?)",
                        self._member(row, nodes, ordinary=True),
                    )
                    identity = row["id"] if nodes else bytes.fromhex(assertion_key(row))
                    seen = db.execute(
                        "UPDATE original SET seen=1 WHERE kind=? AND identity=? AND seen=0", (int(nodes), identity)
                    ).rowcount
                    require(nodes or seen == 1, "Ordinary merger added or duplicated an observation")
                for row in read_graph(self.directory / ("nodes.tsv" if nodes else "edges.tsv"), nodes=nodes):
                    entry = self._member(row, nodes, ordinary=False)
                    if (
                        nodes
                        and db.execute("SELECT 1 FROM members WHERE kind=1 AND identity=?", (entry[1],)).fetchone()
                    ):
                        require(
                            external_target(entry[1]), "Registry collision with an ordinary non-external declaration"
                        )
                        continue
                    db.execute("INSERT INTO members (kind,identity,digest) VALUES (?,?,?)", entry)
                    if nodes:
                        staged.append(row)
                        if entry[1].startswith("MIM.ingredient:"):
                            owners.add(entry[1])
            for claim in self.source_claims:
                require(
                    claim["object"] in owners
                    and db.execute(
                        "SELECT 1 FROM original WHERE kind=1 AND identity=? AND seen=1", (claim["subject"],)
                    ).fetchone(),
                    "A reviewed identity requires the original provider declaration and registered owner",
                )
                db.execute(
                    "INSERT INTO members (kind,identity,digest) VALUES (?,?,?)",
                    self._member(claim, False, ordinary=False),
                )
            expected = dict(db.execute("SELECT kind, count(*) FROM members GROUP BY kind"))
            require(
                not db.execute("SELECT 1 FROM original WHERE seen=0 LIMIT 1").fetchone(),
                "Missing original ordinary declaration or scientific observation",
            )
            distinct = dict(db.execute("SELECT kind, count(*) FROM original GROUP BY kind"))
        graph_receipt = self.receipt["full_default"]
        graph_receipt.update(
            ordinary_before_image={p.name: file_identity(p) for p in before_files},
            all_nodes=expected[1],
            all_edges=expected[0],
            namespace_readback=namespace_readback(owners),
            original_declarations=input_counts[1],
            original_observations=input_counts[0],
            distinct_declared_nodes=distinct.get(1, 0),
            distinct_original_observations=distinct.get(0, 0),
        )
        projection = config_path.parent / "registry-unique_nodes.tsv"
        with projection.open("x", encoding="utf-8", newline="") as stream:
            writer = tsv_dict_writer(
                stream,
                canonical_header({key for row in staged for key in row}, True),
                quoting=csv.QUOTE_NONE,
                quotechar=None,
            )
            writer.writeheader()
            writer.writerows(staged)
        registry["input"]["filename"][0] = str(projection)
        if self.source_claims:
            from kg_microbe.merge_utils.reviewed_mim_source_supplement import stage_source_edges

            staged_edges = config_path.parent / "reviewed-source_edges.tsv"
            original_edges = Path(registry["input"]["filename"][1])
            require(original_edges == self.directory / "edges.tsv", "Original registry edge path differs")
            stage_source_edges(original_edges, staged_edges, self.source_claims)
            registry["input"]["filename"][1] = str(staged_edges)
        config["merged_graph"]["source"] = {
            ORDINARY: {"name": ORDINARY, "input": {"format": "tsv", "filename": [str(p) for p in before_files]}},
            SOURCE: registry,
        }
        mixed = config_path.parent / "combined-kgx.yaml"
        mixed.write_text(yaml.safe_dump(config, sort_keys=False))
        return mixed

    @staticmethod
    def _check_scope(row, nodes):
        """Reject unauthorized ordinary aliases, including undeclared edge endpoints."""
        identifiers = [row["id"]] if nodes else [row["subject"], row["object"]]
        if nodes:
            identifiers.extend(
                token.strip() for key in ("same_as", "synonym", "xref") for token in row.get(key, "").split("|")
            )
        require(
            not any(_private_identifier(key) for key in identifiers)
            and not any(value for key, value in row.items() if key.startswith("ingredient_")),
            "Ordinary graph enters the reserved registered ingredient namespace",
        )

    @classmethod
    def _member(cls, row, nodes, *, ordinary):
        """Index the exact canonical output row, including all scientific evidence."""
        if ordinary:
            cls._check_scope(row, nodes)
        digest = _payload(row, nodes)
        return (int(nodes), row["id"] if nodes else digest, digest)

    def verify_graph(self, node_rows, edge_rows):
        """Verify an exact bijection between expected and actual complete rows in bounded memory."""
        owners = set()
        with sqlite3.connect(self.index) as db:
            for rows, nodes in ((node_rows, True), (edge_rows, False)):
                for row in rows:
                    kind, identity, digest = self._member(row, nodes, ordinary=False)
                    changed = db.execute(
                        "UPDATE members SET generation=? WHERE kind=? AND identity=? AND digest=? AND generation=?",
                        (self.generation + 1, kind, identity, digest, self.generation),
                    ).rowcount
                    require(changed == 1, "Changed, added or duplicated complete ordinary or registry row")
                    if nodes and identity.startswith("MIM.ingredient:"):
                        owners.add(identity)
            require(
                not db.execute("SELECT 1 FROM members WHERE generation=? LIMIT 1", (self.generation,)).fetchone(),
                "Missing ordinary or registry graph row",
            )
            require(
                namespace_readback(owners) == self.receipt["full_default"]["namespace_readback"],
                "Changed full namespace readback",
            )
        self.generation += 1

    def verify_loose(self, directory):
        """Read the actual canonical first-write bytes."""
        self.verify_graph(
            read_graph(directory / (self.archive_name + "_nodes.tsv"), nodes=True),
            read_graph(directory / (self.archive_name + "_edges.tsv"), nodes=False),
        )

    def verify_archive(self, directory):
        """Read back both compressed graph members and require strict original source provenance."""
        with tarfile.open(directory / (self.archive_name + ".tar.gz")) as archive:
            names = ("manifest.json", self.archive_name + "_nodes.tsv", self.archive_name + "_edges.tsv")
            for name in names:
                require(
                    len([m for m in archive.getmembers() if m.name == name and m.isfile()]) == 1,
                    "Missing or duplicate archive member",
                )
            with archive.extractfile(names[0]) as meta:
                provenance = json.load(meta)["provenance"]
            require(
                provenance.get(SOURCE) == self.receipt
                and provenance["source_finalization"] == {"required": True, "diagnostic_opt_out": False},
                "Lost original full selection provenance",
            )
            with (
                io.TextIOWrapper(archive.extractfile(names[1]), encoding="utf-8", newline="") as nodes,
                io.TextIOWrapper(archive.extractfile(names[2]), encoding="utf-8", newline="") as edges,
            ):
                self.verify_graph(
                    canonical_tsv_rows(nodes, path=names[1], is_node=True),
                    canonical_tsv_rows(edges, path=names[2], is_node=False),
                )
