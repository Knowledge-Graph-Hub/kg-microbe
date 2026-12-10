"""Bind the reviewed whole-stock ingredient role to immutable original nested recipe positions."""

import re
from pathlib import Path

from kg_microbe.transform_utils.constants import AUTOMATED_AGENT, HAS_PART, KNOWLEDGE_ASSERTION, MIM_KNOWLEDGE_SOURCE
from kg_microbe.transform_utils.mediadive import input_manifest, nested_stock_mapping
from kg_microbe.transform_utils.mediadive.water_coordinates import EQUIVALENCE
from kg_microbe.utils.graph_canonicalization import compact_identifier
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.stable_ingredient_kgx import stable_graph_id, stable_identifier_uri

ROLE = input_manifest.NESTED_ROLE
SUFFIX = "#whole-material"
HASH = re.compile("[0-9a-f]{64}")
require = input_manifest.require


def graph_identity(identifier):
    """Recognize the provider's literal whole-solution record routes for graph comparisons."""
    if identifier.startswith(("http://", "https://")):
        match = re.fullmatch(
            r"https?://(?ai:mediadive\.dsmz\.de)/"
            r"(?:(?:rest/solution|solutions?)/([1-9][0-9]*)|download/solution/([1-9][0-9]*)(?:/pdf)?)/?",
            identifier,
        )
        if match:
            return "mediadive.solution:" + (match[1] or match[2])
    return compact_identifier(identifier)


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

    def __init__(self, spec, body, entry=None, release_body=None):
        """Reconcile the selected packet with its versioned release, owner and provider input pins."""
        entry = spec["nested_stock"] if entry is None else entry
        self.role = entry["role"]
        self.packet_sha = content_sha256(body)
        require(self.packet_sha == spec["artifacts"][self.role]["sha256"], "changed nested intake packet")
        packet = read_json(body)
        self.source_id = entry["source_id"]
        self.native_owner = entry["native_owner"]
        self.owner = stable_graph_id(self.native_owner)
        self.owner_sha = entry["owner_sha256"]
        self.name = entry["owner_name"]
        self.definition_sha = entry["definition_sha256"]
        self.number = int(self.source_id.removeprefix("mediadive.solution:"))
        self.same_name_ids = tuple(entry.get("same_name_source_ids", ()))
        stock_4178 = self.source_id == nested_stock_mapping.SOURCE
        name_scope = "SOURCE_ID_ONLY" if stock_4178 else "REJECTED_LABEL"
        require(
            tuple(packet.get("same_name_source_ids", ())) == self.same_name_ids
            and packet.get("generic_label_disposition") == entry.get("generic_label_disposition")
            and (
                not self.same_name_ids
                or (
                    self.source_id in self.same_name_ids
                    and len(self.same_name_ids) == len(set(self.same_name_ids))
                    and entry.get("generic_label_disposition") == name_scope
                )
            ),
            "different stock name scope or label disposition",
        )
        self.aliases = {self.owner, self.native_owner, stable_identifier_uri(self.native_owner)}
        source_ids = {self.source_id, *self.same_name_ids}
        self.recipe_ids = source_ids | {
            f"https://mediadive.dsmz.de/rest/solution/{source.split(':')[1]}" for source in source_ids
        }
        owner, release = packet["owner"], spec["release"]
        self.external_mapping_commitments = ()
        if stock_4178:
            self.external_mapping_commitments = nested_stock_mapping.verify_enrollment(
                entry, owner, release, release_body
            )
        else:
            require(
                owner["external_assertions"] == 0
                and "external_mapping_commitments" not in owner
                and "external_mapping_commitments" not in entry,
                "unexpected external assertions on a nested stock",
            )
        self._unresolved_targets = self.recipe_ids | {
            r["object_id"] for r in self.external_mapping_commitments if r["disposition"] == "WITHHOLD"
        }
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

    def enrollments(self):
        """Expose the stock selected by a single-packet version."""
        return (self,)

    def for_source(self, source_id):
        """Look up this stock by its provider identifier."""
        return self if source_id == self.source_id else None

    def for_owner(self, owner):
        """Look up this stock by its permanent identifier."""
        return self if owner in self.aliases else None

    def for_locator(self, locator):
        """Look up this stock by its original coordinate."""
        return self if self.record_sha(locator) is not None else None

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

        if self.same_name_ids:
            matches = {
                f"mediadive.solution:{key}"
                for key, value in solutions.items()
                if value.get("name") == definition["name"]
            }
            require(matches == set(self.same_name_ids), "different homonymous stock definitions")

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
                not (self.aliases & terms and self._unresolved_targets & {graph_identity(term) for term in terms}),
                "recipe and reviewed stock acquired an identity mapping or a held mapping",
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
        if graph_identity(identifier) in self._unresolved_targets or identifier in self.aliases:
            aliases = {
                term for field in ("xref", "same_as", "synonym") for term in (row.get(field) or "").split("|") if term
            }
            require(
                not (
                    self.aliases & aliases
                    if graph_identity(identifier) in self._unresolved_targets
                    else self._unresolved_targets & {graph_identity(term) for term in aliases}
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


class StockCohort:
    """Route registered stock packets by their separate sources, owners and original coordinates."""

    def __init__(self, stocks):
        """Index the disjoint coordinates of stocks sharing an original catalogue."""
        self._stocks = tuple(stocks)
        self.recipe_ids = set().union(*(stock.recipe_ids for stock in stocks))
        self.aliases = set().union(*(stock.aliases for stock in stocks))
        self._by_coordinate = {}
        for stock in stocks:
            require(self._by_coordinate.keys().isdisjoint(stock.keys()), "overlapping nested stock coordinates")
            self._by_coordinate.update(dict.fromkeys(stock.keys(), stock))
        catalogues = {stock.catalogue_sha for stock in stocks}
        require(len(catalogues) == 1, "nested stock packets cite different provider catalogues")
        self.catalogue_sha = catalogues.pop()

    def enrollments(self):
        """Return the independent original stock selections."""
        return self._stocks

    def keys(self):
        """Return the union of disjoint original coordinate commitments."""
        return self._by_coordinate.keys()

    def for_locator(self, locator):
        """Find the stock with this exact original coordinate."""
        return self._by_coordinate.get(content_sha256(locator.encode()))

    def for_source(self, source_id):
        """Find the stock with the specified source identifier."""
        return next((stock for stock in self._stocks if stock.source_id == source_id), None)

    def for_owner(self, owner):
        """Find the stock that supplied this permanent identifier."""
        return next((stock for stock in self._stocks if stock.for_owner(owner)), None)

    def record_sha(self, locator):
        """Get the selected stock's original row digest."""
        stock = self.for_locator(locator)
        return stock.record_sha(locator) if stock else None

    def check_definition(self, solutions):
        """Check every selected provider definition and its name scope."""
        for stock in self._stocks:
            stock.check_definition(solutions)

    def edge(self, locator, source_record):
        """Emit an additional material assertion only at its reviewed source position."""
        stock = self.for_locator(locator)
        if stock:
            return stock.edge(locator, source_record)
        original = read_json(source_record.encode())
        require(
            not self.for_source(f"mediadive.solution:{original.get('solution_id')}"),
            "uncertified additional nested stock use",
        )
        return None

    def observe_native(self, row, seen):
        """Verify original observations and reject unexpected references to any selected stock."""
        observed = [stock.observe_native(row, seen) for stock in self._stocks]
        return any(observed)

    def observe_material(self, row, seen):
        """Route derived edges by committed coordinate and guard untagged owner claims."""
        if any(row.get(field) in EQUIVALENCE for field in ("predicate", "relation")):
            terms = {row.get("subject", ""), row.get("object", "")}
            require(
                not (self.aliases & terms and self.recipe_ids & {graph_identity(t) for t in terms}),
                "recipe and reviewed stock acquired an identity mapping",
            )
        identifier = row.get("source_assertion_id") or ""
        if identifier.endswith(SUFFIX):
            stock = self.for_locator(identifier.removesuffix(SUFFIX))
            require(stock, "unenrolled or changed nested material coordinate")
            return stock.observe_material(row, seen)
        for stock in self._stocks:
            stock.observe_material(row, seen)
        return False

    def observe_node(self, row):
        """Verify each enrolled owner or provider declaration."""
        if graph_identity(row.get("id") or "") in self.recipe_ids:
            aliases = {term for field in ("xref", "same_as", "synonym") for term in (row.get(field) or "").split("|")}
            require(not (aliases & self.aliases), "recipe and reviewed stock acquired a resolving alias")
        observed = [stock.observe_node(row) for stock in self._stocks]
        return any(observed)


def _selection(spec, bodies):
    entries = input_manifest.nested_entries(spec)
    roles = {entry["role"] for entry in entries}
    require(
        roles == {role for role in bodies if input_manifest.nested_role(role)},
        "nested packets and selected version disagree",
    )
    stocks = [
        Positions(spec, bodies[entry["role"]], entry, bodies.get(input_manifest.SHARED_RELEASE)) for entry in entries
    ]
    if not stocks:
        return None
    return StockCohort(stocks) if "nested_stocks" in spec else stocks[0]


def from_bodies(bodies):
    """Reconstruct selected stock lanes from their registered version and original packets."""
    if input_manifest.ROLE not in bodies:
        require(
            not any(input_manifest.nested_role(role) for role in bodies), "nested packet without registered manifest"
        )
        return None
    return _selection(input_manifest.document(bodies[input_manifest.ROLE]), bodies)


def read_recorded(profile, snapshots, guard):
    """Reopen each separately enrolled original stock packet."""
    roles = {role for role in snapshots if input_manifest.nested_role(role)}
    if profile != input_manifest.PROFILE:
        require(not roles, "unselected nested stock packet")
        return None
    spec = input_manifest.read_recorded(profile, snapshots, guard)
    bodies = {}
    if any(entry["source_id"] == nested_stock_mapping.SOURCE for entry in input_manifest.nested_entries(spec)):
        roles.add(input_manifest.SHARED_RELEASE)
    for role in roles:
        body = guard.capture(Path(snapshots[role]["path"]), retain=True)
        require(content_sha256(body) == snapshots[role]["sha256"], "changed recorded nested stock input")
        bodies[role] = body
    return _selection(spec, bodies)
