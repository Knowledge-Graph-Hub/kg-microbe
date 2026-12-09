"""Consume the finite, twice-reviewed distilled-water positions from the native MIM export."""

from pathlib import Path
from types import MappingProxyType

from kg_microbe.ingredient_review_profiles import JCM_AND_COMPOSED_WATER as COMBINED_PROFILE
from kg_microbe.ingredient_review_profiles import JCM_AND_WATER as PROFILE
from kg_microbe.ingredient_review_profiles import JCM_WATER_AND_IRON, JCM_WATER_IRON_AND_MATERIAL
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired

ROLE = "reviewed_distilled_water_coordinate_coverage"
ADDITIONAL_ROLE = "reviewed_distilled_water_additional_coordinate_coverage"
COVERAGE_SHA = "4f34c75a1c8fa92aba53da9778d2d44ba8b16f5c5765d9d3cd8aae7eaebf1f7c"
CLAIMS_SHA = "adc5c99ce54814e707569934b66b9e5d51fa47664ed705c0ba04604db031a51b"
ADDITIONAL_COVERAGE_SHA = "c15ac0bf55948cf3d0fab8ccbfbc0668aec7516fc111624039ad7426de85355c"
ADDITIONAL_CLAIMS_SHA = "e6ac2e0f135994c7d908dc1d72f6912bef8ae5d9b3e3f8929b74600021c436a6"
NATIVE_OWNER = "MIM:0000963"
OWNER = "MIM.ingredient:0000963"
OWNER_SHA = "30756e9f8b487208580935713a6b5dc42318379e75e39300fa2bf6e700405234"
SOURCE = "mediadive.ingredient:4"
NAME = "Distilled water"
HELD = "CHEBI:15377"
ORIGINAL_ROLES = {
    "compounds": "mediadive_compounds",
    "solutions": "mediadive_solutions",
    "media_detailed": "mediadive_media_detailed",
}
EQUIVALENCE = {
    "owl:sameAs",
    "owl:equivalentClass",
    "rdfs:subClassOf",
    "biolink:subclass_of",
    "skos:exactMatch",
    "skos:closeMatch",
    "skos:broadMatch",
    "skos:narrowMatch",
    "biolink:same_as",
    "biolink:exact_match",
    "biolink:close_match",
    "biolink:broad_match",
    "biolink:narrow_match",
}
_NAMESPACES = {
    "owl:": "www.w3.org/2002/07/owl#",
    "skos:": "www.w3.org/2004/02/skos/core#",
    "rdfs:": "www.w3.org/2000/01/rdf-schema#",
    "biolink:": "w3id.org/biolink/vocab/",
}
EQUIVALENCE = EQUIVALENCE | {
    f"{scheme}://{iri}{term.removeprefix(prefix)}"
    for term in EQUIVALENCE
    for prefix, iri in _NAMESPACES.items()
    if term.startswith(prefix)
    for scheme in ("http", "https")
}


def require(condition, reason):
    """Stop a selected run if its original provider, native review or graph differs."""
    if not condition:
        raise SourceFinalizationRequired("Reviewed distilled-water coordinates: " + reason)


def coverage_roles(profile):
    """Return the ordered, independently enrolled native inputs for the selected profile."""
    if profile in (COMBINED_PROFILE, JCM_WATER_AND_IRON, JCM_WATER_IRON_AND_MATERIAL):
        return (ROLE, ADDITIONAL_ROLE)
    return (ROLE,) if profile == PROFILE else ()


def _enrolled_coverage(data, snapshots, role, coverage_sha, claims_sha, count):
    require(content_sha256(data) == coverage_sha, "changed coordinate coverage")
    doc = read_json(data)
    if snapshots is not None:
        for native, kg in ORIGINAL_ROLES.items():
            require(
                snapshots.get(kg, {}).get("sha256") == doc["source_inputs"][native]["sha256"],
                "changed native input " + kg,
            )
        require(snapshots.get(role, {}).get("sha256") == coverage_sha, "coverage input missing")
    coverage = doc["coverage"]
    claims = [
        {**row, "source_id": doc["source_id"], "graph_id": OWNER, "scope": "listed_source_coordinate"}
        for row in coverage
        if row["disposition"] == "SUPPORTED"
    ]
    require(
        doc["source_id"] == SOURCE
        and doc["source_inputs"]["owner"]["sha256"] == OWNER_SHA
        and content_sha256(canonical_json(claims)) == claims_sha,
        "different reviewed source, owner or consumer claims",
    )
    result = {}
    for row in coverage:
        key = row["coordinate"]
        selected = row["disposition"] == "SUPPORTED"
        require(
            key not in result
            and (
                (selected and row["owner_id"] == NATIVE_OWNER and row["scope"] == "SELECTED")
                or (row["owner_id"] is None and row["scope"] == row["disposition"] == "OPEN")
            ),
            "unrecognized coordinate disposition",
        )
        result[key] = row
    require(len(claims) == count and len(result) == 3958, "incomplete scoped population")
    return doc, result


def positions(data, snapshots=None, *, additional_data=None):
    """Compose only disjoint reviewed claims over identical original rows and full source contexts."""
    if snapshots is not None:
        require(
            (ADDITIONAL_ROLE in snapshots) == (additional_data is not None),
            "additional native coverage declaration and bytes disagree",
        )
    first, rows = _enrolled_coverage(data, snapshots, ROLE, COVERAGE_SHA, CLAIMS_SHA, 118)
    selected = {key for key, row in rows.items() if row["disposition"] == "SUPPORTED"}
    if additional_data is not None:
        second, more = _enrolled_coverage(
            additional_data, snapshots, ADDITIONAL_ROLE, ADDITIONAL_COVERAGE_SHA, ADDITIONAL_CLAIMS_SHA, 5
        )
        require(
            first["source_inputs"] == second["source_inputs"]
            and first["final_mapping"] == second["final_mapping"]
            and rows.keys() == more.keys(),
            "different native source, owner, archive or complete position set",
        )
        for key, row in more.items():
            require(
                all(
                    rows[key][attr] == row[attr]
                    for attr in ("source_row_sha256", "source_context_sha256", "medium_detail_copies")
                ),
                "different original row, enclosing context or copy count",
            )
            if row["disposition"] == "SUPPORTED":
                require(key not in selected, "overlapping native admissions")
                selected.add(key)
    return MappingProxyType(
        {key: (row["source_row_sha256"], OWNER if key in selected else SOURCE) for key, row in rows.items()}
    )


def target(coverage, key, original):
    """Select only the source owner or open provider endpoint at the exact original position."""
    entry = coverage.get(key)
    require(
        entry is not None and original.get("compound_id") == 4 and entry[0] == content_sha256(canonical_json(original)),
        "different original water source or coordinate",
    )
    return entry[1]


def load(transform):
    """Consume the operator-selected MIM product through ordinary immutable source reads."""
    artifacts = {}
    for role in coverage_roles(transform.reviewed_ingredient_profile):
        path = transform.reviewed_coordinate_path if role == ROLE else transform.reviewed_additional_coordinate_path
        require(path is not None, "missing native MIM coverage " + role)
        with transform.consume_input(role, Path(path).absolute()) as stream:
            artifacts[role] = stream.buffer.read()
    return positions(
        artifacts[ROLE], transform.consumed_input_snapshots, additional_data=artifacts.get(ADDITIONAL_ROLE)
    )


def read_recorded(profile, snapshots, guard):
    """Do not accept a removed profile or a newly substituted coverage body at finalization."""
    roles = coverage_roles(profile)
    require(
        set(roles) == {ROLE, ADDITIONAL_ROLE}.intersection(snapshots), "selected profile and recorded coverage disagree"
    )
    if roles:
        inputs = {role: guard.capture(Path(snapshots[role]["path"]), retain=True) for role in roles}
        return positions(inputs[ROLE], snapshots, additional_data=inputs.get(ADDITIONAL_ROLE))
    return None


def observe_node(row):
    """Keep the material's native preferred name and the withdrawn equivalence scoped."""
    if row["id"] == OWNER:
        require(
            row["name"] == NAME and not any(row.get(field) for field in ("synonym", "same_as", "xref")),
            "owner has unreviewed aliases or display scope",
        )
        return 1
    if row["id"] in {SOURCE, HELD}:
        for field in ("synonym", "same_as", "xref"):
            require(
                OWNER not in (row.get(field) or "").split("|")
                and NATIVE_OWNER not in (row.get(field) or "").split("|"),
                "unreviewed owner alias",
            )
    return 0


def observe_edge(row, coverage, seen):
    """Audit each approved and open graph occurrence without inferring source-wide identity."""
    endpoints = {row["subject"], row["object"]}
    require(
        not (
            OWNER in endpoints
            and endpoints & {SOURCE, HELD}
            and any(row.get(field) in EQUIVALENCE for field in ("predicate", "relation"))
        ),
        "held material equivalence in graph",
    )
    key = row.get("source_assertion_id", "")
    ingredient = row["predicate"] == "biolink:has_part" and row["subject"].startswith("mediadive.solution:")
    if key not in coverage and not (ingredient and row["object"] in {SOURCE, OWNER}):
        if ingredient and row.get("source_record"):
            original = read_json(row["source_record"].encode())
            require(original.get("compound_id") != 4, "additional original water occurrence outside native coverage")
        return
    require(
        ingredient and key in coverage and key not in seen and row["subject"] == key.split("#")[0],
        "unexpected or duplicate water occurrence",
    )
    require(
        row["object"] == target(coverage, key, read_json(row["source_record"].encode())),
        "wrong endpoint at reviewed or open water coordinate",
    )
    seen.add(key)
