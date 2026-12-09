"""Preserve the two original external mapping decisions for MediaDive stock 4178."""

from kg_microbe.transform_utils.mediadive import input_manifest
from kg_microbe.transform_utils.mediadive.iron_coordinates import release_tables
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256

SOURCE = "mediadive.solution:4178"
OWNER = "MIM:0002523"
OWNER_PATH = "data/ingredients/mapped/Trace_Element_Solution_SL-10.yaml"
OWNER_SHA = "f027dd33ff5f061453b3bd0557d456a32a239eb11c23aba4732c66684e8ccc62"
SAME_NAME = tuple(f"mediadive.solution:{n}" for n in (595, 2243, 2996, 3527, 4178))
DECISIONS = (
    (2826, "skos:closeMatch", "NCIT:C896", "WITHHOLD"),
    (2827, "skos:exactMatch", "kgmicrobe.ingredient:trace_element_solution_sl-10", "SUPPORTED"),
)
require = input_manifest.require


def verify_rows(expected, supported, withheld, dispositions):
    """Rejoin both complete SSSOM rows to their distinct original ledger positions."""
    decisions = [r for r in dispositions if r["subject_id"] == OWNER]
    observed = [
        {
            "source_position": int(r["source_position"]),
            "row_sha256": r["row_sha256"],
            "predicate_id": r["predicate_id"],
            "object_id": r["object_id"],
            "disposition": r["disposition"],
        }
        for r in decisions
    ]
    require(
        list(expected) == observed
        and all(r["owner_record"] == OWNER_PATH and r["owner_record_sha256"] == OWNER_SHA for r in decisions),
        "changed nested stock owner or external disposition",
    )
    for status, table in (("SUPPORTED", supported), ("WITHHOLD", withheld)):
        selected = [r for r in table if r["subject_id"] == OWNER]
        recorded = [r for r in expected if r["disposition"] == status]
        require(
            len(selected) == len(recorded) == 1
            and selected[0]["object_id"] == recorded[0]["object_id"]
            and selected[0]["predicate_id"] == recorded[0]["predicate_id"]
            and content_sha256(canonical_json(selected[0])) == recorded[0]["row_sha256"],
            "different complete nested stock mapping or release partition",
        )


def verify_enrollment(entry, owner, release, body):
    """Require the source-specific owner, both mapping commitments and their original physical bytes."""
    commitments = entry.get("external_mapping_commitments")
    require(
        entry["native_owner"] == OWNER
        and entry["owner_sha256"] == OWNER_SHA
        and tuple(entry.get("same_name_source_ids", ())) == SAME_NAME
        and entry.get("generic_label_disposition") == "SOURCE_ID_ONLY"
        and type(owner["external_assertions"]) is int
        and owner["external_assertions"] == 2
        and isinstance(commitments, list)
        and owner.get("external_mapping_commitments") == commitments
        and [(r["source_position"], r["predicate_id"], r["object_id"], r["disposition"]) for r in commitments]
        == list(DECISIONS),
        "changed stock 4178 owner, name scope or external mapping commitments",
    )
    require(isinstance(body, bytes), "missing original nested stock mapping release")
    tables = release_tables(body, release)
    verify_rows(commitments, *tables)
    return commitments
