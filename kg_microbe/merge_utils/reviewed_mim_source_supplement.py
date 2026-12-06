"""Apply the two natively reviewed December provider links to an explicitly selected private KGX graph."""

import csv
import hashlib
import json
from pathlib import Path

import yaml

from kg_microbe.transform_utils.mim_registry.overlay import ReviewedMediaDiveOverlay, read_graph
from kg_microbe.transform_utils.mim_registry.registry import require
from kg_microbe.utils.graph_schema import canonical_header
from kg_microbe.utils.ingredient_bundle_contract import canonical_json
from kg_microbe.utils.stable_ingredient_kgx import ASSERTION_JSON, stable_graph_id
from kg_microbe.utils.stable_source_candidate import REGISTERED_OWNER_CONTRACT, StableSourceCandidate
from kg_microbe.utils.tsv_io import tsv_dict_writer

# Identifies the native two-source review, including the four independently
# recorded reports. The external partitions have their own registry release.
NATIVE_MANIFEST = "1ab2bb85c02d70bef95723bed8a3e44231bdcb1bf81d17ff3ddec795e7833aa8"
PACKAGE_MANIFEST = "a33b02a5f1787fb1b010b8df00d638c51c811a1847e3db63bc85d84376a6769e"
SOURCES = {"mediadive.ingredient:1977", "mediadive.ingredient:2024"}
OPTION = "reviewed_mim_source_supplement"


def source_assertions(candidate, *, subjects=SOURCES, native_manifest=NATIVE_MANIFEST):
    """Select only supported source identity edges and their separate, unmodified native decision records."""
    require(
        candidate.selection["contract"] == REGISTERED_OWNER_CONTRACT
        and candidate.selection["source_output"]["manifest_sha256"] == native_manifest,
        "Expected the selected registered-owner native review",
    )
    _, graph = candidate.graph_rows()
    claims, evidence = {}, {}
    for row in graph:
        envelope = json.loads(row[ASSERTION_JSON])
        if envelope["lane"] == "source_decision":
            decision = envelope["payload"]
            source = decision["payload"]["source_id"]
            require(source not in evidence and decision["disposition"] == "SUPPORTED", "Unexpected source decision")
            evidence[source] = row
        elif envelope["lane"] == "source_identity":
            source = row["subject"]
            require(
                source not in claims
                and envelope["representation"] == "active_mapping"
                and envelope["native_disposition"] == envelope["consumer_disposition"] == "SUPPORTED"
                and row["predicate"] == row["relation"] == "skos:exactMatch",
                "Unexpected native source identity",
            )
            claims[source] = row
    require(claims.keys() == evidence.keys() == subjects, "Native source supplement scope differs")
    return claims, evidence


def verify_coordinates(media, candidate, claims, evidence, registry_nodes, admission):
    """Read the complete original declarations and observations at the native review's one-based coordinates."""
    nodes, edges, providers, proofs = {}, {}, {}, {}
    for source, claim in claims.items():
        decision = json.loads(evidence[source][ASSERTION_JSON])["payload"]
        payload = decision["payload"]
        require(
            claim["object"] in registry_nodes
            and registry_nodes[claim["object"]].get("ingredient_record_kind") == "registry_owner"
            and stable_graph_id(decision["binding"]["object_id"]) == claim["object"],
            "Supplement owner is not the declared registered source identity",
        )
        original = payload["source_row"]
        require(len(payload["occurrences"]) == 1, "Expected one original provider occurrence")
        occurrence = payload["occurrences"][0]["row"]
        observed = json.loads(occurrence["ordinary_edge_json"])
        declaration = json.loads(original["complete_physical_node_json"])
        require(
            source == original["source_id"] == declaration["id"] == occurrence["source_id"] == observed["object"]
            and observed["source_assertion_id"] == occurrence["original_assertion"]
            and observed["source_record"] == occurrence["source_record_json"]
            and admission.capture(media / "edges.tsv")["sha256"] == occurrence["ordinary_edge_file_sha256"],
            "Supplement source coordinate does not identify the original ordinary observation",
        )
        node_position, edge_position = int(original["ordinary_node_row"]), int(occurrence["ordinary_edge_row"])
        require(node_position not in nodes and edge_position not in edges, "Duplicate source supplement coordinate")
        nodes[node_position], edges[edge_position] = declaration, observed
        provider = candidate.root / occurrence["original_provider_file"]
        require(
            provider.resolve(strict=True).is_relative_to(candidate.root)
            and admission.capture(provider)["sha256"] == occurrence["original_provider_sha256"],
            "Original provider generation differs",
        )
        if provider not in providers:
            providers[provider] = admission.read_json(provider)
        solution, recipe, index = occurrence["original_provider_pointer"].removeprefix("/").split("/")
        require(recipe == "recipe" and index.isascii() and index.isdecimal(), "Invalid provider recipe coordinate")
        record = providers[provider][solution][recipe][int(index)]
        require(
            f"mediadive.ingredient:{record['compound_id']}" == source
            and f"mediadive.solution:{solution}#recipe/{record['recipe_order']}" == occurrence["original_assertion"]
            and record == json.loads(observed["source_record"])
            and hashlib.sha256(canonical_json(record)).hexdigest() == occurrence["provider_record_sha256"],
            "Native reviewer and provider record differ",
        )
        proofs[occurrence["original_assertion"]] = {
            "source": source,
            "owner": claim["object"],
            "native_position": payload["occurrences"][0]["position"],
            "ordinary_node_row": node_position,
            "ordinary_edge_row": edge_position,
            "ordinary_edge_payload_sha256": hashlib.sha256(canonical_json(observed)).hexdigest(),
            "ordinary_declaration_sha256": hashlib.sha256(canonical_json(declaration)).hexdigest(),
            "provider_pointer": occurrence["original_provider_pointer"],
            "provider_sha256": occurrence["original_provider_sha256"],
            "source_record_sha256": occurrence["provider_record_sha256"],
        }
    for name, expected, is_node in (("nodes.tsv", nodes, True), ("edges.tsv", edges, False)):
        actual = {i: row for i, row in enumerate(read_graph(media / name, nodes=is_node), 1) if i in expected}
        require(actual == expected, f"Reviewed source coordinate or original fields changed in {name}")
    return proofs


class NativeSourceReview:
    """Bind one immutable native scientific review to the current physical source and released registry."""

    def __init__(self, option, admission, media, output, build, *, singleton=None):
        """Admit the complete selected product and independently match four external member pins."""
        require(isinstance(option, dict) and set(option) == {"directory", "manifest_sha256"}, "Invalid source selector")
        self.package = Path(option["directory"])
        require(
            self.package.is_absolute()
            and not self.package.is_relative_to(output)
            and not output.is_relative_to(self.package),
            "Select an absolute source candidate directory independent of the graph output",
        )
        self.package_pin = option["manifest_sha256"]
        require(
            self.package_pin == (singleton.package if singleton else PACKAGE_MANIFEST),
            "Select the authenticated native source package",
        )
        self.candidate = StableSourceCandidate.reload(self.package, manifest_sha256=self.package_pin)
        for name in (
            "manifest.json",
            "ingredient_mappings.sssom.tsv",
            "withheld_mappings.sssom.tsv",
            "mapping-dispositions.tsv",
        ):
            key = "registry_manifest" if name == "manifest.json" else "registry_release/" + name
            require(
                admission.capture(self.candidate.source_output / ("external-" + name))["sha256"]
                == build.inputs[key]["sha256"],
                "Source candidate external partition differs from the admitted registry",
            )
        manifest = singleton.native if singleton else NATIVE_MANIFEST
        claims, evidence = source_assertions(
            self.candidate, subjects={singleton.source} if singleton else SOURCES, native_manifest=manifest
        )
        if singleton:
            from kg_microbe.merge_utils.singleton_source_review import verify_singleton

            coordinates = verify_singleton(
                singleton, media, self.candidate, claims, evidence, build.graph.nodes, admission
            )
        else:
            coordinates = verify_coordinates(media, self.candidate, claims, evidence, build.graph.nodes, admission)
        self.claims = list(claims.values())
        self.receipt = {
            "profile": "reviewed-mediadive-singleton/" + singleton.source
            if singleton
            else "reviewed-mediadive-source-supplement/1920",
            "candidate_manifest_sha256": self.package_pin,
            "native_source_manifest_sha256": manifest,
            "source_edges": self.claims,
            "native_source_decision_rows": evidence,
            "source_coordinates": coordinates,
        }

    def verify_current(self):
        """Revalidate all original package members and the claimed native origins before writing the final graph."""
        StableSourceCandidate.reload(self.package, manifest_sha256=self.package_pin)


def stage_source_edges(original, staged, claims):
    """Copy an admitted registry edge table and append only native source rows to a new private KGX input."""
    with original.open(encoding="utf-8") as stream:
        fields = canonical_header(
            set(stream.readline().rstrip("\n").split("\t")).union(*(row.keys() for row in claims)), False
        )
    with staged.open("x", encoding="utf-8", newline="") as stream:
        writer = tsv_dict_writer(stream, fields, quoting=csv.QUOTE_NONE, quotechar=None)
        writer.writeheader()
        writer.writerows(read_graph(original, nodes=False))
        writer.writerows(claims)


class ReviewedSourceSupplement(ReviewedMediaDiveOverlay):
    """Retain the strict original graph and add exactly the two natively supported provider claims."""

    archive_name = "mim-registry-mediadive-source-supplement"
    output_name = "merged-registry-mediadive-source-supplement"

    def __init__(self, config, admission, paths, output, directory, build):
        """Bind the two native claims to the two sources admitted for this private graph."""
        from kg_microbe.merge_utils.kgx_source import assertion_key

        super().__init__(config, admission, paths, output, directory, build)
        media = next(Path(path).resolve().parent for path in paths if Path(path).resolve().parent != directory)
        self.review = NativeSourceReview(config["configuration"][OPTION], admission, media, output, build)
        for row in self.review.claims:
            key = assertion_key(row)
            require(key not in self.edges, "Source supplement duplicates an original observation")
            self.edges[key] = 1
        self.receipt["source_supplement"] = {
            **self.review.receipt,
            "original_nodes": len(self.nodes),
            "total_edges": sum(self.edges.values()),
        }

    def stage(self, config_path):
        """Add the two native scalar edges to a fresh private KGX input while retaining the original declarations."""
        super().stage(config_path)
        config = yaml.safe_load(config_path.read_text())
        del config["configuration"][OPTION]
        entries = config["merged_graph"]["source"]["mim_registry"]["input"]["filename"]
        original = self.directory / "edges.tsv"
        require(entries[1] == str(original), "Source supplement requires the original registry edges")
        edges = config_path.parent / "source-supplement_edges.tsv"
        stage_source_edges(original, edges, self.review.claims)
        entries[1] = str(edges)
        config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")

    def verify_archive(self, directory):
        """Revalidate the complete selected product and the archived graph before normal atomic publication."""
        self.review.verify_current()
        super().verify_archive(directory)
