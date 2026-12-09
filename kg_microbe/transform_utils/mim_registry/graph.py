"""Project reviewed release rows into a source-independent, readback-checked KGX layer."""

import re
from collections import Counter, defaultdict, deque

from kg_microbe.transform_utils.constants import (
    AGENT_TYPE_NOT_PROVIDED,
    AUTOMATED_AGENT,
    KNOWLEDGE_ASSERTION,
    MANUAL_AGENT,
    MIM_KNOWLEDGE_SOURCE,
)
from kg_microbe.transform_utils.mim_registry.registry import EXTERNAL, PROFILE, inventory_categories, require
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, read_json
from kg_microbe.utils.stable_ingredient_kgx import ASSERTION_JSON, stable_graph_id
from scripts.mim_reviewed_release import row_sha256

KINDS = {"registry_owner", "mapping_decision"}
INVENTORY_FIELD = "ingredient_inventory_categories"
MATERIAL_TYPE_FIELD = "ingredient_material_type"


def external_target(identifier):
    """Recognize only allowlisted external CURIEs with nonempty local identifiers."""
    namespace, separator, local = identifier.partition(":")
    return namespace in EXTERNAL and bool(separator and re.fullmatch(r"[^\s:|]+", local))


def mapping_agent(raw):
    """Identify manual curation only when explicitly declared; lexical matching describes a method."""
    return (
        MANUAL_AGENT if raw.get("mapping_justification") == "semapv:ManualMappingCuration" else AGENT_TYPE_NOT_PROVIDED
    )


def registry_node(identifier, kind, label, manifest):
    """Construct the material or assertion node bound to its registry generation."""
    return {
        "id": identifier,
        "category": "biolink:InformationContentEntity" if kind == "mapping_decision" else "biolink:NamedThing",
        "name": label,
        "provided_by": MIM_KNOWLEDGE_SOURCE,
        "ingredient_record_kind": kind,
        "ingredient_profile": PROFILE,
        "ingredient_bundle_sha256": manifest,
    }


def registry_owner_node(owner, record, manifest):
    """Project the registered native material and its source-backed inventory categories."""
    node = registry_node(stable_graph_id(owner), "registry_owner", record["label"], manifest)
    categories = inventory_categories(record)
    if categories:
        node[INVENTORY_FIELD] = "|".join(categories)
    if record.get("ingredient_type") == "CHEMICAL_CLASS":
        node[MATERIAL_TYPE_FIELD] = "CHEMICAL_CLASS"
    return node


def validate_fields(row, *, is_node):
    """Keep mapping assertions, source predicates and release-scoped evidence distinct."""
    fields = {k for k, v in row.items() if k.startswith("ingredient_") and v not in ("", None)}
    required = {
        "ingredient_profile",
        "ingredient_bundle_sha256",
        "ingredient_record_kind" if is_node else ASSERTION_JSON,
    }
    if INVENTORY_FIELD in fields and is_node and row.get("ingredient_record_kind") == "registry_owner":
        raw = row[INVENTORY_FIELD]
        require(isinstance(raw, str), "Invalid registry inventory category")
        values = inventory_categories({"inventory_categories": raw.split("|")})
        require(raw == "|".join(values), "Noncanonical registry inventory categories")
        required.add(INVENTORY_FIELD)
    if MATERIAL_TYPE_FIELD in fields and is_node and row.get("ingredient_record_kind") == "registry_owner":
        require(row[MATERIAL_TYPE_FIELD] == "CHEMICAL_CLASS", "Invalid native material type")
        required.add(MATERIAL_TYPE_FIELD)
    require(fields == required and row["ingredient_profile"] == PROFILE, "Invalid reviewed registry profile")
    manifest = row["ingredient_bundle_sha256"]
    require(isinstance(manifest, str) and re.fullmatch("[a-f0-9]{64}", manifest), "Missing reviewed registry manifest")
    if is_node:
        kind, identifier = row["ingredient_record_kind"], row["id"]
        require(kind in KINDS, "Wrong reviewed registry kind")
        if kind == "registry_owner":
            require(stable_graph_id(identifier) == identifier, "Wrong registered owner graph ID")
        else:
            require(
                re.fullmatch(r"MIM\.assertion:[0-9a-f]{64}-[1-9][0-9]*", identifier)
                and identifier.startswith("MIM.assertion:" + manifest + "-"),
                "Wrong release assertion address",
            )
        return
    raw = row[ASSERTION_JSON]
    evidence = read_json(raw.encode())
    require(
        canonical_json(evidence).decode() == raw and set(evidence) == {"row", "decision", "projection"},
        "Incomplete registry assertion",
    )
    native, decision = evidence["row"], evidence["decision"]
    require(
        row_sha256(native) == decision["row_sha256"]
        and all(native.get(k) == decision[k] for k in ("subject_id", "predicate_id", "object_id")),
        "Released SSSOM row and scientific decision disagree",
    )
    owner = stable_graph_id(native["subject_id"])
    status = decision["disposition"]
    require(status in {"SUPPORTED", "WITHHOLD"}, "Unknown scientific disposition")
    eligible = status == "SUPPORTED" and external_target(native["object_id"])
    projection = "active_external" if eligible else "evidence_only"
    require(evidence["projection"] == projection, "Registry projection conflicts with released row or namespace scope")
    if row["subject"].startswith("MIM.assertion:"):
        require(
            row["agent_type"] == AUTOMATED_AGENT
            and row["subject"] == "MIM.assertion:" + manifest + "-" + str(decision["source_position"])
            and (row["predicate"], row["object"], row["relation"]) == ("biolink:related_to", owner, "IAO:0000136"),
            "Registry release evidence may reference only its own permanent owner",
        )
    else:
        require(
            eligible
            and row["agent_type"] == mapping_agent(native)
            and native["predicate_id"] in {"skos:exactMatch", "skos:broadMatch"}
            and (row["subject"], row["predicate"], row["object"], row["relation"])
            == (owner, native["predicate_id"], native["object_id"], native["predicate_id"]),
            "Unauthorized active registry relation",
        )


class RegistryGraph:
    """Retain the complete native evidence while restricting active endpoint namespaces."""

    def __init__(self, reviewed, owners, micro=None):
        """Build scoped rows solely from the independently checked registry and release."""
        self.nodes, self.edges = {}, {}
        self.manifest = reviewed.manifest_sha256
        self.micro = micro or {}
        for owner, record in sorted(owners.items()):
            if record.get("ingredient_node", True):
                self._node(registry_owner_node(owner, record, self.manifest))
        decisions = defaultdict(deque)
        for decision in reviewed.disposition_rows:
            decisions[(decision["disposition"], decision["row_sha256"])].append(decision)
        for status, rows in (("SUPPORTED", reviewed.supported_rows), ("WITHHOLD", reviewed.withheld_rows)):
            for raw in rows:
                matches = decisions[(status, row_sha256(raw))]
                require(matches, "Missing native disposition")
                decision = matches.popleft()
                owner = stable_graph_id(raw["subject_id"])
                require(owner in self.nodes, "Unknown MIM assertion owner")
                target = raw["object_id"]
                eligible = status == "SUPPORTED" and external_target(target)
                evidence = canonical_json(
                    {"row": raw, "decision": decision, "projection": "active_external" if eligible else "evidence_only"}
                ).decode()
                info = "MIM.assertion:" + self.manifest + "-" + str(decision["source_position"])
                self._node(registry_node(info, "mapping_decision", "", self.manifest))
                self._edge(info, "biolink:related_to", owner, "IAO:0000136", evidence, AUTOMATED_AGENT)
                if eligible:
                    if target not in self.nodes:
                        require(not target.startswith("MICRO:") or target in self.micro, "Unbound native MICRO target")
                        self.nodes[target] = {
                            "id": target,
                            "category": "biolink:NamedThing",
                            "name": self.micro[target]["label"] if target in self.micro else "",
                            "provided_by": "infores:micro" if target in self.micro else MIM_KNOWLEDGE_SOURCE,
                        }
                    self._edge(owner, raw["predicate_id"], target, raw["predicate_id"], evidence, mapping_agent(raw))
        require(not any(decisions.values()), "Unrepresented released disposition")

    def _node(self, row):
        identifier = row["id"]
        require(identifier not in self.nodes, "Registry graph node collision")
        self.nodes[identifier] = row

    def _edge(self, subject, predicate, obj, relation, evidence, agent):
        key = (subject, predicate, obj)
        require(key not in self.edges, "Registry graph edge collision")
        self.edges[key] = {
            "subject": subject,
            "predicate": predicate,
            "object": obj,
            "relation": relation,
            "primary_knowledge_source": MIM_KNOWLEDGE_SOURCE,
            "knowledge_level": KNOWLEDGE_ASSERTION,
            "agent_type": agent,
            "ingredient_profile": PROFILE,
            "ingredient_bundle_sha256": self.manifest,
            ASSERTION_JSON: evidence,
        }

    def verify(self, node_rows, edge_rows):
        """Verify every original scalar payload and label on the loose and archived layers."""
        found, edges = Counter(), Counter()
        for row in node_rows:
            expected = self.nodes.get(row["id"])
            require(
                not any(row.get(field) for field in ("same_as", "xref", "synonym")),
                "Unreviewed aliases in registry graph",
            )
            require(expected, "Missing or altered native registry node")
            if "ingredient_record_kind" in expected:
                require(
                    all(row.get(key) == value for key, value in expected.items())
                    and all(
                        row.get(field, "") == expected.get(field, "")
                        for field in (INVENTORY_FIELD, MATERIAL_TYPE_FIELD)
                    ),
                    "Changed registry owner or assertion node",
                )
            else:
                require(
                    external_target(row["id"])
                    and not any(value for key, value in row.items() if key.startswith("ingredient_")),
                    "External target carries MIM record metadata",
                )
                if row["id"] in self.micro:
                    require(row.get("name") == self.micro[row["id"]]["label"], "Changed native MICRO label")
            found[row["id"]] += 1
        for row in edge_rows:
            key = (row["subject"], row["predicate"], row["object"])
            expected = self.edges.get(key)
            require(
                expected
                and not any(row.get(field) for field in (INVENTORY_FIELD, MATERIAL_TYPE_FIELD))
                and all(
                    row.get(k) == expected[k]
                    for k in (
                        "relation",
                        "primary_knowledge_source",
                        "knowledge_level",
                        "agent_type",
                        "ingredient_profile",
                        "ingredient_bundle_sha256",
                        ASSERTION_JSON,
                    )
                ),
                "Changed registry graph endpoint, predicate or scientific payload",
            )
            edges[key] += 1
        require(
            found == Counter(self.nodes.keys()) and edges == Counter(self.edges.keys()),
            "Registry graph membership differs",
        )
