"""Bind the reviewed whole-stock ingredient role to immutable original nested recipe positions."""

import re
from pathlib import Path

from kg_microbe.transform_utils.constants import AUTOMATED_AGENT, HAS_PART, KNOWLEDGE_ASSERTION, MIM_KNOWLEDGE_SOURCE
from kg_microbe.transform_utils.mediadive import input_manifest
from kg_microbe.transform_utils.mediadive.water_coordinates import EQUIVALENCE
from kg_microbe.utils.graph_canonicalization import compact_identifier
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.stable_ingredient_kgx import stable_graph_id, stable_identifier_uri

ROLE = "reviewed_nested_stock_intake"
SUFFIX = "#whole-material"
HASH = re.compile("[0-9a-f]{64}")
require = input_manifest.require


def reject_unselected(row):
    """Preserve the provider's child solution when no whole-stock intake was selected."""
    require(not (row.get("source_assertion_id") or "").endswith(SUFFIX), "unenrolled nested material assertion")
    if row.get("predicate") != "biolink:has_part" or not (row.get("subject") or "").startswith("mediadive.solution:"):
        return
    source_record = row.get("source_record")
    if source_record:
        raw = read_json(source_record.encode())
        if isinstance(raw, dict) and raw.get("solution_id") is not None:
            from kg_microbe.transform_utils.mediadive.recipe_identity import nested_identifier

            require(row.get("object") == nested_identifier(raw), "changed unenrolled nested child endpoint")


class Positions:
    """The registered permanent owner and original row digest at each approved coordinate."""

    def __init__(self, spec, body):
        """Reconcile the selected packet with its versioned release, owner and provider input pins."""
        entry = spec["nested_stock"]
        self.packet_sha = content_sha256(body)
        require(self.packet_sha == spec["artifacts"][ROLE]["sha256"], "changed nested intake packet")
        packet = read_json(body)
        self.source_id = entry["source_id"]
        self.native_owner = entry["native_owner"]
        self.owner = stable_graph_id(self.native_owner)
        self.owner_sha = entry["owner_sha256"]
        self.name = entry["owner_name"]
        self.definition_sha = entry["definition_sha256"]
        self.number = int(self.source_id.removeprefix("mediadive.solution:"))
        self.aliases = {self.owner, self.native_owner, stable_identifier_uri(self.native_owner)}
        self.recipe_ids = {self.source_id, f"https://mediadive.dsmz.de/rest/solution/{self.number}"}
        owner, release = packet["owner"], spec["release"]
        scope = packet["source_files_sha256"]
        self.sssom_sha = scope["sssom"]
        self.companion_sha = scope["companion"]
        self.catalogue_sha = scope["catalogue"]
        require(
            packet["profile"] == "mediadive-nested-stock-intake-2074-v1"
            and packet["selection"] == "complete"
            and packet["source_id"] == self.source_id
            and packet["source_definition_sha256"] == self.definition_sha
            and packet["candidate_role"] == "ingredient"
            and packet["retained_native_role"] == "nested_recipe_reference"
            and packet["scientific_scope"] == "source_defined_whole_stock"
            and packet["graph_positions_admitted"] == 0
            and packet["production_release_approval"] is False
            and owner["mim_id"] == self.native_owner
            and owner["owner_sha256"] == self.owner_sha
            and owner["ingredient_type"] == "STOCK_SOLUTION"
            and owner["external_assertions"] == 0
            and owner["reviewed_source_revision"] == release["mim_revision"]
            and all(owner[key + "_sha256"] == release[key + "_sha256"] for key in ("registry", "lifecycle"))
            and all(scope[key] == spec["provider_inputs"][key] for key in ("solutions", "media_detailed"))
            and scope["sssom"] == release["archive_sha256"]
            and scope["companion"] == entry["companion_sha256"],
            "nested intake owner, role, provider inputs or paired release differs",
        )
        reviews = packet["reviews"]
        require(
            set(reviews) == {"primary", "skeptic"}
            and reviews["primary"]["independence"] == "self_review"
            and reviews["skeptic"]["independence"] == "independent"
            and len({review["review_id"] for review in reviews.values()}) == 2
            and all(
                review["outcome"] == "supported" and review["target_id"] == f"stock-{self.number}"
                for review in reviews.values()
            ),
            "incomplete nested scientific assessments",
        )
        rows = packet["coordinates"]
        require(
            content_sha256(canonical_json(rows)) == packet["coordinates_sha256"] == entry["coordinate_set_sha256"]
            and len(rows) == packet["original_cohort_positions"] == packet["packet_positions"] == entry["positions"]
            and all(
                set(row) == {"coordinate_sha256", "source_record_sha256", "native_audit_row_sha256"}
                and all(HASH.fullmatch(value) for value in row.values())
                for row in rows
            ),
            "incomplete nested coordinate commitments",
        )
        self._rows = {r["coordinate_sha256"]: r["source_record_sha256"] for r in rows}
        require(len(self._rows) == len(rows), "duplicate nested coordinate")

    def keys(self):
        """Expose the expected hashed native coordinate roster."""
        return self._rows.keys()

    def record_sha(self, locator):
        """Return the authenticated complete-record digest for a native source location."""
        return self._rows.get(content_sha256(locator.encode()))

    def check_definition(self, solutions):
        """Bind the whole child material to the precise definition read by the MediaDive producer."""
        definition = solutions[str(self.number)]
        require(
            type(definition["id"]) is int
            and definition["id"] == self.number
            and content_sha256(canonical_json(definition)) == self.definition_sha,
            "changed nested child definition",
        )

    def _evidence(self, locator, sha):
        return {
            "source_assertion_id": locator,
            "source_id": self.source_id,
            "source_record_sha256": sha,
            "mim_id": self.native_owner,
            "packet_sha256": self.packet_sha,
        }

    def edge(self, locator, source_record):
        """Produce the derived ingredient assertion for a selected native nested row."""
        raw = read_json(source_record.encode())
        digest = self.record_sha(locator)
        if digest is None:
            require(raw.get("solution_id") != self.number, "uncertified additional nested stock use")
            return None
        require(
            re.fullmatch(r"mediadive\.solution:[1-9][0-9]*#recipe/[1-9][0-9]*", locator)
            and type(raw.get("solution_id")) is int
            and raw["solution_id"] == self.number
            and raw.get("compound_id") is None
            and content_sha256(source_record.encode()) == digest
            and canonical_json(raw) == source_record.encode(),
            "different original nested source position or payload",
        )
        return self._edge_fields(locator, digest)

    def _edge_fields(self, locator, digest):
        return {
            "subject": locator.split("#")[0],
            "predicate": "biolink:has_part",
            "object": self.owner,
            "relation": HAS_PART,
            "primary_knowledge_source": MIM_KNOWLEDGE_SOURCE,
            "knowledge_level": KNOWLEDGE_ASSERTION,
            "agent_type": AUTOMATED_AGENT,
            "source_assertion_id": locator + SUFFIX,
            "source_record": canonical_json(self._evidence(locator, digest)).decode(),
        }

    def observe_native(self, row, seen):
        """Verify the separate provider observation and original child endpoint for each included position."""
        locator = row.get("source_assertion_id") or ""
        digest = self.record_sha(locator)
        if digest is None:
            require(
                not (
                    row.get("predicate") == "biolink:has_part"
                    and row.get("subject", "").startswith("mediadive.solution:")
                    and row.get("object") == self.source_id
                ),
                "unexpected native stock observation",
            )
            return False
        key = content_sha256(locator.encode())
        from kg_microbe.transform_utils.mediadive.recipe_identity import original_measurements_match

        require(
            key not in seen
            and row.get("subject") == locator.split("#")[0]
            and row.get("object") == self.source_id
            and row.get("predicate") == "biolink:has_part"
            and row.get("relation") == HAS_PART
            and row.get("primary_knowledge_source") == "infores:mediadive"
            and row.get("knowledge_level") == "observation"
            and row.get("agent_type") == "manual_agent"
            and not row.get("publications")
            and self.edge(locator, row.get("source_record") or "") is not None
            and original_measurements_match(row, read_json(row["source_record"].encode())),
            "missing, duplicate or changed native stock reference",
        )
        seen.add(key)
        return True

    def observe_material(self, row, seen):
        """Verify an added assertion independently of the preserved source observation and quantities."""
        if any(row.get(field) in EQUIVALENCE for field in ("predicate", "relation")):
            terms = {row.get("subject", ""), row.get("object", "")}
            require(
                not (self.aliases & terms and self.recipe_ids & {compact_identifier(term) for term in terms}),
                "recipe and reviewed stock acquired an identity mapping",
            )
        assertion = row.get("source_assertion_id") or ""
        if not assertion.endswith(SUFFIX):
            require(
                not (
                    row.get("object") in self.aliases
                    and row.get("predicate") == "biolink:has_part"
                    and row.get("subject", "").startswith("mediadive.solution:")
                ),
                "unqualified nested material edge",
            )
            return False
        locator = assertion.removesuffix(SUFFIX)
        digest = self.record_sha(locator)
        key = content_sha256(locator.encode())
        require(
            re.fullmatch(r"mediadive\.solution:[1-9][0-9]*#recipe/[1-9][0-9]*", locator)
            and digest
            and key not in seen
            and all(row.get(k) == v for k, v in self._edge_fields(locator, digest).items())
            and not any(row.get(k) for k in ("value", "unit", "g_l", "mmol_l", "publications")),
            "unreviewed, duplicate or changed nested material assertion",
        )
        seen.add(key)
        return True

    def observe_node(self, row):
        """Check the reviewed permanent declaration as projected by the KG source."""
        identifier = row.get("id") or ""
        if compact_identifier(identifier) in self.recipe_ids or identifier in self.aliases:
            aliases = {
                term for field in ("xref", "same_as", "synonym") for term in (row.get(field) or "").split("|") if term
            }
            require(
                not (
                    self.aliases & aliases
                    if compact_identifier(identifier) in self.recipe_ids
                    else self.recipe_ids & {compact_identifier(term) for term in aliases}
                ),
                "recipe and reviewed stock acquired a resolving alias",
            )
        if row.get("id") != self.owner:
            return False
        require(
            row.get("category") == "biolink:NamedThing"
            and row.get("provided_by") == MIM_KNOWLEDGE_SOURCE
            and row.get("name") == self.name
            and not any(row.get(k) for k in ("xref", "same_as", "synonym", "description")),
            "changed nested stock owner declaration",
        )
        return True


def from_bodies(bodies):
    """Reconstruct the nested lane only from an independently registered physical input version."""
    if input_manifest.ROLE not in bodies:
        require(ROLE not in bodies, "nested packet without registered manifest")
        return None
    spec = input_manifest.document(bodies[input_manifest.ROLE])
    require(("nested_stock" in spec) == (ROLE in bodies), "nested packet and selected version disagree")
    return Positions(spec, bodies[ROLE]) if ROLE in bodies else None


def read_recorded(profile, snapshots, guard):
    """Reopen the original nested packet and preserve historic profile semantics."""
    if profile != input_manifest.PROFILE:
        require(ROLE not in snapshots, "unselected nested stock packet")
        return None
    spec = input_manifest.read_recorded(profile, snapshots, guard)
    require(("nested_stock" in spec) == (ROLE in snapshots), "nested stock read missing or not selected")
    if ROLE not in snapshots:
        return None
    body = guard.capture(Path(snapshots[ROLE]["path"]), retain=True)
    require(content_sha256(body) == snapshots[ROLE]["sha256"], "changed recorded nested stock input")
    return Positions(spec, body)
