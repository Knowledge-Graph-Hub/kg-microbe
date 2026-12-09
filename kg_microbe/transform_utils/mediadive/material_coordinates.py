"""Apply an enrolled source-coordinate material package and retain its original uncovered endpoints."""

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from kg_microbe.ingredient_review_profiles import JCM_WATER_IRON_AND_MATERIAL as PROFILE
from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive.water_coordinates import EQUIVALENCE, ORIGINAL_ROLES
from kg_microbe.utils.graph_canonicalization import compact_identifier
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired, snapshot_consumed_input
from kg_microbe.utils.stable_ingredient_kgx import stable_graph_id, stable_identifier_uri

ROLE = "reviewed_permanent_material_coordinate_coverage"
COVERAGE_SHA = "05b327d2106fffc6548dd2ad8d7a93a13a45373e46a4f9ce2027606151a7b359"
CLAIMS_SHA = "2aa0c8d8de0ee924ffa59a18b441558740e5c9966834d65131ac1575fa796e92"


@dataclass(frozen=True)
class MaterialEnrollment:
    """Identify the frozen source population, approved owner and individually withheld external assertion."""

    compound_id: int
    native_owner: str
    name: str
    owner_sha: str
    target_sha: str
    baseline_endpoint: str
    total: int
    selected: int
    held: dict

    @property
    def source_id(self):
        """Identify the original provider ingredient without equating all its occurrences."""
        return f"mediadive.ingredient:{self.compound_id}"

    @property
    def graph_owner(self):
        """Return the registered KG spelling of the permanent MIM owner."""
        return stable_graph_id(self.native_owner)


MATERIAL = MaterialEnrollment(
    compound_id=16,
    native_owner="MIM:0002661",
    name="Yeast extract",
    owner_sha="4d4ebb3d838185ca291e1a592d5b7aaed05dbf7017320eef060f8466cecf79c2",
    target_sha="ce251729d76f69f00991237769e7f0121c9dc160ba8541c1ed155185d5e4d0ac",
    baseline_endpoint="FOODON:03315426",
    total=1876,
    selected=27,
    held={
        "position": 2976,
        "sha256": "9fa0511125ace9b949bbad3529b7333a6337ced4008ccc6e5dcdf46354e40694",
        "predicate": "skos:exactMatch",
        "object": "FOODON:03315426",
        "disposition": "WITHHOLD",
    },
)


def require(ok, message):
    """Reject an unapproved material identity or a change in its enrolled inputs."""
    if not ok:
        raise SourceFinalizationRequired("Reviewed material coordinates: " + message)


def verify_held(supported, withheld, dispositions, enrollment=None):
    """Join the full withheld row and the original disposition to the same frozen owner."""
    enrollment = enrollment or MATERIAL
    held = enrollment.held

    def pair(rows):
        """Select every row connecting the enrolled owner to this held external identifier."""
        return [r for r in rows if r["subject_id"] == enrollment.native_owner and r["object_id"] == held["object"]]

    rows = pair(withheld)
    decisions = pair(dispositions)
    require(not pair(supported) and len(rows) == len(decisions) == 1, "missing or competing held external assertion")
    decision = decisions[0]
    require(
        rows[0]["predicate_id"] == held["predicate"]
        and content_sha256(canonical_json(rows[0])) == held["sha256"]
        and decision["predicate_id"] == held["predicate"]
        and decision["row_sha256"] == held["sha256"]
        and decision["disposition"] == held["disposition"]
        and decision["source_position"] == str(held["position"])
        and decision["owner_record_sha256"] == enrollment.owner_sha,
        "changed complete withheld row or disposition",
    )


class Positions:
    """Resolve and audit original occurrence IDs under one explicitly enrolled permanent owner."""

    def __init__(self, enrollment, records):
        """Freeze the authenticated coordinate membership for this enrollment."""
        self.enrollment = enrollment
        self._records = MappingProxyType(records)
        self._owner_ids = {
            enrollment.graph_owner,
            enrollment.native_owner,
            stable_identifier_uri(enrollment.native_owner),
        }
        self._withheld_ids = {enrollment.source_id, enrollment.held["object"]}

    def keys(self):
        """Expose the complete enrolled denominator for physical graph conservation."""
        return self._records.keys()

    def target(self, locator, original):
        """Return the reviewed native owner or preserve the previous graph endpoint."""
        entry = self._records.get(locator)
        require(
            entry is not None
            and type(original.get("compound_id")) is int
            and original["compound_id"] == self.enrollment.compound_id
            and content_sha256(canonical_json(original)) == entry[0],
            "different original source row or location",
        )
        return self.enrollment.graph_owner if entry[1] else self.enrollment.baseline_endpoint

    def owner_at(self, locator, original, endpoint):
        """Give identity credit only for selected native positions at their approved endpoint."""
        require(self.target(locator, original) == endpoint, "different endpoint at selected or open coordinate")
        return endpoint if endpoint == self.enrollment.graph_owner else None

    def observe_node(self, row):
        """Require the preferred owner declaration and exclude held aliases from the finished graph."""
        material = self.enrollment
        aliases = {
            alias for field in ("xref", "synonym", "same_as") for alias in (row.get(field) or "").split("|") if alias
        }
        if row["id"] == material.graph_owner:
            require(row["name"] == material.name and not aliases, "unreviewed permanent owner name or alias")
            return 1
        if compact_identifier(row["id"]) in self._withheld_ids:
            require(not aliases.intersection(self._owner_ids), "unreviewed owner alias")
        if row["id"] in self._owner_ids:
            require(
                not any(compact_identifier(alias) in self._withheld_ids for alias in aliases), "held external alias"
            )
        return 0

    def observe_edge(self, row, seen):
        """Compare direct source occurrence, native record and graph endpoint in both directions."""
        material = self.enrollment
        terms = {row["subject"], row["object"]}
        require(
            not (
                terms.intersection(self._owner_ids)
                and any(compact_identifier(term) in self._withheld_ids for term in terms)
                and any(row.get(key) in EQUIVALENCE for key in ("predicate", "relation"))
            ),
            "held source or external mapping became active",
        )
        key = row.get("source_assertion_id", "")
        ingredient = row["predicate"] == "biolink:has_part" and row["subject"].startswith("mediadive.solution:")
        if key not in self._records:
            if ingredient:
                require(row["object"] not in self._owner_ids, "unreviewed owner outside native coordinates")
                if row.get("source_record"):
                    require(
                        read_json(row["source_record"].encode()).get("compound_id") != material.compound_id,
                        "additional original ingredient outside native coordinates",
                    )
            return
        require(
            ingredient and key not in seen and row["subject"] == key.split("#")[0], "misplaced or duplicate occurrence"
        )
        self.owner_at(key, read_json(row["source_record"].encode()), row["object"])
        seen.add(key)


def positions(coverage_bytes, release_bytes, snapshots=None):
    """Verify the exact native authorizations, mapping hold and denominator before producing any graph IDs."""
    require(content_sha256(coverage_bytes) == COVERAGE_SHA, "different native coordinate coverage")
    doc = read_json(coverage_bytes)
    inputs = doc["source_inputs"]
    final = doc["final_mapping"]
    require(
        doc["source_id"] == MATERIAL.source_id
        and doc["target"]["semantic_digest"]["sha256"] == MATERIAL.target_sha
        and inputs["owner"]["sha256"] == MATERIAL.owner_sha
        and inputs["archive"]["sha256"] == iron.RELEASE_SHA
        and final["owner_assertions"] == [MATERIAL.held],
        "different source, owner, target or mapping assertion",
    )
    reviews = doc.get("native_reviews", {})
    require(
        set(reviews) == {"primary", "skeptic"}
        and reviews["primary"]["path"] != reviews["skeptic"]["path"]
        and reviews["primary"]["sha256"] != reviews["skeptic"]["sha256"],
        "missing two separate native reviews",
    )
    if snapshots is not None:
        for role, kg in ORIGINAL_ROLES.items():
            require(snapshots.get(kg, {}).get("sha256") == inputs[role]["sha256"], "different native input " + kg)
        require(
            snapshots.get(ROLE, {}).get("sha256") == COVERAGE_SHA
            and snapshots.get(iron.RELEASE_ROLE, {}).get("sha256") == iron.RELEASE_SHA,
            "selected source evidence is missing or changed",
        )
    verify_held(*iron.release_tables(release_bytes, final))
    records, claims = {}, []
    for row in doc["coverage"]:
        key = row["coordinate"]
        selected = row["scope"] == "SELECTED"
        require(
            key not in records
            and (
                (selected and row["disposition"] == "SUPPORTED" and row["owner_id"] == MATERIAL.native_owner)
                or (row["scope"] == row["disposition"] == "OPEN" and row["owner_id"] is None)
            ),
            "duplicate or unreviewed native coordinate",
        )
        if selected:
            claims.append(
                {
                    **row,
                    "source_id": MATERIAL.source_id,
                    "graph_id": MATERIAL.graph_owner,
                    "scope": "listed_source_coordinate",
                }
            )
        records[key] = (row["source_row_sha256"], selected)
    require(
        len(records) == MATERIAL.total
        and len(claims) == MATERIAL.selected
        and content_sha256(canonical_json(claims)) == CLAIMS_SHA,
        "different native claims or incomplete denominator",
    )
    return Positions(MATERIAL, records)


def selected(profile, snapshots):
    """Check that the requested material enrollment agrees with the persisted input declaration."""
    active = profile == PROFILE
    require(active == (ROLE in snapshots), "different selected source profile or material evidence")
    return active


def load(transform):
    """Read the native coverage and shared reviewed archive through the ordinary immutable input recorder."""
    path = getattr(transform, "reviewed_material_coordinate_path", None)
    release = getattr(transform, "reviewed_iron_release_path", None)
    require(path is not None and release is not None, "missing coordinate or shared release input")
    with snapshot_consumed_input(transform, ROLE, Path(path).absolute(), binary=True) as stream:
        coverage = stream.read()
    with snapshot_consumed_input(transform, iron.RELEASE_ROLE, Path(release).absolute(), binary=True) as stream:
        return positions(coverage, stream.read(), transform.consumed_input_snapshots)


def read_recorded(profile, snapshots, guard):
    """Reopen both enrolled native inputs when checking a previously finalized source."""
    if selected(profile, snapshots):
        coverage = guard.capture(Path(snapshots[ROLE]["path"]), retain=True)
        release = guard.capture(Path(snapshots[iron.RELEASE_ROLE]["path"]), retain=True)
        return positions(coverage, release, snapshots)
    return None
