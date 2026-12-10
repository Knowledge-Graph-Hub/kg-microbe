"""Production merge parsers must derive their real prefix context from pinned local inputs."""

import csv
import multiprocessing
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import pytest
import requests
import yaml

from kg_microbe.merge_utils.kgx_source import parse_source

FIXTURES = Path(__file__).parent / "resources/relation_aware_merge"


def _real_mim_uris():
    """Read the actual KGX converter and active cache inside its running parent or parser."""
    from kgx.utils.kgx_utils import contract, expand

    identifier = "MIM.ingredient:0002870"
    permanent = "https://culturebotai.github.io/MediaIngredientMech/ingredient/MIM_0002870"
    return expand(identifier), contract(permanent), expand("MIM:0002870")


def _probe_mim_worker(key, reviewed_mediadive=False):
    """Exercise the production worker context with KGX's URI converter at the parser boundary."""
    from kg_microbe.merge_utils import kgx_source

    previous = kgx_source._kgx_parse_source
    try:
        kgx_source._kgx_parse_source = lambda *args, **kwargs: _real_mim_uris()
        return kgx_source.parse_source(key, {}, None, reviewed_mediadive=reviewed_mediadive)
    finally:
        kgx_source._kgx_parse_source = previous


def test_qualified_mediadive_selects_permanent_context_for_other_workers(monkeypatch):
    """Exercise actual KGX URI resolution in the qualified parent and a different source's spawned worker."""
    from kg_microbe.merge_utils.kgx_source import PermanentIngredientTsvSource
    from kg_microbe.merge_utils.local_context import local_prefix_context, permanent_mim_scope

    monkeypatch.setattr(requests.sessions.Session, "request", _reject_http)
    selected = ["mediadive", "bacdive"]
    assert not permanent_mim_scope(selected)
    with local_prefix_context(stable_mim=permanent_mim_scope(selected, reviewed_mediadive=True)):
        resolved = _real_mim_uris()
    assert resolved == (
        "https://culturebotai.github.io/MediaIngredientMech/ingredient/MIM_0002870",
        "MIM.ingredient:0002870",
        "http://identifiers.org/mim/0002870",
    )
    with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
        assert pool.submit(_probe_mim_worker, "bacdive", True).result(timeout=60) == resolved
    with pytest.raises(ValueError, match="Filename-based"):
        permanent_mim_scope([*selected, "mim_ingredients"], reviewed_mediadive=True)
    PermanentIngredientTsvSource.check_endpoint("MIM:0002870")
    PermanentIngredientTsvSource.check_endpoint("MIM.ingredient:0002870")
    with pytest.raises(ValueError, match="seven-digit"):
        PermanentIngredientTsvSource.check_endpoint("MIM.ingredient:legacy_fallback.yaml")
    with pytest.raises(ValueError, match="Historical MIM filename"):
        PermanentIngredientTsvSource.check_endpoint(
            "https://github.com/CultureBotAI/MediaIngredientMech/blob/main/data/ingredients/mapped/0002870"
        )


@pytest.mark.parametrize("suffix", ["0000000", "Xanthine", "0000963"])
@pytest.mark.parametrize(
    "prefix", ["MIM.ingredient:", "https://culturebotai.github.io/MediaIngredientMech/ingredient/MIM_"]
)
def test_qualified_parser_validates_both_ingredient_spellings(tmp_path, prefix, suffix):
    """Exercise compact and expanded endpoints in the same reader as the qualified merge."""
    identifier = prefix + suffix
    path = tmp_path / "probe_nodes.tsv"
    path.write_text(f"id\tcategory\tname\n{identifier}\tbiolink:NamedThing\tIdentifier probe\n")
    source = {"input": {"format": "tsv", "filename": [str(path)]}}
    if suffix == "0000963":
        store = parse_source("other", source, str(tmp_path), reviewed_mediadive=True)
        assert list(store.graph.nodes(data=False)) == [identifier]
    else:
        with pytest.raises(ValueError, match="positive seven-digit"):
            parse_source("other", source, str(tmp_path), reviewed_mediadive=True)


def test_qualified_multi_source_kgx_merge_preserves_the_permanent_endpoint(tmp_path, monkeypatch):
    """Run the ordinary KGX merger and both source parsers under the qualified prefix."""
    from multiprocessing.pool import ThreadPool

    from kgx.cli import cli_utils

    from kg_microbe.merge_utils import merge_kg
    from tests.test_merge_canonical_serialization import _configuration

    config, output = _configuration(tmp_path, None)
    spec = yaml.safe_load(config.read_text())
    sources = spec["merged_graph"]["source"]
    sources["other"] = sources.pop("fixture")
    nodes = tmp_path / "stock_nodes.tsv"
    nodes.write_text("id\tcategory\tname\nMIM.ingredient:0000963\tbiolink:NamedThing\tReviewed stock\n")
    sources["mediadive"] = {"input": {"format": "tsv", "filename": [str(nodes)]}}
    config.write_text(yaml.safe_dump(spec))
    inner_merge = cli_utils.merge
    observed = []

    def check_context(*args, **kwargs):
        observed.append(_real_mim_uris())
        return inner_merge(*args, **kwargs)

    monkeypatch.setattr(cli_utils, "Pool", ThreadPool)
    monkeypatch.setattr(cli_utils, "merge", check_context)
    merge_kg.merge(str(config), processes=1, reviewed_mediadive=True)
    assert observed == [
        (
            "https://culturebotai.github.io/MediaIngredientMech/ingredient/MIM_0002870",
            "MIM.ingredient:0002870",
            "http://identifiers.org/mim/0002870",
        )
    ]
    with (output / "merged-kg_nodes.tsv").open() as stream:
        ids = {row["id"] for row in csv.DictReader(stream, delimiter="\t")}
    assert {"MIM.ingredient:0000963", "NCBITaxon:1"} <= ids


@pytest.mark.parametrize("name", ["mim_registry", "stable_mim_candidate"])
def test_permanent_mim_parent_and_spawned_worker_expand_native_uri(name, monkeypatch):
    """Assert actual numeric-ingredient and distinct biomedical resolution in the parent and a new worker."""
    from kg_microbe.merge_utils.local_context import local_prefix_context, permanent_mim_scope

    monkeypatch.setattr(requests.sessions.Session, "request", _reject_http)
    with local_prefix_context():
        ordinary = _real_mim_uris()
    assert (
        ordinary[0] == "https://github.com/CultureBotAI/MediaIngredientMech/blob/main/data/ingredients/mapped/0002870"
    )
    assert ordinary[2] == "http://identifiers.org/mim/0002870"
    with local_prefix_context(stable_mim=permanent_mim_scope([name])):
        current = _real_mim_uris()
    assert current == (
        "https://culturebotai.github.io/MediaIngredientMech/ingredient/MIM_0002870",
        "MIM.ingredient:0002870",
        ordinary[2],
    )
    with ProcessPoolExecutor(
        max_workers=1, mp_context=multiprocessing.get_context("spawn"), initializer=_worker_http_guard
    ) as pool:
        assert pool.submit(_probe_mim_worker, name).result(timeout=60) == current
    with local_prefix_context():
        assert _real_mim_uris() == ordinary
    with pytest.raises(ValueError, match="isolated KGX namespace"):
        permanent_mim_scope([name, "mim_ingredients"])
    with pytest.raises(ValueError, match="pinned namespace context"):
        parse_source(name, {"prefix_map": {"MIM": "wrong"}}, None)


@pytest.fixture(autouse=True)
def pinned_namespace_fixture(monkeypatch):
    """Keep tests immutable while exercising the real model's bundled default-map precedence."""
    schema = Path(__file__).parent / "resources/merge_offline_context/biolink-model.yaml"
    monkeypatch.setenv("KG_MICROBE_BIOLINK_MODEL", str(schema))


def _source():
    """Use immutable finalized scalar/evidence fixture rows, without changing production inputs."""
    return {
        "input": {
            "format": "tsv",
            "filename": [str(FIXTURES / "alpha_final_nodes.tsv"), str(FIXTURES / "alpha_final_edges.tsv")],
        }
    }


def _reject_http(*args, **kwargs):
    """Reject network calls instead of supplying a fake successful JSON-LD context."""
    raise AssertionError("No HTTP permitted in the production prefix-context regression")


def _worker_http_guard():
    """Block worker HTTP without injecting a prefix-map cache or replacing its reader."""
    requests.sessions.Session.request = _reject_http


def test_real_parser_loads_nonempty_pinned_context_without_http(tmp_path, monkeypatch):
    """The actual unmocked KGX PrefixManager must not fetch its packaged Biolink 2.2.5 URL."""
    from kgx.config import jsonld_context_map

    monkeypatch.delitem(jsonld_context_map, "biolink", raising=False)
    monkeypatch.setattr(requests.sessions.Session, "request", _reject_http)
    store = parse_source("alpha", _source(), str(tmp_path))
    assert store.graph.number_of_edges() == 3
    assert store.prefix_manager.prefix_map["biolink"] == "https://w3id.org/biolink/vocab/"
    assert store.prefix_manager.prefix_map["GO"] == "http://purl.obolibrary.org/obo/GO_"
    assert store.prefix_manager.prefix_map["CHEBI"] == "http://purl.obolibrary.org/obo/CHEBI_"
    assert store.prefix_manager.prefix_map["NCBITaxon"] == "http://purl.obolibrary.org/obo/NCBITaxon_"
    assert store.prefix_manager.prefix_map["rheav"] == "http://rdf.rhea-db.org/"
    assert "biolink" not in jsonld_context_map


def test_real_spawned_parser_needs_no_context_injection(tmp_path):
    """A fresh spawned worker initializes the pinned context through production code alone."""
    with ProcessPoolExecutor(
        max_workers=1,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_worker_http_guard,
    ) as pool:
        store = pool.submit(parse_source, "alpha", _source(), str(tmp_path)).result(timeout=60)
    assert store.graph.number_of_edges() == 3
    assert store.prefix_manager.prefix_map["GO"] == "http://purl.obolibrary.org/obo/GO_"
    assert store.prefix_manager.prefix_map["biolink"] == "https://w3id.org/biolink/vocab/"
    assert store.prefix_manager.prefix_map["rheav"] == "http://rdf.rhea-db.org/"


@pytest.mark.parametrize("existing_uri", ["http://rdf.rhea-db.org/", "https://conflicting.invalid/rhea/"])
def test_native_rhea_namespace_never_overrides_pinned_prefix(tmp_path, monkeypatch, existing_uri):
    """An identical native namespace is allowed; conflicting pinned declarations fail before cache mutation."""
    from kgx.config import jsonld_context_map

    from kg_microbe.merge_utils.local_context import local_prefix_context

    schema = Path(__file__).parent / "resources/merge_offline_context/biolink-model.yaml"
    model = yaml.safe_load(schema.read_text(encoding="utf-8"))
    model["prefixes"]["rheav"] = existing_uri
    selected = tmp_path / "biolink-model.yaml"
    selected.write_text(yaml.safe_dump(model), encoding="utf-8")
    monkeypatch.setenv("KG_MICROBE_BIOLINK_MODEL", str(selected))
    monkeypatch.setattr(requests.sessions.Session, "request", _reject_http)
    previous = {"biolink": "https://previous-context.invalid/"}
    monkeypatch.setitem(jsonld_context_map, "biolink", previous)
    if existing_uri == "http://rdf.rhea-db.org/":
        with local_prefix_context():
            assert jsonld_context_map["biolink"]["rheav"] == existing_uri
            assert jsonld_context_map["biolink"]["biolink"] == "https://w3id.org/biolink/vocab/"
    else:
        with pytest.raises(ValueError, match="Conflicting native namespace: rheav"):
            with local_prefix_context():
                pytest.fail("Conflicting native namespaces must not enter the merge context")
    assert jsonld_context_map["biolink"] is previous


def test_native_rhea_rows_parse_without_predicate_rewriting(tmp_path, monkeypatch):
    """Native family and chemical-route predicates pass representation checks without becoming Biolink claims."""
    from kg_microbe.utils.graph_canonicalization import compact_identifier

    fixture = Path(__file__).parent / "resources/merge_offline_context"
    source = {
        "input": {
            "format": "tsv",
            "filename": [str(fixture / "rheav_nodes.tsv"), str(fixture / "rheav_edges.tsv")],
        }
    }
    monkeypatch.setattr(requests.sessions.Session, "request", _reject_http)
    store = parse_source("rhea-native", source, str(tmp_path))
    with (fixture / "rheav_edges.tsv").open(encoding="utf-8", newline="") as stream:
        expected = list(csv.DictReader(stream, delimiter="\t"))
    actual = [row for _, _, row in store.graph.edges(data=True)]
    fields = tuple(expected[0])
    assert sorted(tuple(row[field] for field in fields) for row in actual) == sorted(
        tuple(row[field] for field in fields) for row in expected
    )
    assert "RHEA:12345" in store.graph.nodes()
    assert "rheav:12345" not in store.graph.nodes()
    assert compact_identifier("RHEA:12345") == "RHEA:12345"
    assert store.prefix_manager.prefix_map["rheav"] == "http://rdf.rhea-db.org/"
    for suffix in (
        "directionalReaction",
        "bidirectionalReaction",
        "reactivePart",
        "underlyingChebi",
        "chebi",
        "Compound_123",
        "ReactivePart_123",
    ):
        assert compact_identifier(f"http://rdf.rhea-db.org/{suffix}") == f"rheav:{suffix}"


@pytest.mark.parametrize("fail_worker", [False, True])
def test_nested_thread_scope_restores_only_after_parent_finishes(monkeypatch, fail_worker):
    """A parent merge context cannot deadlock its thread workers or restore their cache too early."""
    from kgx.config import jsonld_context_map

    from kg_microbe.merge_utils.local_context import local_prefix_context

    previous = {"biolink": "https://previous-context.invalid/"}
    unrelated = {"unrelated": "https://unrelated.invalid/"}
    monkeypatch.setitem(jsonld_context_map, "biolink", previous)
    monkeypatch.setitem(jsonld_context_map, "unrelated-review-context", unrelated)
    monkeypatch.setattr(requests.sessions.Session, "request", _reject_http)

    def worker():
        """Enter the production nested context in a different thread, optionally unwinding with error."""
        with local_prefix_context():
            assert jsonld_context_map["biolink"]["GO"] == "http://purl.obolibrary.org/obo/GO_"
            if fail_worker:
                raise RuntimeError("fixture worker failed")

    with local_prefix_context():
        active = jsonld_context_map["biolink"]
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(worker)
            if fail_worker:
                with pytest.raises(RuntimeError, match="fixture worker failed"):
                    future.result(timeout=10)
            else:
                future.result(timeout=10)
        assert jsonld_context_map["biolink"] is active
        assert active is not previous
        assert jsonld_context_map["unrelated-review-context"] is unrelated
    assert jsonld_context_map["biolink"] is previous
    assert jsonld_context_map["unrelated-review-context"] is unrelated


def test_conflicting_nested_context_does_not_modify_active_or_prior_cache(monkeypatch):
    """A different namespace selection fails without corrupting an already active merge scope."""
    from kgx.config import jsonld_context_map

    from kg_microbe.merge_utils import local_context

    previous = {"biolink": "https://previous-context.invalid/"}
    monkeypatch.setitem(jsonld_context_map, "biolink", previous)
    with local_context.local_prefix_context():
        active = jsonld_context_map["biolink"]
        conflicting = {**active, "biolink": "https://conflicting-context.invalid/"}
        monkeypatch.setattr(local_context, "_pinned_prefix_map", lambda: conflicting)
        with pytest.raises(ValueError, match="different pinned namespaces"):
            with local_context.local_prefix_context():
                pytest.fail("A conflicting context must not be entered")
        assert jsonld_context_map["biolink"] is active
    assert jsonld_context_map["biolink"] is previous


@pytest.mark.parametrize("entrypoint", ["parent", "worker"])
def test_missing_local_schema_fails_without_cache_or_adapter_mutation(tmp_path, monkeypatch, entrypoint):
    """Missing pinned inputs abort before KGX work, never fall back to a remote context."""
    from kgx import transformer as transformer_module
    from kgx.cli import cli_utils
    from kgx.config import jsonld_context_map

    from kg_microbe.merge_utils import kgx_source, merge_kg

    previous = {"biolink": "https://previous-context.invalid/"}
    monkeypatch.setitem(jsonld_context_map, "biolink", previous)
    monkeypatch.setattr(requests.sessions.Session, "request", _reject_http)
    monkeypatch.setenv("KG_MICROBE_BIOLINK_MODEL", str(tmp_path / "missing-local-schema.yaml"))
    original_transformer = cli_utils.Transformer
    original_sources = dict(transformer_module.SOURCE_MAP)
    original_sinks = dict(transformer_module.SINK_MAP)

    def no_kgx(*args, **kwargs):
        """Fail if missing local authority reaches graph construction or publication."""
        pytest.fail("Missing local model must abort before KGX")

    monkeypatch.setattr(cli_utils, "merge", no_kgx)
    monkeypatch.setattr(kgx_source, "_kgx_parse_source", no_kgx)
    config = tmp_path / "merge.yaml"
    config.write_text("merged_graph:\n  source: {}\n  destination:\n    fixture: {format: tsv, filename: fixture}\n")
    with pytest.raises(FileNotFoundError, match="Pinned Biolink"):
        if entrypoint == "parent":
            merge_kg.merge(str(config))
        else:
            parse_source("alpha", _source(), str(tmp_path))
    assert jsonld_context_map["biolink"] is previous
    assert cli_utils.Transformer is original_transformer
    assert transformer_module.SOURCE_MAP == original_sources
    assert transformer_module.SINK_MAP == original_sinks
    assert list(tmp_path.iterdir()) == [config]
