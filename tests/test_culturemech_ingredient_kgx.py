"""Check typed, source-specific CultureMech transport on the actual reader with synthetic scalar inputs."""

import json
import zipfile
from copy import deepcopy
from pathlib import Path

import pytest

from kg_microbe import culturemech_ingredient_kgx as cm
from kg_microbe import reviewed_ingredient_identifiers as ids_profile
from kg_microbe import reviewed_ingredient_kgx as graph
from kg_microbe.utils.ingredient_bundle_contract import canonical_json
from tests.test_reviewed_ingredient_kgx import projection

SOURCE1 = cm.CM_PREFIX + "1" * 64
SOURCE2 = cm.CM_PREFIX + "2" * 64
OWNER = "MIM.ingredient:0000002"


def result():
    """Use one supported reference and one held reference with no remaining observations."""
    supported = {
        "source_position": 42,
        "source_id": SOURCE1,
        "owner": OWNER,
        "historical_disposition": "WITHHOLD",
        "disposition": "SUPPORTED",
        "target_sha256": "1" * 64,
        "entry_sha256": "2" * 64,
        "primary_sha256": "3" * 64,
        "skeptic_sha256": "4" * 64,
        "observation_count": 2,
        "observation_hashes": ["5" * 64, "5" * 64],
    }
    withheld = dict(
        supported,
        source_position=91,
        source_id=SOURCE2,
        owner=None,
        historical_disposition="SUPPORTED",
        disposition="WITHHOLD",
        observation_count=0,
        observation_hashes=[],
    )
    return {
        "profile": cm.CM_RESULT,
        "production_authorized": False,
        "native_manifest_sha256": "6" * 64,
        "registry_release_sha256": cm.RELEASE_SHA256,
        "transition_ledger_sha256": "7" * 64,
        "counts": {"reconciled_binding_transitions": 2, "transition_occurrences": 2},
        "decisions": [supported, withheld],
        "edges": [{"subject": SOURCE1, "predicate": "skos:exactMatch", "object": OWNER}],
    }


def base_graph(path):
    """Represent a previously pinned closed version-2 input with actual native canonical graph tables."""
    data = projection()
    tables, ids, edges = graph.graph_tables(*data)
    for name in graph.REGISTRY_MEMBERS:
        tables["registry/" + name] = b""
    tables["registry/registered-ingredients.tsv"] = (
        b"kgm_id\trecord_mapping_status\nMIM.ingredient:0000001\tMAPPED\nMIM.ingredient:0000002\tUNMAPPED\n"
    )
    tables["registry/manifest.json"] = graph._json(
        {
            "release_manifest_sha256": cm.RELEASE_SHA256,
            "counts": {"registry_owners": 2},
            "members": {
                name: cm.digest(tables["registry/" + name]) for name in graph.REGISTRY_MEMBERS - {"manifest.json"}
            },
        }
    )
    source = "mediadive.ingredient:12345"
    h = "3" * 64
    rows = {
        "nodes.tsv": [
            ("MIM.ingredient:0000001", "permanent_ingredient", "MAPPED"),
            (OWNER, "permanent_ingredient", "UNMAPPED"),
            (source, "reviewed_provider", ""),
        ],
        "edges.tsv": [(source, "skos:exactMatch", OWNER)],
        "decisions.tsv": [(source, "SUPPORTED", OWNER, 1, h, h, h, h, "4" * 64)],
        "occurrences.tsv": [(source, 1, 1, 1, h, h)],
    }
    provider_files = {name: ids_profile._table(name, values) for name, values in rows.items()}
    provider_manifest = (
        canonical_json(
            {
                "profile": ids_profile.PROFILE,
                "release_sha256": cm.RELEASE_SHA256,
                "selection_sha256": h,
                "production_authorized": False,
                "files": {name: cm.digest(data) for name, data in provider_files.items()},
                "counts": {
                    "registered_owners": 2,
                    "reviewed_sources": 1,
                    "supported": 1,
                    "withheld": 0,
                    "original_occurrences": 1,
                },
            }
        )
        + b"\n"
    )
    pin = cm.digest(provider_manifest)
    tables[f"providers/{pin}/manifest.json"] = provider_manifest
    for name, raw in provider_files.items():
        tables[f"providers/{pin}/{name}"] = raw
    tables["manifest.json"] = graph._json(
        {
            "profile": "kg-microbe-reviewed-identifier-kgx/v2",
            "registry_sha256": cm.REGISTRY_PIN,
            "release_sha256": cm.RELEASE_SHA256,
            "provider_manifests_sha256": [pin],
            "counts": {"nodes": len(ids), "edges": len(edges), "registered_owners": 2},
            "members": {name: cm.digest(raw) for name, raw in tables.items()},
        }
    )
    with zipfile.ZipFile(path, "x") as archive:
        for name, raw in tables.items():
            archive.writestr(name, raw)
    return tables


def test_original_cm_graph_and_closed_typed_archive(tmp_path, monkeypatch):
    """Archive the source-specific proof, preserve original rows and read back all canonical KGX memberships."""
    base = tmp_path / "baseline.zip"
    original = base_graph(base)
    data = result()
    source = tmp_path / "reference.json"
    source.write_bytes(canonical_json(data) + b"\n")
    entry = {
        "result_sha256": cm.digest(source.read_bytes()),
        "native_manifest_sha256": data["native_manifest_sha256"],
        "transition_ledger_sha256": data["transition_ledger_sha256"],
        "producer_commit": "a" * 40,
    }
    catalog = {
        "profile": cm.PROFILE,
        "registry_sha256": cm.REGISTRY_PIN,
        "release_sha256": cm.RELEASE_SHA256,
        "base_graph_archives_sha256": [cm.digest(base.read_bytes())],
        "culturemech_results": [entry],
    }
    monkeypatch.setattr(cm, "committed_catalog", lambda *_: catalog)
    schema = Path(__file__).parent / "resources/biolink_4_4_6"
    monkeypatch.setenv("KG_MICROBE_BIOLINK_MODEL", str(schema / "biolink-model.yaml"))
    monkeypatch.setenv("KG_MICROBE_BIOLINK_PREDICATE_MAP", str(schema / "predicate_mapping.yaml"))
    assembled = cm.assemble(base, source)
    members, ids, edges, _ = assembled
    assert {SOURCE1, SOURCE2} <= ids and (SOURCE1, "skos:exactMatch", OWNER) in edges
    assert all(SOURCE2 not in triple for triple in edges)
    assert members["culturemech/reviewed-identifiers.json"] == source.read_bytes()
    assert members["base-identifier-manifest.json"] == original["manifest.json"]
    assert members["base-identifier-prefix-map.json"] == original["prefix-map.json"]
    assert json.loads(members["prefix-map.json"]) == {
        **json.loads(original["prefix-map.json"]),
        "MIMCMREFv1": "https://culturebotai.github.io/MediaIngredientMech/source-material-reference/v1/culturemech/",
    }
    assert all(
        members[name] == raw
        for name, raw in original.items()
        if name not in {"nodes.tsv", "edges.tsv", "manifest.json", "prefix-map.json"}
    )
    for name in ["nodes.tsv", "edges.tsv"]:
        old = list(graph._rows(original[name]))
        assert [
            r for r in graph._rows(members[name]) if not (r.get("id") or r["subject"]).startswith(cm.CM_PREFIX)
        ] == old
    provenance = next(r for r in graph._rows(members["edges.tsv"]) if r["subject"] == SOURCE1)
    assert provenance == graph.reviewed_identity_edge(SOURCE1, OWNER)
    manifest = json.loads(members["manifest.json"])
    assert (
        manifest["culturemech_result"] == entry
        and manifest["counts"]["culturemech_observations"] == 2
        and manifest["counts"]["culturemech_withheld_sources"] == 1
    )
    archive = tmp_path / "extended.zip"
    cm.archive_graph(archive, *assembled, context=cm.CM_CONTEXT)
    cm.archive_graph(archive, *cm.assemble(base, source), verify=True, context=cm.CM_CONTEXT)
    assert (
        cm.selected_context(archive, cm.CM_CONTEXT, cm.COMPLETE_CM_CONTEXT, cm.SourceAdmission(), verify=True)
        == cm.CM_CONTEXT
    )
    current = tmp_path / "current.zip"
    complete = cm.assemble(base, source, complete_prefixes=True)
    assert json.loads(complete[0]["manifest.json"])["profile"] == cm.COMPLETE_PROFILE
    assert complete[0]["base-identifier-prefix-map.json"] == original["prefix-map.json"]
    assert all(
        complete[0][name] == raw for name, raw in members.items() if name not in {"prefix-map.json", "manifest.json"}
    )
    cm.archive_graph(current, *complete, context=cm.COMPLETE_CM_CONTEXT)
    assert (
        cm.selected_context(current, cm.CM_CONTEXT, cm.COMPLETE_CM_CONTEXT, cm.SourceAdmission(), verify=True)
        == cm.COMPLETE_CM_CONTEXT
    )
    with pytest.raises(ValueError, match="Archived identifier prefix map differs"):
        cm.archive_graph(archive, *assembled, verify=True)
    source.write_bytes(source.read_bytes() + b" ")
    with pytest.raises(ValueError, match="Unenrolled CultureMech"):
        cm.assemble(base, source)
    catalog["culturemech_results"] = []
    with pytest.raises(ValueError, match="Unenrolled CultureMech"):
        cm._select(catalog, cm.digest(base.read_bytes()), entry["result_sha256"])


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d["decisions"][0].update(source_id="mediadive.ingredient:42"),
        lambda d: d["decisions"][1].update(source_position=42),
        lambda d: d["decisions"][0].update(skeptic_sha256="3" * 64),
        lambda d: d["decisions"][0].update(owner="MIM.ingredient:0000999"),
        lambda d: d["decisions"][1].update(owner=OWNER),
        lambda d: d["decisions"][0].update(context="unprojected text"),
        lambda d: d["decisions"][0].update(observation_count=True),
        lambda d: d["decisions"][0].update(observation_hashes=["short"], observation_count=1),
        lambda d: d["edges"].append({"subject": SOURCE2, "predicate": "skos:exactMatch", "object": OWNER}),
        lambda d: d["edges"][0].update(predicate="biolink:related_to"),
        lambda d: d["counts"].update(transition_occurrences=3),
        lambda d: d.update(transition_ledger_sha256="0" * 64),
        lambda d: d.update(registry_release_sha256="0" * 64),
        lambda d: d.update(production_authorized=True),
    ],
)
def test_reject_different_cm_origin_and_decision(mutation):
    """Typed scalar provenance and complementary positive/withhold semantics cannot be relabeled."""
    data = result()
    enrollment = deepcopy(data)
    mutation(data)
    with pytest.raises(ValueError):
        cm._decisions(data, enrollment, {OWNER})
