"""Reconcile frozen BacDive material proposals with the ordinary graph's chemical nodes."""

import csv
import hashlib
import io
import json
import tarfile
from collections import defaultdict

import yaml

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.bacdive import material_namespace
from scripts.mim_reviewed_release import row_sha256

CATALOGUE = "bcbbae81696b41691da740f78ec292204f6551675ba01e8d95217a62699e7205"
TYPED = "4a745aa2baca91b298daa35360de746b218ddf591c56fb7f14aef2828923f969"
OUTCOMES = "76c38a823f6fe2449a93f3022df94ef6f1444ce475ebd553bb57db81f38d83b8"
PROPOSALS = "78cbd309e297145194dcf947087e4213e0f6ce89aa76d2ad7caecc602fdd14f4"
RELEASE = "4094cbd487e9bf4eb286430e9524063e5b26eddafd45aedf632a9b49d823bb1d"
FINALIZATION = "6e1f02f9500ff880bbcdc419f0e07490a009d2691ce08eb154b90357a6552822"
ORIGINAL = "57344e55e5683d168b735b6f186fd239d5637820d0c1559a210945bca883cea2"
FIELDS = ("name", "chebi_id", "chebi_name", "pubchem_name", "pubchem_cid")


def require(ok, message):
    """Reject incomplete or unrelated source evidence."""
    if not ok:
        raise ValueError(message)


def digest(data):
    """Fingerprint exact source bytes."""
    return hashlib.sha256(data).hexdigest()


def object_hash(value):
    """Reproduce the proposal producer's digest of a complete JSON value."""
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())


def rows(data):
    """Read the frozen TSV or SSSOM body from captured bytes."""
    lines = io.StringIO(data.decode(), newline="")
    return csv.DictReader((line for line in lines if not line.startswith("#")), delimiter="\t", quoting=csv.QUOTE_NONE)


def captured(guard, path, expected):
    """Parse only the bytes authenticated by the ordinary admission guard."""
    data = guard.capture(path, retain=True)
    require(digest(data) == expected, f"Different enrolled input: {path}")
    return data


def material_fact(decision, proposal, typed, catalogue, exact, supported, guard, mim):
    """Check literal material identity at the original catalogue position and released SSSOM row."""
    key, owner, target = (decision[name] for name in ("source_id", "mim_id", "chebi_id"))
    require(
        decision["outcome"] == "propose_original_bacdive_material_link"
        and decision["scope"] == "source_typed_substrate"
        and proposal["current_source_action"] == "proposal_for_source_review"
        and proposal["original_proposal_sha256"] == object_hash(decision)
        and proposal["mim_id"] == owner
        and proposal["provider_target"] == target,
        "Original material proposal differs",
    )
    pos = decision["original_catalogue_position"]
    material = catalogue[pos]
    name = material["name"]
    original = [r for r in typed if r["role"].startswith("native_tested_")]
    require(
        key == material_namespace.source_key(name)
        and {r["label"] for r in original} == {name}
        and {r["target_id"] for r in original} == {target}
        and object_hash(sorted(typed, key=lambda r: tuple(r.values()))) == decision["source_material_rows_sha256"]
        and object_hash({k: material[k] for k in FIELDS}) == decision["original_catalogue_identity_sha256"]
        and {"CHEBI:" + str(v).removeprefix("CHEBI:") for v in material["chebi_id"]} == {target},
        "Original typed material identity differs",
    )
    require(len(exact) == 1, "Missing or competing supported exact owner")
    row = exact[0]
    pos_id = row["source_position"]
    require(
        row["subject_id"] == owner
        and pos_id == proposal["december_exact_position"]
        and row["row_sha256"] == supported[(owner, target)]
        and row["owner_record_sha256"] == proposal["december_owner_sha256"],
        "Different released assertion or owner",
    )
    native = yaml.safe_load(captured(guard, mim / row["owner_record"], row["owner_record_sha256"]))
    require(native["mim_id"] == owner and native["identifier"] == target, "Native permanent owner differs")
    return {
        "source_key": key,
        "source_key_sha256": proposal["source_key_sha256"],
        "native_chemical_id": target,
        "proposed_mim_owner": owner,
        "owner_sha256": row["owner_record_sha256"],
        "sssom_position": int(pos_id),
        "sssom_row_sha256": row["row_sha256"],
        "catalogue_position_zero_based": pos,
        "catalogue_identity_sha256": decision["original_catalogue_identity_sha256"],
        "typed_material_rows_sha256": decision["source_material_rows_sha256"],
        "source_action": "proposal_for_source_review",
    }


def inspect_materials(kg, inventory, mim, archive, source_key=None):
    """Return only material-node evidence. The frozen graph has no source-key occurrence ledger."""
    guard = SourceAdmission()
    vocab = list(rows(captured(guard, inventory / "source-inputs/bacdive.tsv", TYPED)))
    decisions = json.loads(captured(guard, inventory / "bacdive-final-source-bindings/outcomes.json", OUTCOMES))
    proposals = list(
        rows(
            captured(guard, mim / "reports/successor_sssom_20261208/bacdive-source-proposals/proposals.tsv", PROPOSALS)
        )
    )
    by_hash = {r["source_key_sha256"]: r for r in proposals}
    require(len(by_hash) == len(proposals) == 131, "Incomplete proposal cohort")
    selected = [
        r
        for r in decisions
        if digest(r["source_id"].encode()) in by_hash and (source_key is None or r["source_id"] == source_key)
    ]
    require(len(selected) == (131 if source_key is None else 1), "Source outside enrolled proposal set")
    catalogue = json.loads(captured(guard, kg / "data/raw/assay_kits_simple.json", CATALOGUE))["metabolites"]
    root = kg / "data/transformed/bacdive"
    marker = json.loads(captured(guard, root / "source_finalization.json", FINALIZATION))
    require(ORIGINAL in {r["sha256"] for r in marker["inputs"]}, "Ordinary graph did not use the frozen native source")
    require(guard.capture(kg / "data/raw/bacdive_strains.json")["sha256"] == ORIGINAL, "Original source differs")
    payload = captured(guard, archive, RELEASE)
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as package:
        exact = defaultdict(list)
        for row in rows(package.extractfile("mapping-dispositions.tsv").read()):
            if row["predicate_id"] == "skos:exactMatch" and row["disposition"] == "SUPPORTED":
                exact[row["object_id"]].append(row)
        supported = {
            (r["subject_id"], r["object_id"]): row_sha256(r)
            for r in rows(package.extractfile("ingredient_mappings.sssom.tsv").read())
            if r["predicate_id"] == "skos:exactMatch"
        }
    by_source = defaultdict(list)
    for item in vocab:
        by_source[item["source_id"]].append(item)
    facts = []
    for row in selected:
        key = row["source_id"]
        facts.append(
            material_fact(
                row,
                by_hash[digest(key.encode())],
                by_source[key],
                catalogue,
                exact[row["chebi_id"]],
                supported,
                guard,
                mim,
            )
        )
    targets = {f["native_chemical_id"] for f in facts}
    present = defaultdict(list)
    for node in rows(captured(guard, root / "nodes.tsv", marker["members"]["nodes.tsv"]["sha256"])):
        if node["id"] in targets:
            present[node["id"]].append(object_hash(node))
    for fact in facts:
        fact["ordinary_native_node_row_sha256"] = sorted(present.get(fact["native_chemical_id"], []))
    guard.verify()
    return {
        "profile": "bacdive-material-proposal-readback/v1",
        "source_catalogue_sha256": CATALOGUE,
        "typed_inventory_sha256": TYPED,
        "original_source_sha256": ORIGINAL,
        "proposal_evidence_sha256": OUTCOMES,
        "proposal_ledger_sha256": PROPOSALS,
        "reviewed_release_sha256": RELEASE,
        "ordinary_finalization_sha256": FINALIZATION,
        "ordinary_native_nodes_sha256": marker["members"]["nodes.tsv"]["sha256"],
        "ordinary_declared_edges_sha256": marker["members"]["edges.tsv"]["sha256"],
        "inventory_source_keys": len(by_source),
        "enrolled_proposals": len(proposals),
        "selected_proposals": len(facts),
        "distinct_selected_native_ids": len(targets),
        "distinct_selected_native_ids_present": len(present),
        "accepted_source_bindings": 0,
        "verified_graph_occurrences": 0,
        "materials": sorted(facts, key=lambda f: f["source_key"]),
    }
