"""Qualify the private two-source December graph using the original finalized declarations and observations."""

import csv
import io
import json
import tarfile
from collections import Counter
from pathlib import Path

import yaml

from kg_microbe.transform_utils.mim_registry.graph import external_target
from kg_microbe.transform_utils.mim_registry.registry import SOURCE, require
from kg_microbe.utils.graph_schema import canonical_header, canonical_tsv_rows
from kg_microbe.utils.tsv_io import tsv_dict_writer

MEDIA = "mediadive_reviewed_mim"
SOURCES = {SOURCE, MEDIA}
ARCHIVE = "mim-registry-mediadive"
SUPPORTED = "e170af70812d976709b9792070ecb82c7c6559dc95dd8f2f17ae72ae1f682865"
UNIFIED = "2f538fa6d6e3ae9f5067b0f07ced70ec2a7a6d750d092f18346daa294f642afe"
PARENT_CLASS = "CHEBI:60004"
RESERVED = ("MIM:", "MIM.ingredient:", "MIM.assertion:")


def read_graph(path, *, nodes):
    """Stream canonical finalized input rows from one already admitted file."""
    with path.open(encoding="utf-8", newline="") as stream:
        yield from canonical_tsv_rows(stream, path=path, is_node=nodes)


def node_identity(row):
    """Compare original scalar values and the exact memberships of canonical KGX list slots."""
    from kg_microbe.merge_utils.kgx_source import _MULTIVALUED_NODE_PROPERTIES

    return {
        key: sorted(value.split("|")) if key in _MULTIVALUED_NODE_PROPERTIES else value
        for key, value in row.items()
        if value
    }


def namespace_readback(identifiers):
    """Expand and contract every actual permanent owner, retaining the biomedical MIM prefix in the same KGX scope."""
    from kg_microbe.merge_utils.local_context import local_prefix_context
    from kg_microbe.utils.stable_ingredient_kgx import STABLE_PREFIX

    with local_prefix_context(stable_mim=True):
        from kgx.utils.kgx_utils import contract, expand

        owners = sorted(identifier for identifier in identifiers if identifier.startswith("MIM.ingredient:"))
        require(owners, "Missing registered owner in mixed namespace readback")
        for owner in owners:
            local = owner.split(":", 1)[1]
            uri = STABLE_PREFIX + local
            require(expand(owner) == uri and contract(uri) == owner, "Incorrect permanent MIM URI in paired graph")
        local = owners[0].split(":", 1)[1]
        biomedical = "MIM:" + local
        biomedical_uri = expand(biomedical)
        require(biomedical_uri == "http://identifiers.org/mim/" + local, "Changed biomedical MIM namespace")
    return {
        "permanent_prefix": STABLE_PREFIX,
        "checked_owners": len(owners),
        "biomedical_control": {biomedical: biomedical_uri},
    }


class ReviewedMediaDiveOverlay:
    """Retain ordinary node labels, aliases and endpoints alongside the separate released MIM evidence."""

    archive_name = ARCHIVE
    output_name = "merged-registry-mediadive"

    def __init__(self, config, admission, paths, output, directory, build):
        """Require both strictly admitted producer pairs and the exact December lookup generation."""
        graph = config["merged_graph"]
        members = [Path(path).resolve() for path in paths]
        require(
            set(graph["source"]) == SOURCES
            and len(members) == len(set(members)) == 4
            and not graph.get("operations")
            and list(graph["destination"].values())
            == [{"format": "tsv", "compression": "tar.gz", "filename": self.archive_name}]
            and output == directory.parent.parent / self.output_name,
            "Select both complete reviewed sources and their dedicated private destination",
        )
        for name, settings in graph["source"].items():
            require(
                set(settings) == {"name", "input"}
                and settings["name"] == name
                and set(settings["input"]) == {"format", "filename"}
                and settings["input"]["format"] == "tsv"
                and isinstance(settings["input"]["filename"], list)
                and len(settings["input"]["filename"]) == 2,
                "Unexpected reviewed mixed-source parser or operation",
            )
        paired = {directory / "nodes.tsv", directory / "edges.tsv"}
        media_files = set(members) - paired
        require(len(media_files) == 2 and paired <= set(members), "Missing original registry pair in mixed graph")
        media_dirs = {p.parent for p in media_files}
        require(len(media_dirs) == 1, "Split MediaDive source")
        media = media_dirs.pop()
        require(
            media.name == "mediadive" and media_files == {media / "nodes.tsv", media / "edges.tsv"},
            "Incomplete ordinary MediaDive pair",
        )
        expected_order = {SOURCE: directory, MEDIA: media}
        for name, offset in zip(graph["source"], (0, 2), strict=True):
            require(
                members[offset : offset + 2]
                == [expected_order[name] / filename for filename in ("nodes.tsv", "edges.tsv")],
                "Mixed source keys must match their original finalized pairs",
            )
        source = admission.read_json(media / "source_finalization.json")
        roles = source["consumed_inputs"]
        require(
            Path(source["producer_code"]["directory"]).name == "mediadive"
            and roles["material_scope_supported"]["sha256"] == SUPPORTED
            and roles["material_scope_unified"]["sha256"] == UNIFIED
            and build.inputs["registry_release/ingredient_mappings.sssom.tsv"]["sha256"] == SUPPORTED,
            "Mixed graph requires the admitted corrected December supported and unified release",
        )
        self.directory = directory
        self.nodes = {}
        self.edges = Counter()
        self.staged_nodes = []
        self._read_sources(media, directory)
        missing = self.referenced - self.nodes.keys()
        require(missing <= {PARENT_CLASS}, "Unqualified missing endpoint in mixed graph")
        closure = {}
        if missing:
            ontology = media.parent / "ontologies"
            member = ontology / "chebi_nodes.tsv"
            native = admission.read_json(ontology / "source_finalization.json")
            identity = admission.capture(member)
            require(
                native["members"].get(member.name) == identity
                and Path(native["producer_code"]["directory"]).name == "ontologies",
                "Missing admitted whole-ontology declaration for the MediaDive parent",
            )
            matches = [row for row in read_graph(member, nodes=True) if row["id"] in missing]
            require(
                len(matches) == 1 and matches[0].get("name") and matches[0].get("category"),
                "Unknown or duplicate whole-ontology MediaDive parent declaration",
            )
            row = matches[0]
            self.nodes[row["id"]] = node_identity(row)
            self.staged_nodes.append(row)
            closure[row["id"]] = {"declaration": row, "ontology_member_sha256": identity["sha256"]}
        self.receipt = {
            **build.receipt,
            "overlay": {
                "producer": "mediadive",
                "members": source["members"],
                "source_finalization_sha256": admission.capture(media / "source_finalization.json")["sha256"],
                "source_fingerprint_sha256": admission.capture(media / "source_fingerprint.json")["sha256"],
                "supported_sha256": SUPPORTED,
                "unified_sha256": UNIFIED,
                "ordinary_declarations_preserved": self.shared,
                "upstream_closure": closure,
                "namespace_readback": namespace_readback(self.nodes),
                "nodes": len(self.nodes),
                "edges": sum(self.edges.values()),
            },
        }

    def _read_sources(self, media, registry):
        """Select one existing declaration per explicit node and every native source assertion."""
        from kg_microbe.merge_utils.kgx_source import assertion_key

        self.referenced = set()
        self.shared = 0
        for source in (media, registry):
            for row in read_graph(source / "nodes.tsv", nodes=True):
                identifier = row["id"]
                if source == media:
                    require(
                        not identifier.startswith(RESERVED)
                        and not any(
                            part.strip().startswith(RESERVED)
                            for key in ("same_as", "xref", "synonym")
                            for part in row.get(key, "").split("|")
                        )
                        and not any(value for key, value in row.items() if key.startswith("ingredient_")),
                        "Ordinary source conflicts with a reserved ingredient scope",
                    )
                if identifier in self.nodes:
                    require(source == registry and external_target(identifier), "Unexpected mixed graph node collision")
                    self.shared += 1
                else:
                    self.nodes[identifier] = node_identity(row)
                    if source == registry:
                        self.staged_nodes.append(row)
            for row in read_graph(source / "edges.tsv", nodes=False):
                if source == media:
                    require(
                        not any(row[key].startswith(RESERVED) for key in ("subject", "object"))
                        and not any(value for key, value in row.items() if key.startswith("ingredient_")),
                        "Ordinary assertion reaches a reserved MIM source scope",
                    )
                self.edges[assertion_key(row)] += 1
                self.referenced.update((row["subject"], row["object"]))
        require(all(count == 1 for count in self.edges.values()), "Duplicate original observations in mixed graph")

    def stage(self, config_path):
        """Prepare the reviewed union of native declarations as a private input without touching finalized sources."""
        config = yaml.safe_load(config_path.read_text())
        projection = config_path.parent / "registry-declarations_nodes.tsv"
        fields = canonical_header({k for row in self.staged_nodes for k in row}, True)
        with projection.open("x", encoding="utf-8", newline="") as stream:
            writer = tsv_dict_writer(stream, fields, quoting=csv.QUOTE_NONE, quotechar=None)
            writer.writeheader()
            writer.writerows(self.staged_nodes)
        original = config["merged_graph"]["source"][SOURCE]["input"]["filename"]
        require(
            original == [str(self.directory / "nodes.tsv"), str(self.directory / "edges.tsv")],
            "Staged mixed source paths changed",
        )
        original[0] = str(projection)
        config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")

    def verify_graph(self, node_rows, edge_rows):
        """Require exact original declarations and all complete observations, including every source coordinate."""
        from kg_microbe.merge_utils.kgx_source import assertion_key

        nodes, edges = set(), Counter()
        for row in node_rows:
            identifier = row["id"]
            require(
                identifier not in nodes and node_identity(row) == self.nodes.get(identifier),
                f"Mixed graph changed node declaration {identifier}",
            )
            nodes.add(identifier)
        for row in edge_rows:
            edges[assertion_key(row)] += 1
        require(
            nodes == self.nodes.keys() and edges == self.edges, "Mixed graph changed source assertions or membership"
        )
        require(
            namespace_readback(nodes) == self.receipt["overlay"]["namespace_readback"],
            "Mixed namespace readback changed",
        )

    def verify_archive(self, directory):
        """Authenticate the strict merged provenance and read back each actual KGX member."""
        with tarfile.open(Path(directory) / (self.archive_name + ".tar.gz")) as tar:
            provenance = json.load(tar.extractfile("manifest.json"))["provenance"]
            require(
                provenance.get(SOURCE) == self.receipt
                and provenance["source_finalization"] == {"required": True, "diagnostic_opt_out": False},
                "Missing original mixed source admission",
            )
            names = (self.archive_name + "_nodes.tsv", self.archive_name + "_edges.tsv")
            require(
                all(len([m for m in tar.getmembers() if m.name == name and m.isfile()]) == 1 for name in names),
                "Missing or duplicate mixed graph member",
            )
            with (
                io.TextIOWrapper(tar.extractfile(names[0]), encoding="utf-8", newline="") as nodes,
                io.TextIOWrapper(tar.extractfile(names[1]), encoding="utf-8", newline="") as edges,
            ):
                self.verify_graph(
                    canonical_tsv_rows(nodes, path=names[0], is_node=True),
                    canonical_tsv_rows(edges, path=names[1], is_node=False),
                )

    def verify_loose(self, directory):
        """Read the first-write KGX graph before any reports or packaging."""
        self.verify_graph(
            read_graph(directory / (self.archive_name + "_nodes.tsv"), nodes=True),
            read_graph(directory / (self.archive_name + "_edges.tsv"), nodes=False),
        )
