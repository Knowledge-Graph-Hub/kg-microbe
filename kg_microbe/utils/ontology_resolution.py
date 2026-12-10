"""Pure ontology category policies over explicit lookup results and adapters."""

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

from kg_microbe.transform_utils.constants import (
    ANATOMICAL_ENTITY_CATEGORY,
    BIOLOGICAL_PROCESS_CATEGORY,
    CELLULAR_COMPONENT_CATEGORY,
    CHEBI_CATEGORY,
    EC_CATEGORY,
    EC_PREFIX,
    GENE_CATEGORY,
    GO_CATEGORY,
    GO_PREFIX,
    HGNC_NEW_PREFIX,
    MACROMOLECULE_CATEGORY,
    MOLECULAR_ACTIVITY_CATEGORY,
    NCBI_CATEGORY,
    ONTOLOGY_CLASS_CATEGORY,
    PHENOTYPIC_CATEGORY,
    PROTEIN_CATEGORY,
    RHEA_CATEGORY,
    RHEA_NEW_PREFIX,
    ROLE_CATEGORY,
    SMALL_MOLECULE_CATEGORY,
    UNIPROT_PREFIX,
)


class CategoryAdapter(Protocol):
    """Minimal adapter surface needed by ChEBI category policy."""

    def ancestors(self, term_id: str, predicates):
        """Return ancestor identifiers along the supplied predicates only."""

    def label(self, term_id: str):
        """Return the preferred label, if present."""

    def relationships(self, term_id: str, predicates):
        """Return relationships matching the requested predicates."""


def replace_category_by_prefix(line: str, id_index: int, category_index: int) -> str:
    """Replace a TSV category according to its normalized identifier prefix."""
    parts = [item.strip() for item in line.split("\t")]
    replacements = (
        (EC_PREFIX, EC_CATEGORY),
        (GO_PREFIX, GO_CATEGORY),
        (UNIPROT_PREFIX, PROTEIN_CATEGORY),
        (RHEA_NEW_PREFIX, RHEA_CATEGORY),
        (HGNC_NEW_PREFIX, GENE_CATEGORY),
    )
    for prefix, category in replacements:
        if prefix in parts[id_index]:
            parts[category_index] = category
    return "\t".join(parts)


def go_category_for_namespace(namespace: str | None) -> str:
    """Map an OBO GO namespace to its Biolink category."""
    return {
        "molecular_function": MOLECULAR_ACTIVITY_CATEGORY,
        "biological_process": BIOLOGICAL_PROCESS_CATEGORY,
        "cellular_component": CELLULAR_COMPONENT_CATEGORY,
    }.get(namespace or "", BIOLOGICAL_PROCESS_CATEGORY)


def chebi_category(term_id: str, adapter: CategoryAdapter) -> str:
    """Classify by asserted is-a ancestry, never by a chemical's has-role links."""
    ancestors = {term_id, *adapter.ancestors(term_id, predicates=["rdfs:subClassOf"])}
    if "CHEBI:50906" in ancestors:
        return ROLE_CATEGORY
    # A polysaccharide is a chemical polymer. Its size or branching does not
    # establish the protein-containing assembly required by Biolink 4.4.2.
    if "CHEBI:18154" in ancestors:
        return CHEBI_CATEGORY
    if "CHEBI:33839" in ancestors:
        return MACROMOLECULE_CATEGORY
    return SMALL_MOLECULE_CATEGORY


def uberon_category(term_id: str) -> str:
    """Avoid an anatomy assertion for reviewed temporal IDs pending source finalization."""
    from kg_microbe.utils.uberon_temporal_categories import is_reviewed_temporal_identifier

    if is_reviewed_temporal_identifier(term_id):
        return ONTOLOGY_CLASS_CATEGORY
    return ANATOMICAL_ENTITY_CATEGORY


def ncbitaxon_category(_term_id: str) -> str:
    """Return the invariant category for an NCBITaxon term."""
    return NCBI_CATEGORY


def foodon_category(term_id: str, *, path: Path | None = None, categories: Mapping[str, str] | None = None) -> str:
    """Read FOODON branches from an explicit native path or admitted category mapping."""
    from kg_microbe.utils.foodon_classification import authoritative_foodon_category

    return authoritative_foodon_category(term_id, path=path, categories=categories)


def pato_category(_term_id: str) -> str:
    """Return the invariant category for a PATO term (madin_etal's choice, #1015)."""
    return PHENOTYPIC_CATEGORY


def replace_deprecated_category_names(category: str) -> str:
    """Replace Biolink categories removed in Biolink 4.x."""
    if not category:
        return category
    replacements = {
        "biolink:ChemicalSubstance": "biolink:ChemicalEntity",
        "biolink:Macromolecule": "biolink:MacromolecularComplex",
    }
    for old_category, new_category in replacements.items():
        category = category.replace(old_category, new_category)
    return category
