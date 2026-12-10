"""Scope KGX conversion/merge prefix contexts to the pinned local model, including spawned workers."""

from contextlib import contextmanager
from threading import RLock

_CONTEXT_LOCK = RLock()
_ABSENT = object()
_CONTEXT_NAMES = ("biolink", "monarch_context", "obo_context")
# Rhea's RDF vocabulary and nonnumeric compound/part resources have their
# native namespace. Reaction identifiers are emitted separately as RHEA CURIEs.
# Namespace registration does not declare these predicates part of Biolink.
_NATIVE_PREFIXES = {"rheav": "http://rdf.rhea-db.org/"}
_USERS = 0
_PREVIOUS = {}
_ACTIVE = None
_PERMANENT_MIM_SOURCES = frozenset({"mim_registry", "stable_mim_candidate"})


def permanent_mim_scope(sources, *, reviewed_mediadive=False):
    """Require one isolated numerical-MIM namespace wherever a permanent graph is selected."""
    selected = set(sources)
    private = selected.intersection(_PERMANENT_MIM_SOURCES)
    if private and len(selected) != 1:
        raise ValueError("Permanent MIM source requires an isolated KGX namespace context")
    if reviewed_mediadive and "mim_ingredients" in selected:
        raise ValueError("Filename-based MIM ingredients conflict with the reviewed permanent namespace")
    return bool(private) or reviewed_mediadive


def _pinned_prefix_map():
    """Resolve the model's bundled default maps and explicit prefix overrides without remote contexts."""
    from kg_microbe.utils.biolink_model import prepare_kgx

    prepare_kgx()
    from bmt import Toolkit

    # The explicit schema prefixes alone omit GO, CHEBI, NCBITaxon and RDF.
    # SchemaView follows the pinned default_curi_maps using prefixcommons'
    # installed local registry, then applies the schema's own overrides. In
    # particular, the pinned biolink URI wins; no older project-map overlay.
    view = Toolkit().view
    context = {str(prefix): str(uri) for prefix, uri in view.namespaces().items() if prefix and uri}
    if not context.get("biolink"):
        raise ValueError("Pinned Biolink model has no usable biolink namespace")
    from kg_microbe.utils.ingredient_kgx import ingredient_kgx_profile

    for prefix, uri in ingredient_kgx_profile()["prefixes"].items():
        if prefix in context and context[prefix] != uri:
            raise ValueError(f"Conflicting ingredient namespace: {prefix}")
        context[prefix] = uri
    for prefix, uri in _NATIVE_PREFIXES.items():
        if prefix in context and context[prefix] != uri:
            raise ValueError(f"Conflicting native namespace: {prefix}")
        context[prefix] = uri
    return context


@contextmanager
def local_prefix_context(*, stable_mim=False):
    """Seed all real KGX prefix readers, restoring exact prior entries after nested users finish."""
    from kgx.config import jsonld_context_map

    global _USERS, _PREVIOUS, _ACTIVE
    context = _pinned_prefix_map()
    if stable_mim:
        from kg_microbe.utils.ingredient_kgx import ingredient_kgx_profile
        from kg_microbe.utils.stable_ingredient_kgx import stable_ingredient_kgx_profile

        # The same CURIE prefix denotes historical filename-based ingredients in the old graph.
        # Only this explicit permanent scope rebinds it; biomedical MIM is owned by Biolink.
        context = context.copy()
        historical = ingredient_kgx_profile()["prefixes"]["MIM.ingredient"]
        if context.pop("MIM.ingredient", None) != historical:
            raise ValueError("Unrecognized legacy MIM.ingredient namespace")
        for prefix, uri in stable_ingredient_kgx_profile()["prefixes"].items():
            if prefix == "MIM" or (prefix in context and context[prefix] != uri):
                raise ValueError(f"Conflicting permanent MIM graph namespace: {prefix}")
            context[prefix] = uri
    # Never hold a process-global lock over KGX's pool lifecycle: thread-pool
    # callers and forked workers must be able to enter their own parser scope.
    with _CONTEXT_LOCK:
        if _USERS == 0:
            _PREVIOUS = {name: jsonld_context_map.get(name, _ABSENT) for name in _CONTEXT_NAMES}
            _ACTIVE = context
            # KGX contract/expand eagerly load both fallback contexts even
            # when an explicit prefix map already resolves the identifier.
            # All three use the same selected schema/default-map precedence.
            for name in _CONTEXT_NAMES:
                jsonld_context_map[name] = context
        elif context != _ACTIVE:
            raise ValueError("Concurrent KGX prefix contexts use different pinned namespaces")
        _USERS += 1
    try:
        yield
    finally:
        with _CONTEXT_LOCK:
            _USERS -= 1
            if _USERS == 0:
                for name, previous in _PREVIOUS.items():
                    if previous is _ABSENT:
                        jsonld_context_map.pop(name, None)
                    else:
                        jsonld_context_map[name] = previous
                _PREVIOUS, _ACTIVE = {}, None
