"""
Read the enrolled December BacDive material through the ordinary utilization writer (#2007, 2026-12-09).

Inputs are the source and local METPO routing template. Output contains only verified field hashes,
a native ChEBI identifier and aggregate counts. The focused probe discards all graph rows.
"""

import argparse
import csv
import io
import json
import os
from pathlib import Path

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.bacdive import material_occurrences as material
from kg_microbe.transform_utils.bacdive.bacdive import BacDiveTransform
from kg_microbe.transform_utils.bacdive.emission import StrainProvenanceWriter
from kg_microbe.transform_utils.bacdive.ncit_category_claims import _native_records
from kg_microbe.transform_utils.bacdive.references import reference_dois
from kg_microbe.transform_utils.constants import UTILIZATION_ACTIVITY, UTILIZATION_TYPE_TESTED
from kg_microbe.utils.graph_schema import CANONICAL_EDGE_HEADER, CANONICAL_NODE_HEADER
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.mapping_file_utils import load_metpo_metabolite_utilization_mappings
from kg_microbe.utils.tsv_io import tsv_writer

ROUTING_SHA = "8ef8929f3f8d3ed61ba41f062548a3d4d2e058932c522b7ddb3a01d1e06cef63"


def capture_routing(guard):
    """Load the native routing parser from the exact template bytes selected for this replay."""
    path = Path(os.environ["KG_MICROBE_METPO_TEMPLATE_DIR"]) / "metpo-properties.tsv"
    template = guard.capture(path, retain=True)
    material.require(content_sha256(template) == ROUTING_SHA, "Different original routing template")
    return load_metpo_metabolite_utilization_mappings(template_text=template.decode("utf-8"))


def inspect(raw, input_receipt, *, mim_evidence=False, first=False, source_iri=False):
    """Validate the opaque selection and replay its complete parent blocks through the native writer."""
    guard = SourceAdmission()
    original = guard.capture(raw, retain=True)
    material.require(content_sha256(original) == material.RAW_SHA, "Different source input")
    receipt_bytes = guard.capture(input_receipt, retain=True)
    if mim_evidence:
        identity, fields = material.mim_cohort(receipt_bytes)
    else:
        identity = material.QUINIC
        receipt = read_json(receipt_bytes)
        material.require(
            receipt["original_source_sha256"] == material.RAW_SHA
            and receipt["source_key"] == identity.source_key
            and receipt["native_chemical_id"] == identity.target,
            "Different source control",
        )
        fields = receipt["selected"]
    if first:
        fields = fields[:1]
    selected = {row["coordinate_sha256"]: row for row in fields}
    material.require(selected and len(selected) == len(fields), "Missing or repeated source selection")
    parents = {row["record_sha256"] for row in selected.values()}
    transform = BacDiveTransform.__new__(BacDiveTransform)
    transform.knowledge_source = "infores:bacdive"
    transform.node_header = CANONICAL_NODE_HEADER
    transform.edge_header = [*CANONICAL_EDGE_HEADER, "value", "unit", "publications", "original_object"]
    transform.chemical_loader = None
    transform.chebi_categories = {}
    transform.metpo_metabolite_utilization_mappings = capture_routing(guard)
    observations, found, matched_source = [], set(), {}
    without_predicate = set()
    with io.BytesIO(original) as stream:
        for index, (_, record) in enumerate(_native_records(stream)):
            block = record.get(material.SCOPE[0], {}).get(material.SCOPE[1])
            if not any(
                material.match(item, identity) == "exact_material" for _, item in material.material_items(block)
            ):
                continue
            record_sha = content_sha256(canonical_json(record))
            if record_sha not in parents:
                continue
            material.require(record_sha not in found, "Repeated parent record")
            found.add(record_sha)
            for field, item in material.material_items(block):
                if material.match(item, identity) == "exact_material":
                    observed = material.coordinate(record_sha, field, item)
                    if observed["coordinate_sha256"] in selected:
                        matched_source[observed["coordinate_sha256"]] = observed
                        route = transform.metpo_metabolite_utilization_mappings.get(
                            item.get(UTILIZATION_TYPE_TESTED), {}
                        )
                        if not (route.get(item.get(UTILIZATION_ACTIVITY)) or {}).get("curie"):
                            without_predicate.add(observed["coordinate_sha256"])
            before = len(observations)
            with io.StringIO() as nodes, io.StringIO() as edges, io.StringIO() as diagnostics:
                edge_writer = StrainProvenanceWriter(
                    tsv_writer(edges),
                    knowledge_source=transform.knowledge_source,
                    ks_column_index=transform.edge_header.index("primary_knowledge_source"),
                    publications_column_index=transform.edge_header.index("publications"),
                )
                transform._emit_metabolite_utilization(
                    block,
                    "unused:subject",
                    tsv_writer(nodes),
                    edge_writer,
                    reference_dois(record),
                    conflict_context={
                        "record_id": record.get("General", {}).get("BacDive-ID", index),
                        "record_position": index + 1,
                        "diagnostics": diagnostics,
                    },
                    material_context=(record, observations),
                    material_identity=identity,
                )
                edges.seek(0)
                written = sum(row[2] == identity.target for row in csv.reader(edges, delimiter="\t"))
                material.require(written == len(observations) - before, "Serialized native material endpoint mismatch")
    material.require(found == parents and matched_source == selected, "Missing or changed selected source field")
    selected_output = [item for item in observations if item["coordinate_sha256"] in selected]
    result = (
        material.verify_mim_writer_report(selected_output, receipt_bytes, first=first, include_source_iri=source_iri)
        if mim_evidence
        else material.writer_report(selected_output, include_source_iri=source_iri)
    )
    missing = set(selected).difference(item["coordinate_sha256"] for item in selected_output)
    material.require(missing == without_predicate, "Unexpected material omission by native writer")
    material.require(
        all(row == selected[row["coordinate_sha256"]] for row in selected_output), "Changed original field"
    )
    guard.verify()
    return {
        **result,
        "scope": "focused_native_material_writer_replay",
        "selected_source_fields": len(selected),
        "fields_without_native_writer_event": len(selected) - len(selected_output),
        "fields_without_native_predicate": sorted(without_predicate),
        "source_receipt_sha256": content_sha256(receipt_bytes),
        "routing_template_sha256": ROUTING_SHA,
        "historical_graph_edges_verified_by_coordinate": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--mim-evidence", action="store_true", help="Read the pinned MIM material cohort.")
    parser.add_argument("--first", action="store_true", help="Replay only the first scoped source field.")
    parser.add_argument("--source-iri", action="store_true", help="Include the exact material's provenance IRI.")
    args = parser.parse_args()
    print(
        json.dumps(
            inspect(
                args.raw, args.selection, mim_evidence=args.mim_evidence, first=args.first, source_iri=args.source_iri
            ),
            indent=2,
            sort_keys=True,
        )
    )
