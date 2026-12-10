"""Reopen opaque original BacDive fields for selected chemical materials."""

import io
from collections import Counter
from dataclasses import dataclass

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.bacdive import material_namespace
from kg_microbe.transform_utils.bacdive.ncit_category_claims import _native_records
from kg_microbe.transform_utils.constants import (
    METABOLITE_CHEBI_KEY,
    METABOLITE_KEY,
    METABOLITE_UTILIZATION,
    PHYSIOLOGY_AND_METABOLISM,
)
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json

LABEL = "(-)-quinic acid"
TARGET = "CHEBI:17521"
SOURCE_KEY = material_namespace.source_key(LABEL)
RAW_SHA = "57344e55e5683d168b735b6f186fd239d5637820d0c1559a210945bca883cea2"
CATALOGUE_SHA = "bcbbae81696b41691da740f78ec292204f6551675ba01e8d95217a62699e7205"
CONTROL_SHA = "feb1bc6473fcf32a25121e2da7e4742e59c443c509e1c0301b0aad6015be40ae"
SCOPE = (PHYSIOLOGY_AND_METABOLISM, METABOLITE_UTILIZATION)
FIELDS = ("name", "chebi_id", "chebi_name", "pubchem_name", "pubchem_cid")
ACETONE_COHORT_SHA = "6dbb7ae582b52a651dd03c6dbf30508129eba4267b4975a4ebae24e5fdb26b3c"


@dataclass(frozen=True)
class Material:
    """Literal source label, native chemical identifier and inventory label for a material."""

    label: str
    target: str
    source_key: str

    def __post_init__(self):
        """Require the source key to encode this material's exact spelling."""
        if material_namespace.source_key(self.label) != self.source_key:
            raise ValueError("Material source key differs from the original spelling")


QUINIC = Material(LABEL, TARGET, SOURCE_KEY)


def mim_cohort(raw):
    """Read the versioned MIM observation evidence for the ten original acetone fields."""
    require(content_sha256(raw) == ACETONE_COHORT_SHA, "Different MIM material evidence")
    evidence = read_json(raw)
    item = evidence["material"]
    identity = Material(item["literal_material"], item["native_chemical_id"], item["source_key"])
    selected = []
    for field in evidence["selected"]:
        require(field["serialized_native_chemical_ids"] == [identity.target], "Different MIM writer evidence")
        selected.append({key: field[key] for key in ("coordinate_sha256", "record_sha256", "field", "item_sha256")})
    return identity, selected


def material_items(block):
    """Expose each ordinary typed utilization item using its literal dict or zero-based list location."""
    if isinstance(block, dict):
        yield list(SCOPE), block
    elif isinstance(block, list):
        for index, item in enumerate(block):
            if isinstance(item, dict):
                yield [*SCOPE, index], item


def require(value, message):
    """Abort when the source or enrolled ordinal differs from the fixed prerequisite."""
    if not value:
        raise ValueError(message)


def match(item, identity=QUINIC):
    """Classify the native label and ID independently and retain their disagreements."""
    label = item.get(METABOLITE_KEY) == identity.label
    identifier = item.get(METABOLITE_CHEBI_KEY)
    target = type(identifier) in (int, str) and str(identifier) == identity.target.removeprefix("CHEBI:")
    if label and target:
        return "exact_material"
    if label:
        return "literal_label_only"
    return "native_id_only" if target else "other_material"


def source_inventory(records, *, selected=None):
    """Reconcile opaque record and item digests with their native fields across the entire input."""
    occurrences = []
    groups = Counter()
    record_count = 0
    parents = set()
    for _, record in records:
        record_count += 1
        block = record.get(PHYSIOLOGY_AND_METABOLISM, {}).get(METABOLITE_UTILIZATION)
        record_sha = None
        for path, item in material_items(block):
            kind = match(item)
            groups[kind] += 1
            if kind != "exact_material":
                continue
            if record_sha is None:
                record_sha = content_sha256(canonical_json(record))
            parents.add(record_sha)
            occurrences.append(coordinate(record_sha, path, item))
    require(
        len({r["coordinate_sha256"] for r in occurrences}) == len(occurrences), "Duplicate opaque source coordinate"
    )
    require(occurrences, "No original material matched both the literal label and native ID")
    ordered = sorted(occurrences, key=lambda r: r["coordinate_sha256"])
    if selected == "first":
        result = ordered[:1]
    elif selected is None:
        result = ordered
    else:
        result = [r for r in ordered if r["coordinate_sha256"] == selected]
    require(selected is None or len(result) == 1, "Selected original coordinate is absent")
    return {
        "source_records": record_count,
        "typed_material_items": sum(groups.values()),
        "typed_item_classes": dict(groups),
        "matching_source_records": len(parents),
        "coordinate_count": len(ordered),
        "complete_coordinate_set_sha256": content_sha256(canonical_json(ordered)),
        "selected": result,
    }


def coordinate(record_sha, path, item):
    """Commit to the original complete record, literal field and whole item without disclosing them."""
    location = {"record_sha256": record_sha, "field": path}
    return {
        "coordinate_sha256": content_sha256(canonical_json(location)),
        **location,
        "item_sha256": content_sha256(canonical_json(item)),
    }


def observe_written(parent, path, item, endpoint, observations, identity=QUINIC):
    """Record the native emitter's ingredient endpoint only after its ordinary edge write succeeds."""
    if match(item, identity) != "exact_material":
        return
    require(endpoint == identity.target, "Original material emitted an unexpected native identifier")
    reached = parent
    for key in path:
        reached = reached[key]
    require(reached is item, "Material item did not originate at the reported parent field")
    observations.append(coordinate(content_sha256(canonical_json(parent)), path, item))


def writer_report(observations, identity=QUINIC, *, include_source_iri=False):
    """Report emitted material fields before graph deduplication and final archive admission."""
    ordered = sorted(observations, key=lambda row: row["coordinate_sha256"])
    require(len({row["coordinate_sha256"] for row in ordered}) == len(ordered), "Duplicate emitted material field")
    report = {
        "scope": "source_writer_before_graph_deduplication",
        "original_source_sha256": RAW_SHA,
        "source_key": identity.source_key,
        "native_chemical_id": identity.target,
        "new_mim_bindings": 0,
        "source_fields_observed": len(ordered),
        "material_coordinates": ordered,
    }
    if include_source_iri:
        report["source_iri"] = material_namespace.expand(identity.source_key)
    return report


def verify_mim_writer_report(observations, raw_evidence, *, first=False, include_source_iri=False):
    """Authenticate the MIM bytes that select the material and expected opaque fields for this report."""
    identity, selected = mim_cohort(raw_evidence)
    if first:
        selected = selected[:1]
    result = writer_report(observations, identity, include_source_iri=include_source_iri)
    require(
        result["material_coordinates"] == sorted(selected, key=lambda row: row["coordinate_sha256"]),
        "Observed source fields differ from the selected MIM evidence",
    )
    return {**result, "mim_material_evidence_sha256": content_sha256(raw_evidence), "accepted_source_bindings": 0}


def inspect(raw, catalogue, control, *, selected=None):
    """Read the same frozen material catalogue, node-level control and native records before returning."""
    guard = SourceAdmission()
    original = guard.capture(raw, retain=True)
    require(content_sha256(original) == RAW_SHA, "Different original BacDive records")
    raw_catalogue = guard.capture(catalogue, retain=True)
    raw_control = guard.capture(control, retain=True)
    require(
        content_sha256(raw_catalogue) == CATALOGUE_SHA and content_sha256(raw_control) == CONTROL_SHA,
        "Different material control",
    )
    prior = read_json(raw_control)
    (fact,) = prior["materials"]
    chemical = read_json(raw_catalogue)["metabolites"][fact["catalogue_position_zero_based"]]
    require(
        fact["source_key"] == SOURCE_KEY
        and chemical["name"] == LABEL
        and fact["native_chemical_id"] == TARGET
        and fact["proposed_mim_owner"] == "MIM:0000002"
        and prior["original_source_sha256"] == RAW_SHA
        and fact["catalogue_identity_sha256"]
        == content_sha256(canonical_json({name: chemical[name] for name in FIELDS}))
        and {str(i).removeprefix("CHEBI:") for i in chemical["chebi_id"]} == {"17521"},
        "Different catalogue material",
    )
    with io.BytesIO(original) as stream:
        result = source_inventory(_native_records(stream), selected=selected)
    guard.verify()
    return {
        "scope": "original_material_identity_at_listed_utilization_fields",
        "source_key": SOURCE_KEY,
        "native_chemical_id": TARGET,
        "proposed_mim_owner": fact["proposed_mim_owner"],
        "original_source_sha256": RAW_SHA,
        "catalogue_sha256": CATALOGUE_SHA,
        "node_control_sha256": CONTROL_SHA,
        "new_mim_bindings": 0,
        "historical_graph_edges_verified_by_coordinate": 0,
        **result,
    }
