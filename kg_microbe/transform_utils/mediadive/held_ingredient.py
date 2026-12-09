"""Compare physical graph spellings with the exact identity pairs withheld for a reviewed ingredient."""

from kg_microbe.utils.graph_canonicalization import compact_identifier
from kg_microbe.utils.stable_ingredient_kgx import stable_graph_id, stable_identifier_uri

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


class HeldIngredient:
    """Retain the registered owner spellings and the enumerated targets protected by one review."""

    def __init__(self, native_owner, *targets):
        """Resolve only the explicitly enrolled native owner into its graph CURIE and public IRI."""
        self.owner_ids = frozenset((native_owner, stable_graph_id(native_owner), stable_identifier_uri(native_owner)))
        self.targets = frozenset(targets)

    def _pair(self, left, right):
        return (left in self.owner_ids and compact_identifier(right) in self.targets) or (
            right in self.owner_ids and compact_identifier(left) in self.targets
        )

    def alias(self, row):
        """Check the three identity-bearing node fields in either registered endpoint direction."""
        return any(
            self._pair(row["id"], alias)
            for field in ("xref", "synonym", "same_as")
            for alias in (row.get(field) or "").split("|")
            if alias
        )

    def mapping(self, row):
        """Identify only a protected pair asserted through a mapping predicate or relation."""
        return self._pair(row["subject"], row["object"]) and any(
            row.get(field) in EQUIVALENCE for field in ("predicate", "relation")
        )
