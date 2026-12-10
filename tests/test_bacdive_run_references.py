"""Record-local citations survive keyword/enzyme processing in the actual run path (#1173)."""

import csv
import gzip
import json
from pathlib import Path

import pytest
import yaml

from kg_microbe.transform_utils.bacdive import bacdive as module
from kg_microbe.transform_utils.bacdive.bacdive import BacDiveTransform
from kg_microbe.transform_utils.constants import ORIGINAL_OBJECT_COLUMN, PUBLICATIONS_COLUMN
from kg_microbe.transform_utils.transform import Transform
from kg_microbe.utils.mapping_file_utils import MetpoTreeNode
from kg_microbe.utils.source_finalization import graph_rows

FIXTURE = Path(__file__).parent / "resources/bacdive_publications/run_records.json"


@pytest.mark.parametrize("reverse_references", [False, True], ids=["original-order", "reverse-order"])
def test_gram_reference_provenance_in_native_edges(tmp_path, monkeypatch, reverse_references):
    """Each signed assertion keeps its own source keys, including catalogue-only and unresolved pointers."""
    monkeypatch.setenv("KG_MICROBE_METPO_TEMPLATE_DIR", str(FIXTURE.parent.parent / "bacdive_phenotype_context"))
    record = {
        "General": {"BacDive-ID": 9},
        "Morphology": {
            "cell morphology": [
                {"@ref": [10, "0" * 5000 + "10", 11, False, "other"], "gram stain": "positive"},
                {"@ref": "12", "gram stain": "positive"},
                {"@ref": [13, 15, 16], "gram stain": "negative"},
                {"@ref": 14, "cell shape": "rod-shaped"},
            ]
        },
        "Reference": [
            {"@id": "010", "doi/url": "10.1234/positive"},
            {"@id": 10, "doi/url": "doi:10.1234/POSITIVE"},
            {"@id": 11, "doi/url": "https://example.org/catalogue"},
            {"@id": 12, "doi/url": "10.1234/other-positive"},
            {"@id": 13, "doi/url": "10.1234/conflict-a"},
            {"@id": " 013 ", "doi/url": "10.1234/conflict-b"},
            {"@id": 14, "doi/url": "10.1234/shape"},
            {"@id": 16, "doi/url": "10.1234/ambiguous-owner"},
            {"@id": " 016 ", "doi/url": "https://example.org/other-catalogue"},
        ],
        "External links": {"literature": {"doi": "10.1234/general-bibliography"}},
    }
    if reverse_references:
        record["Reference"].reverse()
    uncited = {"General": {"BacDive-ID": 8}, "Morphology": {"cell morphology": {"gram stain": "negative"}}}
    edge_rows, _ = _run_fixture(tmp_path, monkeypatch, [record, uncited], native_context=True)
    gram = [row for row in edge_rows if row["object"] in {"METPO:1000698", "METPO:1000699"}]
    assert len(gram) == 3
    by_key = {(row["subject"], row["object"]): row for row in gram}
    positive = by_key[("kgmicrobe.strain:bacdive_9", "METPO:1000698")]
    negative = by_key[("kgmicrobe.strain:bacdive_9", "METPO:1000699")]
    record_url = "https://bacdive.dsmz.de/strain/9"
    assert json.loads(positive[module.GRAM_REFERENCE_IDS]) == ["10", "11", "12"]
    assert set(positive[PUBLICATIONS_COLUMN].split("|")) == {
        record_url,
        "doi:10.1234/positive",
        "doi:10.1234/other-positive",
    }
    assert json.loads(negative[module.GRAM_REFERENCE_IDS]) == ["13", "15", "16"]
    assert negative[PUBLICATIONS_COLUMN] == record_url
    empty = by_key[("kgmicrobe.strain:bacdive_8", "METPO:1000699")]
    assert empty[module.GRAM_REFERENCE_IDS] == ""
    assert empty[PUBLICATIONS_COLUMN] == "https://bacdive.dsmz.de/strain/8"
    for row in edge_rows:
        if row not in gram:
            assert not row[module.GRAM_REFERENCE_IDS]


def _run_fixture(tmp_path, monkeypatch, records, native_context=False):
    """Run the producer itself with tiny local mappings and no external ontology or assay setup."""
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "bacdive_strains.json").write_text(json.dumps(records))
    native_mesh = FIXTURE.parent.parent / "bacdive_clinical_mesh/mesh2026-clinical-excerpt.nt"
    (raw / "mesh2026.nt.gz").write_bytes(gzip.compress(native_mesh.read_bytes(), mtime=0))
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (scratch / module.BACDIVE_MAPPING_FILE).write_text("EC_ID\tCHEBI_ID\tsubstrate\n")
    custom = tmp_path / "custom.yaml"
    fixture_mappings = FIXTURE.parent / "fixture_custom_curies.yaml"
    custom.write_bytes(b"{}\n" if native_context else fixture_mappings.read_bytes())
    monkeypatch.setattr(module, "BACDIVE_TMP_DIR", scratch)
    monkeypatch.setattr(module, "CUSTOM_CURIES_YAML_FILE", custom)
    monkeypatch.setattr(module, "METABOLITE_MAP", {})
    # This fixture contains no NCBITaxon assertions. Only adapter preflight is
    # replaced; run(), keyword/phenotype processing, emitters and TSV writers run.
    monkeypatch.setattr(module, "resolve_adapter", lambda adapter: adapter)
    transform = BacDiveTransform.__new__(BacDiveTransform)
    Transform.__init__(transform, "bacdive", raw, tmp_path / "transformed")
    transform.edge_header.extend(["value", "unit", PUBLICATIONS_COLUMN, ORIGINAL_OBJECT_COLUMN])
    transform.ncbi_impl = object()
    transform.knowledge_source = "infores:bacdive"
    transform.chemical_loader = None
    transform.chebi_categories = {}
    transform.assay_kit_mappings = {}
    transform.pathogenicity_mappings = {}
    transform._ncbitaxon_ancestry_failures = set()
    transform._lpsn_stats = {"matched": 0, "unmatched": 0, "ambiguous": 0}
    # Keep synthetic preview context consistent with a literal source input;
    # declaration evidence must not certify a mutable test-only keyword cache.
    transform.bacdive_metpo_mappings = {
        key: {"curie": row["curie"], "label": row["name"]}
        for key, row in yaml.safe_load(fixture_mappings.read_text())["fixture"].items()
    }
    parent = MetpoTreeNode(
        "METPO:1000000", "fixture parent", bacdive_json_paths=["Physiology and metabolism.oxygen tolerance"]
    )
    child = MetpoTreeNode("METPO:1000002", "fixture phenotype")
    parent.add_child(child)
    transform.bacdive_metpo_tree = {parent.iri: parent, child.iri: child}
    transform.phenotype_routing = [{"metpo_parent_id": "METPO:1000000"}]
    if native_context:
        transform.bacdive_metpo_mappings = module.load_metpo_mappings("bacdive keyword synonym")
        transform.bacdive_metpo_tree = module._build_metpo_tree()
        transform.phenotype_routing = transform._load_phenotype_routing(
            Path(__file__).resolve().parents[1] / "mappings/bacdive_phenotype_routing.tsv"
        )
        transform.metpo_iri_to_mapping = transform._build_metpo_iri_index()
    transform.metpo_enzyme_mappings = {"+": {"curie": "METPO:2000300"}}
    transform.metpo_metabolite_utilization_mappings = {
        "carbon source": {"+": {"curie": "METPO:2000006"}, "-": {"curie": "METPO:2000031"}}
    }
    transform.run(show_status=False)
    # run() writes the native CSV-quoted TSV; the CLI's separate finalize() step writes literal KGX.
    return list(graph_rows(transform.output_edge_file, quoting=csv.QUOTE_MINIMAL)), list(
        graph_rows(transform.output_node_file)
    )


@pytest.mark.parametrize("keyword", [False, True], ids=["no-keywords", "matched-keyword"])
@pytest.mark.parametrize("enzyme", ["dict", "list", "skipped", "absent"])
@pytest.mark.parametrize("old_input_shape", [False, True], ids=["list-records", "dict-records"])
def test_run_preserves_record_and_item_references(tmp_path, monkeypatch, keyword, enzyme, old_input_shape):
    """Active/skipped enzymes and keyword dictionaries cannot replace the record or its DOI index."""
    records = json.loads(FIXTURE.read_text())
    for record in records:
        if not keyword:
            record["General"].pop("keywords")
        physiology = record["Physiology and metabolism"]
        if enzyme == "list":
            physiology["enzymes"] = [physiology["enzymes"]]
        elif enzyme == "skipped":
            # Missing EC causes a continue only AFTER the old scalar assignment.
            physiology["enzymes"] = {"activity": "+", "value": None}
        elif enzyme == "absent":
            physiology.pop("enzymes")
    input_records = {str(i): record for i, record in enumerate(records)} if old_input_shape else records
    edges, nodes = _run_fixture(tmp_path, monkeypatch, input_records)

    observed = {
        (row["subject"], row["predicate"], row["object"], frozenset(row[PUBLICATIONS_COLUMN].split("|")))
        for row in edges
        if row["predicate"] in {"METPO:2000006", "METPO:2000031"}
    }
    first = "https://bacdive.dsmz.de/strain/1"
    second = "https://bacdive.dsmz.de/strain/2"
    third = "https://bacdive.dsmz.de/strain/3"
    assert observed == {
        ("kgmicrobe.strain:bacdive_1", "METPO:2000006", "CHEBI:17234", frozenset([first, "doi:10.1234/positive"])),
        ("kgmicrobe.strain:bacdive_1", "METPO:2000031", "CHEBI:17234", frozenset([first, "doi:10.1234/negative"])),
        (
            "kgmicrobe.strain:bacdive_1",
            "METPO:2000006",
            "CHEBI:17234",
            frozenset([first, "doi:10.1234/positive-second"]),
        ),
        ("kgmicrobe.strain:bacdive_1", "METPO:2000006", "CHEBI:17234", frozenset([first])),
        ("kgmicrobe.strain:bacdive_1", "METPO:2000031", "CHEBI:15377", frozenset([first])),
        (
            "kgmicrobe.strain:bacdive_2",
            "METPO:2000006",
            "CHEBI:17234",
            frozenset([second, "doi:10.1234/second-record"]),
        ),
        ("kgmicrobe.strain:bacdive_3", "METPO:2000031", "CHEBI:17234", frozenset([third])),
    }
    assert len(observed) == 7
    assert len(edges) == 10 + (3 if keyword else 0) + (3 if enzyme in {"dict", "list"} else 0)
    for row in edges:
        assert row["primary_knowledge_source"] == "infores:bacdive"
        assert row["knowledge_level"] == "observation"
        assert row["agent_type"] == "manual_agent"
        if row["predicate"] not in {"METPO:2000006", "METPO:2000031"}:
            assert row[PUBLICATIONS_COLUMN] == f"https://bacdive.dsmz.de/strain/{row['subject'].rsplit('_', 1)[1]}"
    # Phenotype routing occurs after both shadowing paths and also needs the record.
    assert {row["subject"] for row in edges if row["object"] == "METPO:1000002"} == {
        f"kgmicrobe.strain:bacdive_{number}" for number in (1, 2, 3)
    }
    enzyme_nodes = [row for row in nodes if row["id"] == "EC:1.1.1.1"]
    assert [row["name"] for row in enzyme_nodes] == (["fixture enzyme"] if enzyme in {"dict", "list"} else [])


@pytest.mark.parametrize("motility", ["yes", "no", None])
@pytest.mark.parametrize("sporulation", ["yes", "no", None])
@pytest.mark.parametrize("list_fields", [False, True], ids=["dict-fields", "list-fields"])
def test_run_keeps_native_phenotype_contexts_separate(tmp_path, monkeypatch, motility, sporulation, list_fields):
    """Run all eight routes through native mappings, including opposing/absent yes/no fields."""
    monkeypatch.setenv("KG_MICROBE_METPO_TEMPLATE_DIR", str(FIXTURE.parent.parent / "bacdive_phenotype_context"))
    record = json.loads(FIXTURE.read_text())[0]
    # Unscoped yes/no tags provide no trait context. A genuine shared keyword
    # still resolves, even though General.keywords lives under sporulation.
    record["General"]["keywords"] = ["aerobe", "yes", "no"]
    physiology = {
        "oxygen tolerance": {"oxygen tolerance": "aerobe"},
        "nutrition type": {"type": "autotroph"},
        "halophily": {"halophily level": "halophilic"},
    }
    if sporulation is not None:
        physiology["spore formation"] = {"spore formation": sporulation}
    record["Physiology and metabolism"] = physiology
    cell = {"cell shape": "rod-shaped", "gram stain": "positive"}
    if motility is not None:
        cell["motility"] = motility
    record["Morphology"] = {"cell morphology": cell}
    record["Safety information"] = {"risk assessment": {"biosafety level": "1"}}
    if list_fields:
        for section in (physiology, record["Morphology"], record["Safety information"]):
            for key, value in section.items():
                section[key] = [value]

    edges, nodes = _run_fixture(tmp_path, monkeypatch, [record], native_context=True)
    expected = {
        ("biolink:has_phenotype", curie)
        for curie in ("METPO:1000602", "METPO:1000632", "METPO:1000620", "METPO:1000681", "METPO:1000698")
    }
    expected.add(("biolink:has_attribute", "METPO:1001102"))
    if motility is not None:
        expected.add(("biolink:has_phenotype", {"yes": "METPO:1000702", "no": "METPO:1000703"}[motility]))
    if sporulation is not None:
        expected.add(("biolink:has_phenotype", {"yes": "METPO:1000871", "no": "METPO:1000872"}[sporulation]))
    assert {(row["predicate"], row["object"]) for row in edges} == expected
    assert all(row["subject"] == "kgmicrobe.strain:bacdive_1" for row in edges)
    assert all(row["primary_knowledge_source"] == "infores:bacdive" for row in edges)
    assert all(row[PUBLICATIONS_COLUMN] == "https://bacdive.dsmz.de/strain/1" for row in edges)
    phenotype_nodes = [row for row in nodes if row["id"].startswith("METPO:")]
    assert {row["id"] for row in phenotype_nodes} == {curie for _, curie in expected}
    assert all(row["category"] == "biolink:PhenotypicQuality" for row in phenotype_nodes)


def test_run_preserves_observed_spore_keyword_and_conflict(tmp_path, monkeypatch):
    """Exact raw projections retain the independent positive and opposing structured claim."""
    monkeypatch.setenv("KG_MICROBE_METPO_TEMPLATE_DIR", str(FIXTURE.parent.parent / "bacdive_phenotype_context"))
    records = json.loads((FIXTURE.parent.parent / "bacdive_spore_keyword/records.json").read_text())
    edges, nodes = _run_fixture(tmp_path, monkeypatch, records, native_context=True)
    sporulation = [row for row in edges if row["object"] in {"METPO:1000871", "METPO:1000872"}]
    assert {(row["subject"], row["object"]) for row in sporulation} == {
        ("kgmicrobe.strain:bacdive_164622", "METPO:1000871"),
        ("kgmicrobe.strain:bacdive_164622", "METPO:1000872"),
        ("kgmicrobe.strain:bacdive_654", "METPO:1000871"),
    }
    assert len(sporulation) == 3
    for row in sporulation:
        assert row["predicate"] == "biolink:has_phenotype"
        assert row["relation"] == module.HAS_PHENOTYPE
        assert row["primary_knowledge_source"] == "infores:bacdive"
        assert row["knowledge_level"] == "observation"
        assert row["agent_type"] == "manual_agent"
        assert row[PUBLICATIONS_COLUMN] == f"https://bacdive.dsmz.de/strain/{row['subject'].rsplit('_', 1)[1]}"
        assert row["value"] == row["unit"] == row[ORIGINAL_OBJECT_COLUMN] == ""
    assert {row["id"] for row in nodes if row["id"] in {"METPO:1000871", "METPO:1000872"}} == {
        "METPO:1000871",
        "METPO:1000872",
    }


@pytest.mark.parametrize("motility", ["yes", "no", None])
@pytest.mark.parametrize("sporulation", ["yes", "no", None])
@pytest.mark.parametrize("keyword_shape", ["scalar", "list", "repeated"])
def test_run_spore_keyword_is_independent_of_motility(tmp_path, monkeypatch, motility, sporulation, keyword_shape):
    """The keyword supports only positive sporulation, independently of both structured fields."""
    monkeypatch.setenv("KG_MICROBE_METPO_TEMPLATE_DIR", str(FIXTURE.parent.parent / "bacdive_phenotype_context"))
    keyword = "spore-forming"
    keywords = keyword if keyword_shape == "scalar" else [keyword] * (2 if keyword_shape == "repeated" else 1)
    record = {"General": {"BacDive-ID": 654, "keywords": keywords}}
    if motility is not None:
        record["Morphology"] = {"cell morphology": {"motility": motility}}
    if sporulation is not None:
        record["Physiology and metabolism"] = {"spore formation": {"spore formation": sporulation}}
    edges, _ = _run_fixture(tmp_path, monkeypatch, [record], native_context=True)
    expected = {"METPO:1000871"}
    if sporulation == "no":
        expected.add("METPO:1000872")
    if motility is not None:
        expected.add({"yes": "METPO:1000702", "no": "METPO:1000703"}[motility])
    assert {row["object"] for row in edges} == expected
    assert len(edges) == len(expected)
    assert all(row["subject"] == "kgmicrobe.strain:bacdive_654" for row in edges)
    assert all(row["predicate"] == "biolink:has_phenotype" for row in edges)
    assert all(row[PUBLICATIONS_COLUMN] == "https://bacdive.dsmz.de/strain/654" for row in edges)


@pytest.mark.parametrize(
    "keyword", ["yes", "no", "non-spore-forming", "spore-shaped", "Spore-forming", "spore forming"]
)
@pytest.mark.parametrize("as_list", [False, True])
def test_run_does_not_generalize_positive_spore_keyword(tmp_path, monkeypatch, keyword, as_list):
    """The whole producer must not turn a naked value, negative or shape into positive sporulation."""
    monkeypatch.setenv("KG_MICROBE_METPO_TEMPLATE_DIR", str(FIXTURE.parent.parent / "bacdive_phenotype_context"))
    record = {"General": {"BacDive-ID": 654, "keywords": [keyword] if as_list else keyword}}
    edges, _ = _run_fixture(tmp_path, monkeypatch, [record], native_context=True)
    assert not any(row["object"] in {"METPO:1000871", "METPO:1000872"} for row in edges)
