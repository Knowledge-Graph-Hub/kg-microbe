"""Apply an enrolled source-coordinate material package and retain its original uncovered endpoints."""

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from kg_microbe.ingredient_review_profiles import JCM_WATER_IRON_AND_MATERIAL, MATERIAL_PROFILES
from kg_microbe.transform_utils.mediadive import input_manifest
from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive.water_coordinates import EQUIVALENCE, ORIGINAL_ROLES
from kg_microbe.utils.graph_canonicalization import compact_identifier
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired, snapshot_consumed_input
from kg_microbe.utils.stable_ingredient_kgx import stable_graph_id, stable_identifier_uri

ROLE = "reviewed_permanent_material_coordinate_coverage"
PROFILE = JCM_WATER_IRON_AND_MATERIAL
_ENROLLMENT = input_manifest.registered()
COVERAGE_SHA = _ENROLLMENT["artifacts"][ROLE]["sha256"]
CLAIMS_SHA = _ENROLLMENT["artifacts"][ROLE]["claims_sha256"]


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


def enrollment_for(entry):
    """Keep the scientific owner fields separate from the version-specific physical member roles."""
    return MaterialEnrollment(**{key: value for key, value in entry.items() if key not in {"role", "release_role"}})


# Earlier command-line profiles retain their original owner and immutable roster version.
MATERIAL = enrollment_for(next(entry for entry in _ENROLLMENT["materials"] if entry["role"] == ROLE))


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

    def for_source(self, source_id):
        """Select this original material or return no match for a foreign source."""
        return self if self.enrollment.source_id == source_id else None

    def for_owner(self, graph_id):
        """Select this enrolled graph owner by its permanent KG identifier."""
        return self if self.enrollment.graph_owner == graph_id else None

    def enrollments(self):
        """List the owner checked by this historic single-material reader."""
        return (self.enrollment,)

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


class MaterialCohort:
    """Route a finite set of independently reviewed materials without joining their individual scopes."""

    def __init__(self, members):
        """Reject conflicting owners, source keys or original coordinates across the selected members."""
        self._sources = {}
        self._owners = {}
        self._keys = set()
        for member in members:
            enrollment = member.enrollment
            require(
                enrollment.source_id not in self._sources
                and enrollment.graph_owner not in self._owners
                and self._keys.isdisjoint(member.keys()),
                "overlapping enrolled material source, owner or coordinate",
            )
            self._sources[enrollment.source_id] = member
            self._owners[enrollment.graph_owner] = member
            self._keys.update(member.keys())

    def for_source(self, source_id):
        """Resolve an original provider key only inside its own review."""
        return self._sources.get(source_id)

    def for_owner(self, graph_id):
        """Look up a selected permanent ingredient declaration."""
        return self._owners.get(graph_id)

    def enrollments(self):
        """List all enrolled owners in manifest order."""
        return tuple(member.enrollment for member in self._sources.values())

    def keys(self):
        """Expose the disjoint union for the complete occurrence census."""
        return frozenset(self._keys)

    def observe_node(self, row):
        """Check declared owner nodes and active alias holds for every member."""
        return sum(member.observe_node(row) for member in self._sources.values())

    def observe_edge(self, row, seen):
        """Check artifact-wide mapping holds and row-local original/endpoint integrity."""
        for member in self._sources.values():
            member.observe_edge(row, seen)


def positions(coverage_bytes, release_bytes, snapshots=None, *, entry=None, spec=None):
    """Verify the exact native authorizations, mapping hold and denominator before producing any graph IDs."""
    role = entry["role"] if entry else ROLE
    archive_role = input_manifest.release_role(entry) if entry else iron.RELEASE_ROLE
    enrollment = enrollment_for(entry) if entry else MATERIAL
    coverage_sha = spec["artifacts"][role]["sha256"] if spec else COVERAGE_SHA
    claims_sha = spec["artifacts"][role]["claims_sha256"] if spec else CLAIMS_SHA
    archive_sha = spec["artifacts"][archive_role]["sha256"] if spec else iron.RELEASE_SHA
    manifest_sha = spec["release"]["manifest_sha256"] if spec else iron.MANIFEST_SHA
    require(content_sha256(coverage_bytes) == coverage_sha, "different native coordinate coverage")
    doc = read_json(coverage_bytes)
    inputs = doc["source_inputs"]
    final = doc["final_mapping"]
    require(
        doc["source_id"] == enrollment.source_id
        and doc["target"]["semantic_digest"]["sha256"] == enrollment.target_sha
        and inputs["owner"]["sha256"] == enrollment.owner_sha
        and inputs["archive"]["sha256"] == archive_sha
        and final["owner_assertions"] == [enrollment.held],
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
        for native, kg in ORIGINAL_ROLES.items():
            require(snapshots.get(kg, {}).get("sha256") == inputs[native]["sha256"], "different native input " + kg)
        require(
            snapshots.get(role, {}).get("sha256") == coverage_sha
            and snapshots.get(archive_role, {}).get("sha256") == archive_sha,
            "selected source evidence is missing or changed",
        )
    verify_held(
        *iron.release_tables(release_bytes, final, archive_sha=archive_sha, manifest_sha=manifest_sha), enrollment
    )
    records, claims = {}, []
    for row in doc["coverage"]:
        key = row["coordinate"]
        selected = row["scope"] == "SELECTED"
        require(
            key not in records
            and (
                (selected and row["disposition"] == "SUPPORTED" and row["owner_id"] == enrollment.native_owner)
                or (row["scope"] == row["disposition"] == "OPEN" and row["owner_id"] is None)
            ),
            "duplicate or unreviewed native coordinate",
        )
        if selected:
            claims.append(
                {
                    **row,
                    "source_id": enrollment.source_id,
                    "graph_id": enrollment.graph_owner,
                    "scope": "listed_source_coordinate",
                }
            )
        records[key] = (row["source_row_sha256"], selected)
    require(
        len(records) == enrollment.total
        and len(claims) == enrollment.selected
        and content_sha256(canonical_json(claims)) == claims_sha,
        "different native claims or incomplete denominator",
    )
    return Positions(enrollment, records)


def selected_positions(spec, bodies, snapshots=None):
    """Reconstruct every selected native material independently against its own archived mapping decision."""
    return MaterialCohort(
        positions(bodies[entry["role"]], bodies[input_manifest.release_role(entry)], snapshots, entry=entry, spec=spec)
        for entry in spec["materials"]
    )


def selected(profile, snapshots):
    """Check that the requested material enrollment agrees with the persisted input declaration."""
    active = profile in MATERIAL_PROFILES
    if profile == input_manifest.PROFILE:
        input_manifest.selected(profile, snapshots)
        return True
    require(
        not any(
            input_manifest.material_role(role) and role != ROLE or role.startswith(input_manifest.MATERIAL_RELEASE)
            for role in snapshots
        ),
        "unexpected material member on historical selection",
    )
    require(active == (ROLE in snapshots), "different selected source profile or material evidence")
    return active


def load(transform):
    """Read the native coverage and shared reviewed archive through the ordinary immutable input recorder."""
    if getattr(transform, "reviewed_ingredient_profile", None) == input_manifest.PROFILE:
        path = Path(transform.reviewed_ingredient_manifest_path).absolute()
        with snapshot_consumed_input(transform, input_manifest.ROLE, path, binary=True) as stream:
            manifest_bytes = stream.read()
        spec = input_manifest.document(manifest_bytes)
        bodies = {input_manifest.ROLE: manifest_bytes}
        for role, entry in spec["artifacts"].items():
            with snapshot_consumed_input(transform, role, path.parent / entry["filename"], binary=True) as stream:
                bodies[role] = stream.read()
        input_manifest.verify_bodies(bodies)
        from kg_microbe.transform_utils.mediadive import nested_material

        transform._reviewed_nested_positions = nested_material.from_bodies(bodies)
        if transform._reviewed_nested_positions is not None:
            require(
                transform._reviewed_nested_positions.catalogue_sha
                == transform.consumed_input_snapshots["mediadive_media_list"]["sha256"],
                "original nested provider catalogue differs",
            )
        return selected_positions(spec, bodies, transform.consumed_input_snapshots)
    path = getattr(transform, "reviewed_material_coordinate_path", None)
    release = getattr(transform, "reviewed_iron_release_path", None)
    require(path is not None and release is not None, "missing coordinate or shared release input")
    with snapshot_consumed_input(transform, ROLE, Path(path).absolute(), binary=True) as stream:
        coverage = stream.read()
    with snapshot_consumed_input(transform, iron.RELEASE_ROLE, Path(release).absolute(), binary=True) as stream:
        return positions(coverage, stream.read(), transform.consumed_input_snapshots)


def read_recorded(profile, snapshots, guard):
    """Reopen both enrolled native inputs when checking a previously finalized source."""
    if profile == input_manifest.PROFILE:
        spec = input_manifest.read_recorded(profile, snapshots, guard)
        bodies = {
            role: guard.capture(Path(snapshots[role]["path"]), retain=True)
            for role in {*spec["artifacts"], input_manifest.ROLE}
        }
        input_manifest.verify_bodies(bodies)
        return selected_positions(spec, bodies, snapshots)
    if selected(profile, snapshots):
        coverage = guard.capture(Path(snapshots[ROLE]["path"]), retain=True)
        release = guard.capture(Path(snapshots[iron.RELEASE_ROLE]["path"]), retain=True)
        return positions(coverage, release, snapshots)
    return None
