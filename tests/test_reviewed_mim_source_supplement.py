"""Exercise the private two-source admission, retained observations and native source projection."""

import hashlib
import json
import tarfile
from multiprocessing.pool import ThreadPool
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml

from kg_microbe.merge_utils.reviewed_mim_source_supplement import (
    NATIVE_MANIFEST,
    OPTION,
    PACKAGE_MANIFEST,
    ReviewedSourceSupplement,
    source_assertions,
    verify_coordinates,
)
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.mim_registry.overlay import SUPPORTED, UNIFIED, read_graph
from kg_microbe.utils.ingredient_bundle_contract import canonical_json
from kg_microbe.utils.stable_ingredient_kgx import ASSERTION_JSON, STABLE_PROFILE
from kg_microbe.utils.stable_source_candidate import REGISTERED_OWNER_CONTRACT
from tests.test_mim_registry_overlay import write_graph


def native_row(lane, payload, **fields):
    """Construct only the edges needed to exercise the selector, independently of native scientific validation."""
    if lane == "source_identity":
        payload = {"subject_id": fields["subject"], "object_id": fields["object"], "predicate_id": fields["predicate"]}
    return {
        ASSERTION_JSON: canonical_json(
            dict(
                lane=lane,
                payload=payload,
                representation="active_mapping",
                native_disposition="SUPPORTED",
                consumer_disposition="SUPPORTED",
            )
        ).decode(),
        "primary_knowledge_source": "infores:mediaingredientmech",
        "knowledge_level": "knowledge_assertion",
        "agent_type": "manual_agent",
        "ingredient_profile": STABLE_PROFILE,
        "ingredient_bundle_sha256": NATIVE_MANIFEST,
        **fields,
    }


@pytest.fixture()
def corpus(tmp_path):
    """Build the original declarations, native observations and registered owners for both sources."""
    media = tmp_path / "mediadive"
    sources = [("1977", "0000761", "5083"), ("2024", "0000760", "5294")]
    raw = {
        solution: {"recipe": [{"compound_id": int(identifier), "recipe_order": 1}]}
        for identifier, _, solution in sources
    }
    provider = tmp_path / "solutions.json"
    provider.write_bytes(canonical_json(raw))
    nodes, edges = [], []
    for identifier, _, solution in sources:
        source = "mediadive.ingredient:" + identifier
        nodes.append({"id": source, "name": "provider " + identifier, "category": "biolink:ChemicalEntity"})
        edges.append(
            dict(
                subject="mediadive.solution:" + solution,
                object=source,
                predicate="biolink:has_part",
                relation="BFO:0000051",
                primary_knowledge_source="infores:mediadive",
                source_assertion_id=f"mediadive.solution:{solution}#recipe/1",
                source_record=canonical_json(raw[solution]["recipe"][0]).decode(),
            )
        )
    write_graph(media / "nodes.tsv", nodes, nodes=True)
    write_graph(media / "edges.tsv", edges, nodes=False)
    rows, owners = [], {}
    for pos, ((_, suffix, solution), node, edge) in enumerate(
        zip(
            sources,
            read_graph(media / "nodes.tsv", nodes=True),
            read_graph(media / "edges.tsv", nodes=False),
            strict=True,
        ),
        1,
    ):
        source, owner = node["id"], "MIM.ingredient:" + suffix
        owners[owner] = {"ingredient_record_kind": "registry_owner"}
        original = {"source_id": source, "ordinary_node_row": str(pos), "complete_physical_node_json": json.dumps(node)}
        occurrence = dict(
            source_id=source,
            ordinary_edge_row=str(pos),
            ordinary_edge_json=json.dumps(edge),
            ordinary_edge_file_sha256=hashlib.sha256((media / "edges.tsv").read_bytes()).hexdigest(),
            original_assertion=edge["source_assertion_id"],
            source_record_json=edge["source_record"],
            original_provider_file=provider.name,
            original_provider_sha256=hashlib.sha256(provider.read_bytes()).hexdigest(),
            original_provider_pointer=f"/{solution}/recipe/0",
            provider_record_sha256=hashlib.sha256(edge["source_record"].encode()).hexdigest(),
        )
        decision = dict(
            binding={"object_id": "MIM:" + suffix},
            disposition="SUPPORTED",
            payload=dict(source_id=source, source_row=original, occurrences=[dict(position=pos, row=occurrence)]),
        )
        rows.extend(
            [
                native_row("source_decision", decision),
                native_row(
                    "source_identity",
                    {},
                    subject=source,
                    object=owner,
                    predicate="skos:exactMatch",
                    relation="skos:exactMatch",
                ),
            ]
        )
    rows.append(native_row("external_mapping", {}, subject="MIM.ingredient:0000761", object="CHEBI:1"))
    candidate = SimpleNamespace(
        root=tmp_path,
        selection={"contract": REGISTERED_OWNER_CONTRACT, "source_output": {"manifest_sha256": NATIVE_MANIFEST}},
        graph_rows=lambda: ([], rows),
    )
    return candidate, media, owners, rows


def test_only_two_native_source_edges_and_complete_decisions_survive(corpus):
    """No external projection or alternative provider ID can enter this review."""
    candidate, media, owners, rows = corpus
    claims, evidence = source_assertions(candidate)
    assert list(claims.values()) == [rows[1], rows[3]]
    assert list(evidence.values()) == [rows[0], rows[2]]
    verify_coordinates(media, candidate, claims, evidence, owners, SourceAdmission())


@pytest.mark.parametrize("fault", ["manifest", "extra_source", "withheld", "duplicate", "wrong_rel", "missing"])
def test_scope_requires_one_to_one_reviewed_source_claims(corpus, fault):
    """An arbitrary or incomplete native selection cannot become the two-case supplement."""
    candidate, _, _, rows = corpus
    if fault == "manifest":
        candidate.selection["source_output"]["manifest_sha256"] = "0" * 64
    elif fault == "extra_source":
        rows[1]["subject"] = "mediadive.ingredient:1315"
    elif fault == "withheld":
        envelope = json.loads(rows[0][ASSERTION_JSON])
        envelope["payload"]["disposition"] = "WITHHOLD"
        rows[0][ASSERTION_JSON] = canonical_json(envelope).decode()
    elif fault == "duplicate":
        rows.append(rows[1])
    elif fault == "wrong_rel":
        rows[1]["predicate"] = "skos:broadMatch"
    else:
        del rows[3]
    with pytest.raises(ValueError):
        source_assertions(candidate)


@pytest.mark.parametrize(
    "fault", ["owner", "observation", "node_position", "node_field", "provider", "provider_pointer"]
)
def test_independent_original_coordinates_and_owner_are_required(corpus, fault):
    """Original pointer, field, file and registry checks survive plausible-looking replacement IDs."""
    candidate, media, owners, rows = corpus
    if fault == "owner":
        owners.clear()
    elif fault == "observation":
        path = media / "edges.tsv"
        path.write_text(path.read_text().replace("recipe/1", "recipe/2"))
    elif fault == "node_field":
        path = media / "nodes.tsv"
        path.write_text(path.read_text().replace("provider 1977", "another material"))
    elif fault == "provider":
        (candidate.root / "solutions.json").write_bytes(b"{}")
    else:
        envelope = json.loads(rows[0][ASSERTION_JSON])
        payload = envelope["payload"]["payload"]
        if fault == "node_position":
            payload["source_row"]["ordinary_node_row"] = "2"
        else:
            payload["occurrences"][0]["row"]["original_provider_pointer"] = "/5294/recipe/0"
        rows[0][ASSERTION_JSON] = canonical_json(envelope).decode()
    with pytest.raises(ValueError):
        verify_coordinates(media, candidate, *source_assertions(candidate), owners, SourceAdmission())


def test_separate_kgx_profile_preserves_source_rows_and_rechecks_archive(tmp_path, monkeypatch, corpus):
    """The actual KGX writer and archive reader must preserve the two evidence-bearing edges and all input rows."""
    from kg_microbe.merge_utils.merge_kg import merge

    candidate, original, owners, _ = corpus
    directory = tmp_path / "transformed/mim_registry"
    media = directory.parent / "mediadive"
    media.parent.mkdir()
    original.rename(media)
    source_nodes = list(read_graph(media / "nodes.tsv", nodes=True))
    source_nodes.extend(
        {"id": item, "category": "biolink:NamedThing", "name": item}
        for item in ("mediadive.solution:5083", "mediadive.solution:5294")
    )
    write_graph(media / "nodes.tsv", source_nodes, nodes=True)
    declarations = [
        {"id": item, "name": item, "category": "biolink:NamedThing"} for item in (*owners.keys(), "CHEBI:1")
    ]
    write_graph(directory / "nodes.tsv", declarations, nodes=True)
    write_graph(
        directory / "edges.tsv",
        [
            dict(
                subject=next(iter(owners)),
                predicate="skos:exactMatch",
                object="CHEBI:1",
                relation="skos:exactMatch",
                primary_knowledge_source="infores:mediaingredientmech",
            )
        ],
        nodes=False,
    )
    roles = {"material_scope_supported": {"sha256": SUPPORTED}, "material_scope_unified": {"sha256": UNIFIED}}
    report = {"producer_code": {"directory": "/fixture/mediadive"}, "members": {}, "consumed_inputs": roles}
    (media / "source_finalization.json").write_text(json.dumps(report))
    (media / "source_fingerprint.json").write_text("{}")
    candidate.source_output = tmp_path / "native-source"
    candidate.source_output.mkdir()
    build = SimpleNamespace(inputs={}, graph=SimpleNamespace(nodes=owners), receipt={})
    (candidate.source_output / "external-manifest.json").write_text("manifest.json")
    build.inputs["registry_manifest"] = {"sha256": hashlib.sha256(b"manifest.json").hexdigest()}
    for name in (
        "ingredient_mappings.sssom.tsv",
        "withheld_mappings.sssom.tsv",
        "mapping-dispositions.tsv",
    ):
        (candidate.source_output / ("external-" + name)).write_text(name)
        build.inputs["registry_release/" + name] = {"sha256": hashlib.sha256(name.encode()).hexdigest()}
    # The mixed fixture pins its own tiny supported member. This test exercises
    # KGX; the production reader still requires the current official byte hash.
    tiny_pin = build.inputs["registry_release/ingredient_mappings.sssom.tsv"]["sha256"]
    monkeypatch.setattr("kg_microbe.transform_utils.mim_registry.overlay.SUPPORTED", tiny_pin)
    report["consumed_inputs"]["material_scope_supported"]["sha256"] = tiny_pin
    (media / "source_finalization.json").write_text(json.dumps(report))
    schema = Path(__file__).parent / "resources/merge_offline_context/biolink-model.yaml"
    monkeypatch.setenv("KG_MICROBE_BIOLINK_MODEL", str(schema))
    config = yaml.safe_load(
        (Path(__file__).parents[1] / "config/merge.mim-registry-source-supplement.yaml").read_text()
    )
    config["configuration"][OPTION]["directory"] = str(tmp_path / "candidate")
    config["configuration"]["output_directory"] = str(tmp_path / ReviewedSourceSupplement.output_name)
    files = [path / filename for path in (directory, media) for filename in ("nodes.tsv", "edges.tsv")]
    for index, options in enumerate(config["merged_graph"]["source"].values()):
        options["input"]["filename"] = [str(path) for path in files[2 * index : 2 * index + 2]]
    with monkeypatch.context() as select:
        calls = []

        def native_reload(path, *, manifest_sha256):
            """Record each pinned native replay at merge admission and archive verification."""
            calls.append((path, manifest_sha256))
            return candidate

        select.setattr(
            "kg_microbe.merge_utils.reviewed_mim_source_supplement.StableSourceCandidate.reload", native_reload
        )
        output = tmp_path / ReviewedSourceSupplement.output_name
        report = ReviewedSourceSupplement(config, SourceAdmission(), files, output, directory, build)
        assert report.receipt["source_supplement"]["total_edges"] == 5
        del config["merged_graph"]["destination"]["reviewed_source_supplement"]["compression"]
        stage = tmp_path / "staged.yaml"
        stage.write_text(yaml.safe_dump(config, sort_keys=False))
        report.stage(stage)
        with patch("kgx.cli.cli_utils.Pool", ThreadPool):
            merge(str(stage), processes=1)
        report.verify_loose(output)
        (output / "manifest.json").write_text(
            json.dumps(
                {
                    "provenance": {
                        "mim_registry": report.receipt,
                        "source_finalization": {"required": True, "diagnostic_opt_out": False},
                    }
                }
            )
        )
        name = report.archive_name
        with tarfile.open(output / (name + ".tar.gz"), "w:gz") as archive:
            for member in (name + "_nodes.tsv", name + "_edges.tsv", "manifest.json"):
                archive.add(output / member, arcname=member)
        report.verify_archive(output)
        assert calls == [(tmp_path / "candidate", PACKAGE_MANIFEST)] * 2
