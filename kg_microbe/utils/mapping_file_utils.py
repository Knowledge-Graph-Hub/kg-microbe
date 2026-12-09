"""Utilities for handling mapping files from remote sources."""

import csv
import json
import logging
import os
from pathlib import Path
from typing import Dict, List, Optional

import requests

from kg_microbe.transform_utils.constants import (
    METPO_CLASSES_ROBOT_TEMPLATE_URL,
    METPO_PROPERTIES_ROBOT_TEMPLATE_URL,
    RAW_DATA_DIR,
)
from kg_microbe.utils.graph_canonicalization import compact_identifier

logger = logging.getLogger(__name__)

# Local curator overrides for the remote METPO classes ROBOT template. Rows
# in this TSV (high-confidence ManualMappingCuration entries) take precedence
# over the remote sheet so a curator edit applies on the next transform run
# without waiting on a berkeleybop/metpo release. Rows whose ``object_id`` is
# not yet present in the loaded METPO tree are skipped (those refer to
# proposed-but-unminted terms; the transform's ``kgmicrobe.*`` placeholder
# path remains the correct destination for those).
LOCAL_METPO_ALIAS_OVERRIDES_PATH = (
    Path(__file__).resolve().parents[2] / "mappings" / "canonical" / "metpo_alias_mappings.tsv"
)

# METPO_CLASSES_ROBOT_TEMPLATE_URL and METPO_PROPERTIES_ROBOT_TEMPLATE_URL are
# imported from constants above rather than spelled out here: this module used to
# carry its own copy of the tag, which then drifted three releases behind the
# ontology (#900).


class _LocalTemplateResponse:
    """Small requests.Response-compatible wrapper for an immutable local fixture."""

    def __init__(self, text: str) -> None:
        """Store template text."""
        self.text = text

    def raise_for_status(self) -> None:
        """Match the requests response API for successful local reads."""


def _metpo_template_response(url: str, filename: str):
    """Read a downloaded/test METPO template before considering the network."""
    template_dir = Path(os.environ.get("KG_MICROBE_METPO_TEMPLATE_DIR", RAW_DATA_DIR))
    local_path = template_dir / filename
    if local_path.is_file():
        return _LocalTemplateResponse(local_path.read_text(encoding="utf-8"))
    return requests.get(url, timeout=30)


# Remote URL for assay kits mapping (used for API keys from BacDive)
ASSAY_KITS_SIMPLE_JSON_URL = (
    "https://raw.githubusercontent.com/CultureBotAI/assay-metadata/refs/heads/main/data/assay_kits_simple.json"
)

# Biolink category normalizations applied to METPO `biolink_equivalent` URIs
# inherited from parent classes. Keys and values are CURIE-form; keys may
# also appear as full Biolink-vocab URIs. ``biolink:ActivityAndBehavior`` is
# deprecated-style and surfaces on METPO oxygen-tolerance classes whose
# nearest ``biolink_equivalent`` ancestor carries that legacy value — remap
# to ``biolink:BiologicalProcess`` so emitted node categories stay aligned
# with current Biolink recommendations.
_BIOLINK_VOCAB_URI_PREFIX = "http://w3id.org/biolink/vocab/"
BIOLINK_CATEGORY_ALIASES: Dict[str, str] = {
    "biolink:ActivityAndBehavior": "biolink:BiologicalProcess",
    f"{_BIOLINK_VOCAB_URI_PREFIX}ActivityAndBehavior": f"{_BIOLINK_VOCAB_URI_PREFIX}BiologicalProcess",
}


def normalize_biolink_category(category: str) -> str:
    """Map a deprecated Biolink category URI/CURIE to its recommended replacement."""
    if not category:
        return category
    return BIOLINK_CATEGORY_ALIASES.get(category, category)


def uri_to_curie(uri: str) -> str:
    """
    Convert a URI to a CURIE using the local prefix map and known ontology aliases.

    It also checks if the input uri is already a CURIE, in which case it returns
    the CURIE value as-is.

    >>> uri_to_curie("https://w3id.org/metpo/1000059")
    'METPO:1000059'

    >>> uri_to_curie("METPO:1000059")
    'METPO:1000059'

    :param uri: The URI to convert, or a CURIE that's already in the correct format
    :return: The CURIE representation of the URI, or the original input if it's already a CURIE
    """
    return compact_identifier(uri)


class MetpoTreeNode:
    """
    Represents a node in the METPO class hierarchy tree.

    For example, consider METPO:1000602
    The node would have:
        iri = "METPO:1000602"
        label = "aerobic"
        synonyms = ["aerobic", "aerobe", "Ox_aerobe"]
        bacdive_json_paths = []
        biolink_equivalent = ""
        children = []
        parent = {'iri': 'METPO:1000601', 'label': 'oxygen preference', ...}
    """

    def __init__(
        self,
        iri: str,
        label: str,
        synonyms: List[str] = None,
        biolink_equivalent: str = None,
        bacdive_json_paths: List[str] = None,
    ):
        """
        Initialize a MetpoTreeNode.

        :param iri: The IRI or CURIE of the node
        :param label: The human-readable label of the node
        :param synonyms: List of synonyms for the node, defaults to None
        :param biolink_equivalent: Biolink equivalent IRI if available, defaults to None
        :param bacdive_json_paths: List of JSON paths for extracting values from BacDive records, defaults to None
        """
        self.iri = iri  # specified as CURIEs in the METPO classes/properties sheets
        self.label = label  # human-readable label
        self.synonyms = (
            synonyms or []
        )  # synonyms from different data sources (ex. Madin et al, BacDive) corresponding to this class
        self.biolink_equivalent = biolink_equivalent  # biolink equivalent URL if available
        self.bacdive_json_paths = bacdive_json_paths or []  # JSON paths for extracting values from BacDive records
        self.children: List["MetpoTreeNode"] = []  # list of child nodes
        self.parent: Optional["MetpoTreeNode"] = None  # reference to parent node

    def add_child(self, child: "MetpoTreeNode"):
        """Add a child node and set its parent."""
        child.parent = self
        self.children.append(child)

    def find_biolink_equivalent_parent(self) -> Optional[str]:
        """
        Find the closest parent (including self) that has a biolink equivalent.

        (value populated in the `biolink equivalent` column).
        """
        current = self
        while current is not None:
            if current.biolink_equivalent:
                return current.biolink_equivalent
            current = current.parent
        return None

    def find_synonym_node(self, synonym: str) -> Optional["MetpoTreeNode"]:
        """Find the node that contains the given synonym."""
        if synonym in self.synonyms:
            return self

        for child in self.children:
            result = child.find_synonym_node(synonym)
            if result:
                return result

        return None


#: Classes-tab columns that can carry a Biolink category URI, in precedence order.
_CLASS_CATEGORY_COLUMNS = ("biolink equivalent", "biolink close match", "biolink broad match")


def _class_biolink_category(row: Dict[str, str]) -> str:
    """
    Return the Biolink category URI a classes-tab row declares, if any.

    :param row: One row of the METPO classes template.
    :return: The first URI found across :data:`_CLASS_CATEGORY_COLUMNS`, or "".
    """
    for column in _CLASS_CATEGORY_COLUMNS:
        value = (row.get(column) or "").strip()
        # The ROBOT template row carries `AI skos:closeMatch`, not a URI.
        if value.startswith("http"):
            return value
    return ""


def _build_metpo_tree() -> Dict[str, MetpoTreeNode]:
    """
    Build a tree structure from METPO classes based on parent-child relationships.

    For example, consider the classes METPO:1000602 and METPO:1000603, which are
    classes for "aerobic" and "anaerobic" microbial oxygen preference traits respectively.
    Both have a parent class METPO:1000601 ("oxygen preference"). The "oxygen preference"
    class further has a parent METPO:1000059 ("phenotype"), which also has a parent
    METPO:1000188 ("quality").

    The METPO tree structure would look like this:
        METPO:1000188 (quality)
            └── METPO:1000059 (phenotype)
                └── METPO:1000601 (oxygen preference)
                    ├── METPO:1000602 (aerobic)
                    └── METPO:1000603 (anaerobic)

    :return: Dictionary mapping IRIs/CURIEs to MetpoTreeNode objects
    """
    try:
        response = _metpo_template_response(METPO_CLASSES_ROBOT_TEMPLATE_URL, "metpo_sheet.tsv")
        response.raise_for_status()

        if not response.text.strip():
            raise ValueError("The contents of the metpo sheet file are empty or invalid.")

        lines = response.text.splitlines()
        reader = csv.DictReader(lines[2:], fieldnames=lines[0].split("\t"), delimiter="\t")

        # first pass: create all nodes
        nodes = {}
        for row in reader:
            iri = row.get("ID", "").strip()  # now this is a CURIE like METPO:1000059
            label = row.get("label", "").strip()
            madin_synonym = row.get("madin synonym or field", "").strip()
            bacdive_synonym = row.get("bacdive keyword synonym", "").strip()
            # The 2026-06-12 classes tab has no `biolink equivalent` column any more;
            # the Biolink category now travels in `biolink close match` (and, for a
            # handful of rows, `biolink broad match`). Reading only the old column
            # made every lookup below fall to its defaults for months (#568).
            biolink_equivalent = _class_biolink_category(row)

            if iri and label:
                # handle pipe-separated synonyms from madin column
                synonyms = []
                if madin_synonym:
                    synonyms.extend([s.strip() for s in madin_synonym.split("|") if s.strip()])

                # handle bacdive column: distinguish between JSON paths and literal values
                bacdive_json_paths = []
                if bacdive_synonym:
                    bacdive_items = [s.strip() for s in bacdive_synonym.split("|") if s.strip()]
                    for item in bacdive_items:
                        # Check if it's a JSON path (contains a dot)
                        if "." in item:
                            bacdive_json_paths.append(item)
                        else:
                            # It's a literal value synonym
                            synonyms.append(item)

                nodes[iri] = MetpoTreeNode(iri, label, synonyms, biolink_equivalent, bacdive_json_paths)

        # second pass: establish parent-child relationships
        lines = response.text.splitlines()
        reader = csv.DictReader(lines[2:], fieldnames=lines[0].split("\t"), delimiter="\t")

        roots = set(nodes.keys())

        for row in reader:
            iri = row.get("ID", "").strip()
            parent_classes = row.get("parent classes (one strongly preferred)", "").strip()
            # Handle pipe-separated parent classes, take the first one
            parent_label = parent_classes.split("|")[0].strip() if parent_classes else ""

            if iri in nodes and parent_label:
                # find parent by label since parent class column contains labels, not CURIEs
                parent_iri = None
                for candidate_iri, candidate_node in nodes.items():
                    if candidate_node.label == parent_label:
                        parent_iri = candidate_iri
                        break

                if parent_iri and parent_iri in nodes:
                    nodes[parent_iri].add_child(nodes[iri])
                    roots.discard(iri)

        return nodes

    except requests.exceptions.HTTPError as e:
        raise requests.exceptions.HTTPError(f"Please ensure the METPO sheet URL is accessible: {e}") from e


def _load_metpo_properties() -> Dict[str, Dict[str, str]]:
    """
    Load METPO properties and create a mapping from RANGE class labels to property info.

    For example, from the METPO properties sheet, we can extract:
    | ID            | label         | RANGE     | biolink equivalent                                    |
    |---------------|---------------|-----------|-------------------------------------------------------|
    | METPO:2000102 | has phenotype | phenotype | https://biolink.github.io/biolink-model/has_phenotype |

    This would create a mapping that looks like below:
    {
        "phenotype": {
            "label": "has phenotype",
            "biolink_equivalent": "https://biolink.github.io/biolink-model/has_phenotype"
        },
        ...
    }

    :return: Dictionary mapping RANGE class labels to property info (label and biolink_equivalent)
    """
    try:
        response = _metpo_template_response(METPO_PROPERTIES_ROBOT_TEMPLATE_URL, "metpo-properties.tsv")
        response.raise_for_status()

        if not response.text.strip():
            raise ValueError("The contents of the metpo properties file are empty or invalid.")

        lines = response.text.splitlines()
        reader = csv.DictReader(lines[2:], fieldnames=lines[0].split("\t"), delimiter="\t")

        # Several properties share one RANGE ("quality" is claimed by `has quality`,
        # `isolated from host with quality` and `isolated from environment with
        # quality`; "chemical entity" by eleven). "Last row wins" handed a
        # class under `quality` to `isolated from environment with quality`
        # (#568). Prefer, in order: the generic `has <RANGE>` property, one with
        # a Biolink equivalent, a family root (no parent property), then the
        # lowest id. Ids alone are not enough: `isolated from host with
        # quality` is METPO:2000067 and `has quality` METPO:2000101.
        candidates: Dict[str, list] = {}
        for row in reader:
            range_class = row.get("RANGE", "").strip()
            label = row.get("label", "").strip()
            if range_class and label:
                candidates.setdefault(range_class, []).append(
                    {
                        "id": row.get("ID", "").strip(),
                        "label": label,
                        "biolink_equivalent": row.get("biolink equivalent", "").strip(),
                        "parent": (row.get("parent property") or "").strip(),
                    }
                )

        range_to_predicate = {}
        for range_class, rows in candidates.items():
            rows.sort(
                key=lambda r: (
                    r["label"] != f"has {range_class}",
                    not r["biolink_equivalent"],
                    bool(r["parent"]),
                    r["id"],
                )
            )
            chosen = rows[0]
            range_to_predicate[range_class] = {
                "id": chosen["id"],
                "label": chosen["label"],
                "biolink_equivalent": chosen["biolink_equivalent"],
            }

        return range_to_predicate

    except requests.exceptions.HTTPError as e:
        raise requests.exceptions.HTTPError(f"Please ensure the METPO properties URL is accessible: {e}") from e


#: Biolink category implied by a RANGE ancestor when no class on the path
#: declares one. The METPO `biological process` class carries no close match,
#: so every term under it fell to the transforms' default (PhenotypicQuality)
#: and 148,357 `capable_of` edges pointed at "qualities" that are processes
#: (#438). Declared categories always win; this is the fallback.
_RANGE_FALLBACK_CATEGORY = {
    "biological process": "biolink:BiologicalProcess",
    "chemical entity": "biolink:ChemicalEntity",
    "phenotype": "biolink:PhenotypicQuality",
    "quality": "biolink:PhenotypicQuality",
}


def _resolve_metpo_predicate(
    metpo_curie: str,
    nodes: Dict[str, "MetpoTreeNode"],
    range_to_predicate: Dict[str, Dict[str, str]],
) -> Dict[str, str]:
    """
    Resolve a METPO term's predicate routing via parent-chain traversal.

    Two independent walks up the class tree (#568):

    * **predicate** -- the nearest ancestor (self included) whose *label* is a
      RANGE in the properties template names the property that relates an
      organism to this kind of term: a class under ``biological process`` is
      asserted with ``capable of``, one under ``phenotype`` with ``has
      phenotype``, one under ``quality`` with ``has quality``. The Biolink
      predicate is the property's ``biolink equivalent`` when the template
      declares one, else the shared METPO -> Biolink map.
    * **category** -- the nearest ancestor (self included) that declares a
      Biolink category URI on the classes tab.

    The previous single walk required an ancestor with a class-level
    ``biolink equivalent`` before it would even consult the RANGE table; the
    pinned classes tab has no such column, so every term fell to the
    defaults and three transforms asserted ``has_phenotype`` for everything.

    :param metpo_curie: The term to resolve.
    :param nodes: The class tree from :func:`_build_metpo_tree`.
    :param range_to_predicate: The RANGE table from :func:`_load_metpo_properties`.
    :return: ``predicate``, ``predicate_biolink_equivalent``, ``biolink_equivalent``
        and ``inferred_category``; defaults when the term is unknown.
    """
    from kg_microbe.utils.metpo_predicates import METPO_TO_BIOLINK_PREDICATE

    predicate_label = "has phenotype"
    predicate_biolink_equivalent = ""
    biolink_equivalent = ""
    inferred_category = ""
    node = nodes.get(metpo_curie)

    range_label = ""
    current = node
    while current is not None:
        if current.label in range_to_predicate:
            prop = range_to_predicate[current.label]
            range_label = current.label
            predicate_label = prop["label"]
            predicate_biolink_equivalent = prop["biolink_equivalent"] or METPO_TO_BIOLINK_PREDICATE.get(
                prop.get("id", ""), ""
            )
            break
        current = current.parent

    current = node
    while current is not None:
        if current.biolink_equivalent:
            biolink_equivalent = current.biolink_equivalent
            inferred_category = normalize_biolink_category(current.biolink_equivalent)
            break
        current = current.parent

    if not inferred_category:
        inferred_category = _RANGE_FALLBACK_CATEGORY.get(range_label, "")

    return {
        "predicate": predicate_label,
        "predicate_biolink_equivalent": predicate_biolink_equivalent,
        "biolink_equivalent": biolink_equivalent,
        "inferred_category": inferred_category,
    }


def _load_metpo_alias_overrides(
    nodes: Dict[str, "MetpoTreeNode"],
    range_to_predicate: Dict[str, Dict[str, str]],
) -> Dict[str, Dict[str, str]]:
    """
    Load curator-authored label → existing-METPO-ID overrides.

    Reads :data:`LOCAL_METPO_ALIAS_OVERRIDES_PATH`. Trust policy mirrors
    the isolation-source loader: only rows with
    ``mapping_justification == 'semapv:ManualMappingCuration'`` and
    ``confidence in {'high', 'medium'}`` are honored. Rows pointing at
    METPO IDs not present in the loaded tree are skipped — those refer
    to proposed-but-unminted terms and stay on the placeholder path.

    The returned dict is shape-compatible with :func:`load_metpo_mappings`
    output and is intended to be applied as a final overlay so curator
    edits win on key collision with the remote-fetched mappings.
    """
    overrides: Dict[str, Dict[str, str]] = {}
    if not LOCAL_METPO_ALIAS_OVERRIDES_PATH.is_file():
        logger.info(
            "No local METPO alias overrides at %s; remote sheet is the only source.",
            LOCAL_METPO_ALIAS_OVERRIDES_PATH,
        )
        return overrides

    accepted_confidences = {"high", "medium"}
    applied = 0
    skipped_unminted = 0
    skipped_low_trust = 0

    with LOCAL_METPO_ALIAS_OVERRIDES_PATH.open("r", newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for row in reader:
            justification = (row.get("mapping_justification") or "").strip()
            confidence = (row.get("confidence") or "").strip().lower()
            if justification != "semapv:ManualMappingCuration" or confidence not in accepted_confidences:
                skipped_low_trust += 1
                continue

            metpo_curie = (row.get("object_id") or "").strip()
            if not metpo_curie or metpo_curie not in nodes:
                skipped_unminted += 1
                continue

            metpo_label = (row.get("object_label") or "").strip()
            predicate_info = _resolve_metpo_predicate(metpo_curie, nodes, range_to_predicate)

            mapping_data = {
                "curie": metpo_curie,
                "label": metpo_label,
                **predicate_info,
            }

            for key_field in ("subject_label_normalized", "subject_label"):
                key = (row.get(key_field) or "").strip()
                if key:
                    overrides[key] = mapping_data
                    applied += 1

    logger.info(
        "Loaded %d local METPO alias override key(s) from %s (skipped %d unminted, %d low-trust)",
        applied,
        LOCAL_METPO_ALIAS_OVERRIDES_PATH.name,
        skipped_unminted,
        skipped_low_trust,
    )
    return overrides


def load_metpo_mappings(synonym_column: str) -> Dict[str, Dict[str, str]]:
    """
    Load METPO mappings from METPO classes ROBOT template file for a given synonym column.

    Implements the logic to find appropriate _predicates_ by traversing the parent hierarchy to find
    `biolink equivalent` and then mapping to properties.

    For ambiguous synonyms (e.g., "yes" or "no" that appear under multiple parent concepts),
    compound keys are created using the parent label as context (e.g., "motility.yes", "sporulation.yes").

    :param synonym_column: The column name to use for synonyms
        (e.g., 'bacdive keyword synonym', 'madin synonym or field', etc.)
    :return: Dictionary mapping synonyms to METPO curie, label, and predicate information.
        Format: {synonym: {'curie': metpo_curie, 'label': metpo_label, 'predicate': predicate_label}}
        For ambiguous values, also includes compound keys like "parent.synonym"
    :rtype: Dict[str, Dict[str, str]]
    :raises requests.exceptions.HTTPError: If unable to fetch from remote URL
    :raises ValueError: If the response content is empty or invalid
    """
    mappings = {}
    synonym_to_parents = {}  # Track which parents each synonym appears under

    try:
        nodes = _build_metpo_tree()  # build the METPO tree structure

        range_to_predicate = _load_metpo_properties()  # load properties mapping (RANGE class label -> predicate label)

        # load the METPO classes ROBOT template file/sheet
        response = _metpo_template_response(METPO_CLASSES_ROBOT_TEMPLATE_URL, "metpo_sheet.tsv")
        response.raise_for_status()

        if not response.text.strip():
            raise ValueError("The contents of the file at the remote URL are empty or invalid.")

        lines = response.text.splitlines()
        reader = csv.DictReader(lines[2:], fieldnames=lines[0].split("\t"), delimiter="\t")

        # First pass: collect all synonym -> parent relationships
        temp_mappings = []
        for row in reader:
            synonym = row.get(synonym_column, "").strip()
            metpo_curie = row.get("ID", "").strip()  # already a CURIE
            metpo_label = row.get("label", "").strip()

            if synonym and metpo_curie:
                # One implementation of the walk, shared with the alias overrides
                # (#568): predicate from the nearest RANGE ancestor, category from
                # the nearest ancestor declaring a Biolink category.
                resolved = _resolve_metpo_predicate(metpo_curie, nodes, range_to_predicate)
                predicate_label = resolved["predicate"]
                predicate_biolink_equivalent = resolved["predicate_biolink_equivalent"]
                biolink_equivalent = resolved["biolink_equivalent"]
                inferred_category = resolved["inferred_category"]
                immediate_parent_label = None  # Track the immediate parent for compound keys

                if metpo_curie in nodes and nodes[metpo_curie].parent:
                    immediate_parent_label = nodes[metpo_curie].parent.label

                # handle pipe-separated synonyms
                synonyms = [s.strip() for s in synonym.split("|")]

                mapping_data = {
                    "curie": metpo_curie,
                    "label": metpo_label,
                    "predicate": predicate_label,
                    "predicate_biolink_equivalent": predicate_biolink_equivalent,
                    "biolink_equivalent": biolink_equivalent,
                    "inferred_category": inferred_category,
                }

                for syn in synonyms:
                    if syn:  # only add non-empty synonyms
                        # Track parent relationships for ambiguity detection
                        if syn not in synonym_to_parents:
                            synonym_to_parents[syn] = []
                        if immediate_parent_label:
                            synonym_to_parents[syn].append(immediate_parent_label)

                        temp_mappings.append((syn, immediate_parent_label, mapping_data))

        # Second pass: create mappings with compound keys for ambiguous synonyms
        for syn, parent_label, mapping_data in temp_mappings:
            # Check if this synonym is ambiguous (appears under multiple parents)
            is_ambiguous = len(synonym_to_parents.get(syn, [])) > 1

            if is_ambiguous and parent_label:
                # Create compound key: "parent.synonym" (e.g., "motility.yes")
                compound_key = f"{parent_label}.{syn}"
                mappings[compound_key] = mapping_data

            # Always add the simple key (last occurrence wins for ambiguous cases)
            mappings[syn] = mapping_data

        # Apply local curator-authored overrides last so they win on key
        # collision with remote-fetched mappings. See
        # ``LOCAL_METPO_ALIAS_OVERRIDES_PATH`` for the source TSV and the
        # trust policy applied at load time.
        mappings.update(_load_metpo_alias_overrides(nodes, range_to_predicate))

        return mappings

    except requests.exceptions.HTTPError as e:
        raise requests.exceptions.HTTPError(f"Please ensure the remote URL is accessible: {e}") from e


def load_metpo_metabolite_utilization_mappings(*, template_text: Optional[str] = None) -> Dict[str, Dict[str, str]]:
    """
    Load METPO metabolite utilization mappings from the METPO properties sheet.

    This function parses the "synonym property and value TUPLES" and "assay outcome" columns
    to extract mappings for metabolite utilization predicates. The mappings are used to convert
    BacDive's "kind of utilization tested" values into appropriate METPO predicates.

    For example, from the rows:
    | ID            | label            | synonym property and value TUPLES           | assay outcome |
    |---------------|------------------|---------------------------------------------|---------------|
    | METPO:2000003 | builds acid from | oboInOwl:hasRelatedSynonym 'builds acid from' | +             |
    | METPO:2000028 | does not build acid from | oboInOwl:hasRelatedSynonym 'builds acid from' | -     |

    This creates mappings:
    {
        'builds acid from': {
            '+': {'curie': 'METPO:2000003', 'label': 'builds acid from'},
            '-': {'curie': 'METPO:2000028', 'label': 'does not build acid from'}
        },
        ...
    }

    The sign (+ or -) is now directly read from the "assay outcome" column.

    :param template_text: If supplied, parse these selected template contents directly.
    :return: Dictionary mapping utilization type synonyms to sign-based predicate info
    :rtype: Dict[str, Dict[str, Dict[str, str]]]
    :raises requests.exceptions.HTTPError: If unable to fetch from remote URL
    :raises ValueError: If the response content is empty or invalid
    """
    try:
        if template_text is None:
            response = _metpo_template_response(METPO_PROPERTIES_ROBOT_TEMPLATE_URL, "metpo-properties.tsv")
            response.raise_for_status()
            template_text = response.text

        if not template_text.strip():
            raise ValueError("The contents of the METPO properties file are empty or invalid.")

        lines = template_text.splitlines()
        reader = csv.DictReader(lines[2:], fieldnames=lines[0].split("\t"), delimiter="\t")

        mappings = {}
        for row in reader:
            # Note: The header has a leading space for ID column (" ID")
            metpo_id = row.get(" ID", "").strip() or row.get("ID", "").strip()
            label = row.get("label", "").strip()
            synonym_tuples = row.get("synonym property and value TUPLES", "").strip()
            assay_outcome = row.get("assay outcome", "").strip()

            # Skip rows without required fields
            if not (metpo_id and label and synonym_tuples and assay_outcome):
                continue

            # Parse synonym tuples - format: "oboInOwl:hasRelatedSynonym 'synonym_value'"
            # Can have multiple tuples separated by pipes
            tuples = [t.strip() for t in synonym_tuples.split("|") if t.strip()]

            for tuple_str in tuples:
                # Extract the synonym from the tuple (text between quotes)
                import re

                match = re.search(r"'([^']+)'", tuple_str)
                if match:
                    synonym = match.group(1)

                    # Use the sign directly from the "assay outcome" column
                    sign = assay_outcome

                    # Initialize the synonym entry if not present
                    if synonym not in mappings:
                        mappings[synonym] = {}

                    # Add the mapping for this sign
                    mappings[synonym][sign] = {"curie": metpo_id, "label": label}

        return mappings

    except requests.exceptions.HTTPError as e:
        raise requests.exceptions.HTTPError(f"Please ensure the METPO properties URL is accessible: {e}") from e


def load_metpo_metabolite_production_mappings() -> Dict[str, Dict[str, str]]:
    """
    Load METPO metabolite production mappings from the METPO properties sheet.

    This function specifically looks for rows with the synonym 'produces' and maps
    BacDive's "production" values ("yes"/"no") to METPO predicates based on the
    "assay outcome" column.

    For example, from the rows:
    | ID            | label            | synonym property and value TUPLES           | assay outcome |
    |---------------|------------------|---------------------------------------------|---------------|
    | METPO:2000202 | produces         | oboInOwl:hasRelatedSynonym 'produces'       | +             |
    | METPO:2000222 | does not produce | oboInOwl:hasRelatedSynonym 'produces'       | -             |

    This creates mappings:
    {
        'yes': {'curie': 'METPO:2000202', 'label': 'produces'},
        'no': {'curie': 'METPO:2000222', 'label': 'does not produce'}
    }

    The mapping is:
    - "assay outcome" = "+" maps to "production" = "yes"
    - "assay outcome" = "-" maps to "production" = "no"

    :return: Dictionary mapping production values ("yes"/"no") to METPO predicate info
    :rtype: Dict[str, Dict[str, str]]
    :raises requests.exceptions.HTTPError: If unable to fetch from remote URL
    :raises ValueError: If the response content is empty or invalid
    """
    try:
        response = _metpo_template_response(METPO_PROPERTIES_ROBOT_TEMPLATE_URL, "metpo-properties.tsv")
        response.raise_for_status()

        if not response.text.strip():
            raise ValueError("The contents of the METPO properties file are empty or invalid.")

        lines = response.text.splitlines()
        reader = csv.DictReader(lines[2:], fieldnames=lines[0].split("\t"), delimiter="\t")

        mappings = {}
        for row in reader:
            # Note: The header has a leading space for ID column (" ID")
            metpo_id = row.get(" ID", "").strip() or row.get("ID", "").strip()
            label = row.get("label", "").strip()
            synonym_tuples = row.get("synonym property and value TUPLES", "").strip()
            assay_outcome = row.get("assay outcome", "").strip()

            # Skip rows without required fields
            if not (metpo_id and label and synonym_tuples and assay_outcome):
                continue

            # Only process rows with 'produces' synonym
            if "'produces'" in synonym_tuples:
                # Map assay outcome (+/-) to production value (yes/no)
                if assay_outcome == "+":
                    production_value = "yes"
                elif assay_outcome == "-":
                    production_value = "no"
                else:
                    continue

                mappings[production_value] = {"curie": metpo_id, "label": label}

        return mappings

    except requests.exceptions.HTTPError as e:
        raise requests.exceptions.HTTPError(f"Please ensure the METPO properties URL is accessible: {e}") from e


def load_metpo_enzyme_mappings() -> Dict[str, Dict[str, str]]:
    """
    Load METPO enzyme activity mappings from the METPO properties sheet.

    This function looks for rows with the synonym 'Physiology and metabolism.enzymes.[].activity'
    and maps BacDive's enzyme "activity" values ("+"/"-") to METPO predicates based on the
    "assay outcome" column.

    For example, from the rows:
    | ID            | label                      | synonym TUPLES                | assay outcome |
    |---------------|----------------------------|-------------------------------|---------------|
    | METPO:2000302 | shows activity of          | hasRelatedSynonym 'Phys...[]' | +             |
    | METPO:2000303 | does not show activity of  | hasRelatedSynonym 'Phys...[]' | -             |

    This creates mappings:
    {
        '+': {'curie': 'METPO:2000302', 'label': 'shows activity of'},
        '-': {'curie': 'METPO:2000303', 'label': 'does not show activity of'}
    }

    :return: Dictionary mapping activity values ("+"/"-") to METPO predicate info
    :rtype: Dict[str, Dict[str, str]]
    :raises requests.exceptions.HTTPError: If unable to fetch from remote URL
    :raises ValueError: If the response content is empty or invalid
    """
    try:
        response = _metpo_template_response(METPO_PROPERTIES_ROBOT_TEMPLATE_URL, "metpo-properties.tsv")
        response.raise_for_status()

        if not response.text.strip():
            raise ValueError("The contents of the METPO properties file are empty or invalid.")

        lines = response.text.splitlines()
        reader = csv.DictReader(lines[2:], fieldnames=lines[0].split("\t"), delimiter="\t")

        mappings = {}
        for row in reader:
            # Note: The header has a leading space for ID column (" ID")
            metpo_id = row.get(" ID", "").strip() or row.get("ID", "").strip()
            label = row.get("label", "").strip()
            synonym_tuples = row.get("synonym property and value TUPLES", "").strip()
            assay_outcome = row.get("assay outcome", "").strip()

            # Skip rows without required fields
            if not (metpo_id and label and synonym_tuples and assay_outcome):
                continue

            # Only process rows with enzyme activity synonym
            if "'Physiology and metabolism.enzymes.[].activity'" in synonym_tuples:
                # Map assay outcome directly to activity value
                mappings[assay_outcome] = {"curie": metpo_id, "label": label}

        return mappings

    except requests.exceptions.HTTPError as e:
        raise requests.exceptions.HTTPError(f"Please ensure the METPO properties URL is accessible: {e}") from e


def load_assay_kit_mappings(assay_file: Optional[Path] = None) -> Dict[str, Dict[str, Dict]]:
    """
    Load assay kit mappings from the local assay_kits_simple.json file.

    This function processes API kit data (e.g., "API zym", "API coryne") from BacDive
    and creates mappings for enzyme and chemical tests.

    For example, from the "API zym" kit:
    - Well "Esterase" with type "enzyme" and ec_number "3.1.1.1" or go_terms "GO:0004806"
    - Well "GLY" with type "chemical" and chebi_id "CHEBI:17754"

    The structure of the returned mapping is:
    {
        "API zym": {  # kit_name (exact match from JSON)
            "wells": {  # well-specific mappings
                "Esterase": {  # name from well (matches BacDive API keys)
                    "type": "enzyme",
                    "go_terms": ["GO:0004806"],
                    "ec_number": ["3.1.1.1"],
                    "chebi_id": []
                },
                ...
            },
            "metpo_predicates": {  # kit-level predicates
                "positive": {
                    "id": "METPO:2000302",
                    "label": "shows activity of"
                },
                "negative": {
                    "id": "METPO:2000303",
                    "label": "does not show activity of"
                }
            }
        },
        "API 50CHac": {
            "wells": {
                "GLY": {  # name from well (matches BacDive API keys like "GLY", "ERY")
                    "type": "chemical",
                    "chebi_id": ["CHEBI:17754"],
                    "go_terms": [],
                    "ec_number": []
                },
                ...
            },
            "metpo_predicates": {
                "positive": {
                    "id": "METPO:2000011",
                    "label": "ferments"
                },
                "negative": {
                    "id": "METPO:2000037",
                    "label": "does not ferment"
                }
            }
        }
    }

    :param assay_file: Exact selected raw-root file; defaults to the repository download location
    :return: Dictionary mapping kit names to well labels to their properties
    :rtype: Dict[str, Dict[str, Dict]]
    :raises FileNotFoundError: If the assay kits file is not found
    :raises ValueError: If the JSON content is invalid
    """
    try:
        from kg_microbe.transform_utils.constants import ASSAY_KITS_FILE

        assay_file = Path(assay_file) if assay_file is not None else ASSAY_KITS_FILE
        if not assay_file.exists():
            raise FileNotFoundError(
                f"Assay metadata file not found at {assay_file}. Run 'poetry run kg download' to download it."
            )

        with open(assay_file, "r") as f:
            data = json.load(f)

        if not data:
            raise ValueError("The contents of the assay kits JSON file are empty or invalid.")

        mappings = {}

        for kit in data.get("api_kits", []):
            kit_name = kit.get("kit_name", "")
            if not kit_name:
                continue

            kit_mappings = {}

            for well in kit.get("wells", []):
                # Get the well name as the key (this matches BacDive data structure)
                # BacDive uses short names like "GLY", "ERY", etc. in the API data
                well_name = well.get("name", "")
                if not well_name:
                    continue

                well_type = well.get("type", [])

                # Determine the type (enzyme or chemical)
                if not well_type:
                    continue

                # Get the first type as the main type
                main_type = well_type[0]

                # Skip control wells and phenotypic tests
                if main_type not in ["enzyme", "chemical"]:
                    continue

                # Build the mapping for this well using 'name' as the key
                kit_mappings[well_name] = {
                    "type": main_type,
                    "go_terms": well.get("go_terms", []),
                    "ec_number": well.get("ec_number", []),
                    "chebi_id": well.get("chebi_id", []),
                }

            if kit_mappings:
                # Store both the well mappings and the metpo_predicates
                mappings[kit_name] = {
                    "wells": kit_mappings,
                    "metpo_predicates": kit.get("metpo_predicates", {}),
                }

        return mappings

    except FileNotFoundError:
        # Re-raise with clear message
        raise
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON in assay kits file: {e}") from e


def generate_assay_nodes(assay_data: dict, node_header: List[str], *, provided_by: str) -> List[List]:
    """
    Generate assay node rows from assay_kits_simple.json data.

    Creates one node per well/test component across all API kits, with rich metadata
    combined into the description field (kit name, well name, test type, and original description).

    :param assay_data: Dictionary loaded from assay_kits_simple.json
    :param node_header: List of column names for node rows (from Transform base class)
    :param provided_by: The declaring source's knowledge source (#1601)
    :return: List of node rows formatted for writerows(), each row matching node_header length
    :rtype: List[List]

    Example node structure:
        id: kgmicrobe.assay:API_zym_alkaline_phosphatase
        category: biolink:Procedure
        name: API zym - Alkaline phosphatase
        description: Tests for Alkaline phosphatase activity using chromogenic substrate.
                     Kit: API zym, Well: Alkaline phosphatase, Type: enzyme
    """
    from kg_microbe.transform_utils.constants import (
        ASSAY_CATEGORY,
        ASSAY_PREFIX,
        CATEGORY_COLUMN,
        DESCRIPTION_COLUMN,
        ID_COLUMN,
        NAME_COLUMN,
        PROVIDED_BY_COLUMN,
    )

    nodes = []

    # Find column indices in the node header
    id_idx = node_header.index(ID_COLUMN)
    category_idx = node_header.index(CATEGORY_COLUMN)
    name_idx = node_header.index(NAME_COLUMN)
    provided_by_idx = node_header.index(PROVIDED_BY_COLUMN)
    description_idx = node_header.index(DESCRIPTION_COLUMN) if DESCRIPTION_COLUMN in node_header else None

    for kit in assay_data.get("api_kits", []):
        kit_name = kit.get("kit_name", "")
        if not kit_name:
            continue

        for well in kit.get("wells", []):
            # Skip if no type or unsupported type
            well_type = well.get("type", [])
            if not well_type or well_type[0] not in ["enzyme", "chemical"]:
                continue

            well_name = well.get("name", "")
            if not well_name:
                continue

            # Build node ID: {ASSAY_PREFIX}API_{kit_name}_{well_name}
            # Replace spaces with underscores for consistent IDs
            node_id = f"{ASSAY_PREFIX}{kit_name}_{well_name}".replace(" ", "_")

            # Get labels and description from JSON
            label = well.get("label", [well_name])[0] if well.get("label") else well_name
            json_description = well.get("description", [""])[0] if well.get("description") else ""
            test_type = well_type[0]

            # Build combined description with kit, well, and test type metadata
            # Format: "[JSON description]. Kit: [kit_name], Well: [well_name], Type: [test_type]"
            metadata_str = f"Kit: {kit_name}, Well: {well_name}, Type: {test_type}"
            if json_description:
                combined_description = f"{json_description}. {metadata_str}"
            else:
                combined_description = metadata_str

            # Create node row with None for all columns initially
            node_row = [None] * len(node_header)

            # Fill in the known columns
            node_row[id_idx] = node_id
            node_row[category_idx] = ASSAY_CATEGORY
            node_row[name_idx] = f"{kit_name} - {label}"
            node_row[provided_by_idx] = provided_by

            if description_idx is not None:
                node_row[description_idx] = combined_description

            nodes.append(node_row)

    return nodes


def _assay_go_resolution(go_authority, go_term: str):
    """Require shared GO authority for assay targets; an enzyme label cannot determine GO aspect."""
    if go_authority is None:
        raise ValueError("Assay GO targets require validated go_authority; load local GO authority before emission")
    return go_authority.resolve(go_term)


def generate_assay_entity_nodes(
    assay_data: dict, node_header: List[str], *, provided_by: str, go_authority=None
) -> List[List]:
    """
    Generate stub node rows for CHEBI / EC / GO entities referenced by assays.

    The companion ``generate_assay_entity_edges`` emits assay→CHEBI/EC/GO edges
    whose targets are normally supplied by the ontologies transform. When an
    obsolete CHEBI ID (e.g. CHEBI:17004 'D-Tagatose', missing from current
    chebi.json) is referenced, the merge step falls back to a KGX-generated
    ``biolink:NamedThing`` stub with empty name/category — which fails biolink
    domain/range checks and erases the label.

    GO declarations come from shared local authority, including historical
    labels/aspects/deprecation. Imported defaults must not pollute canonical
    categories; ``consider`` hints never assert identity with another GO ID.

    :param assay_data: Dictionary loaded from assay_kits_simple.json
    :param node_header: Node header (from Transform base class)
    :param provided_by: The declaring source's knowledge source, for rows the GO authority does not attribute (#1601)
    :param go_authority: Validated, in-memory GO authority shared with assay edges
    :return: List of node rows
    """
    from kg_microbe.transform_utils.constants import (
        CATEGORY_COLUMN,
        CHEBI_PREFIX,
        EC_CATEGORY,
        EC_PREFIX,
        ID_COLUMN,
        METABOLITE_CATEGORY,
        NAME_COLUMN,
        PROVIDED_BY_COLUMN,
    )

    nodes: List[List] = []
    seen: set = set()
    id_idx = node_header.index(ID_COLUMN)
    provided_by_idx = node_header.index(PROVIDED_BY_COLUMN)
    category_idx = node_header.index(CATEGORY_COLUMN)
    name_idx = node_header.index(NAME_COLUMN)

    def _emit(node_id: str, name: str, category: str, fields=None) -> None:
        """Emit one target declaration, projecting authoritative metadata to its named columns."""
        if not node_id or node_id in seen:
            return
        seen.add(node_id)
        row = [None] * len(node_header)
        row[id_idx] = node_id
        row[category_idx] = category
        row[name_idx] = name or ""
        # The GO authority's own provided_by, among ``fields``, still wins.
        row[provided_by_idx] = provided_by
        for column, value in (fields or {}).items():
            if column in node_header:
                row[node_header.index(column)] = value
        nodes.append(row)

    for kit in assay_data.get("api_kits", []):
        for well in kit.get("wells", []):
            well_type = well.get("type", [])
            if not well_type or well_type[0] not in ("enzyme", "chemical"):
                continue

            if well_type[0] == "enzyme":
                for go_term in well.get("go_terms", []) or []:
                    resolved = _assay_go_resolution(go_authority, go_term)
                    _emit(resolved.canonical_id, resolved.label, resolved.category, resolved.node_fields())
                ec_names = well.get("ec_name", []) or []
                for idx, ec_number in enumerate(well.get("ec_number", []) or []):
                    ec_id = f"{EC_PREFIX}{ec_number}"
                    ec_name = ec_names[idx] if idx < len(ec_names) else ""
                    _emit(ec_id, ec_name, EC_CATEGORY)
            else:  # chemical
                chebi_names = well.get("chebi_name", []) or []
                for idx, chebi_id in enumerate(well.get("chebi_id", []) or []):
                    if not chebi_id.startswith(CHEBI_PREFIX):
                        continue
                    chebi_name = chebi_names[idx] if idx < len(chebi_names) else ""
                    _emit(chebi_id, chebi_name, METABOLITE_CATEGORY)

    return nodes


def generate_assay_entity_edges(assay_data: dict, edge_header: List[str], *, go_authority=None) -> List[List]:
    """
    Generate assay→entity edges from assay_kits_simple.json data.

    Creates methodological reference edges showing what each assay tests:
    - Assays → GO molecular functions / EC activities: MICRO:0001206
    - Assays → GO biological processes: MICRO:0001215
    - Chemical assays → ChEBI reagents: MICRO:0000065

    These edges are created once upfront, independent of organism data.

    :param assay_data: Dictionary loaded from assay_kits_simple.json
    :param edge_header: List of column names for edge rows (from Transform base class)
    :param go_authority: Validated, in-memory GO authority shared with target nodes
    :return: List of edge rows formatted for writerows(), each row matching edge_header length
    :rtype: List[List]

    Example edges:
        kgmicrobe.assay:API_zym_alkaline_phosphatase → MICRO:0001206 → GO:0004035
        kgmicrobe.assay:API_20NE_GLU__Ferm → MICRO:0001215 → GO:0019660
        kgmicrobe.assay:API_50CHac_ERY → MICRO:0000065 → CHEBI:17113
    """
    from kg_microbe.transform_utils.constants import (
        AGENT_TYPE_COLUMN,
        ASSAY_BIOLOGICAL_PROCESS_PREDICATE,
        ASSAY_HAS_INPUT_PREDICATE,
        ASSAY_HAS_OUTPUT_PREDICATE,
        ASSAY_INPUT_RELATION,
        ASSAY_OUTPUT_RELATION,
        ASSAY_PREFIX,
        EC_PREFIX,
        KNOWLEDGE_LEVEL_COLUMN,
        OBJECT_COLUMN,
        ORIGINAL_OBJECT_COLUMN,
        PREDICATE_COLUMN,
        PRIMARY_KNOWLEDGE_SOURCE_COLUMN,
        RELATION_COLUMN,
        SUBJECT_COLUMN,
    )

    edges = []

    # Find column indices in the edge header
    subject_idx = edge_header.index(SUBJECT_COLUMN)
    predicate_idx = edge_header.index(PREDICATE_COLUMN)
    object_idx = edge_header.index(OBJECT_COLUMN)
    relation_idx = edge_header.index(RELATION_COLUMN) if RELATION_COLUMN in edge_header else None
    pks_idx = (
        edge_header.index(PRIMARY_KNOWLEDGE_SOURCE_COLUMN) if PRIMARY_KNOWLEDGE_SOURCE_COLUMN in edge_header else None
    )
    knowledge_level_idx = edge_header.index(KNOWLEDGE_LEVEL_COLUMN) if KNOWLEDGE_LEVEL_COLUMN in edge_header else None
    agent_type_idx = edge_header.index(AGENT_TYPE_COLUMN) if AGENT_TYPE_COLUMN in edge_header else None

    for kit in assay_data.get("api_kits", []):
        kit_name = kit.get("kit_name", "")
        if not kit_name:
            continue

        for well in kit.get("wells", []):
            # Skip if no type or unsupported type
            well_type = well.get("type", [])
            if not well_type or well_type[0] not in ["enzyme", "chemical"]:
                continue

            well_name = well.get("name", "")
            if not well_name:
                continue

            # Build assay node ID (same as in generate_assay_nodes)
            assay_id = f"{ASSAY_PREFIX}{kit_name}_{well_name}".replace(" ", "_")

            test_type = well_type[0]

            if test_type == "enzyme":
                # Assay → GO terms (enzyme activity output)
                for go_term in well.get("go_terms", []):
                    resolved = _assay_go_resolution(go_authority, go_term)
                    if resolved.namespace == "biological_process":
                        predicate = ASSAY_BIOLOGICAL_PROCESS_PREDICATE
                    elif resolved.namespace == "molecular_function":
                        predicate = ASSAY_HAS_OUTPUT_PREDICATE
                    else:
                        raise ValueError(f"Unsupported GO assay aspect {resolved.namespace!r} for {go_term}")
                    edge_row = [None] * len(edge_header)
                    edge_row[subject_idx] = assay_id
                    edge_row[predicate_idx] = predicate
                    edge_row[object_idx] = resolved.canonical_id
                    if resolved.canonical_id != go_term:
                        if ORIGINAL_OBJECT_COLUMN not in edge_header:
                            raise ValueError("Assay GO replacement requires original_object in edge_header")
                        edge_row[edge_header.index(ORIGINAL_OBJECT_COLUMN)] = go_term
                    if relation_idx is not None:
                        edge_row[relation_idx] = predicate
                    if pks_idx is not None:
                        edge_row[pks_idx] = "infores:assay-metadata"
                    if knowledge_level_idx is not None:
                        edge_row[knowledge_level_idx] = "knowledge_assertion"
                    if agent_type_idx is not None:
                        edge_row[agent_type_idx] = "manual_agent"
                    edges.append(edge_row)

                # Assay → EC numbers (enzyme classification output)
                for ec_number in well.get("ec_number", []):
                    ec_id = f"{EC_PREFIX}{ec_number}"
                    edge_row = [None] * len(edge_header)
                    edge_row[subject_idx] = assay_id
                    edge_row[predicate_idx] = ASSAY_HAS_OUTPUT_PREDICATE
                    edge_row[object_idx] = ec_id
                    if relation_idx is not None:
                        edge_row[relation_idx] = ASSAY_OUTPUT_RELATION
                    if pks_idx is not None:
                        edge_row[pks_idx] = "infores:assay-metadata"
                    if knowledge_level_idx is not None:
                        edge_row[knowledge_level_idx] = "knowledge_assertion"
                    if agent_type_idx is not None:
                        edge_row[agent_type_idx] = "manual_agent"
                    edges.append(edge_row)

            elif test_type == "chemical":
                # Assay → ChEBI entities (substrate input)
                for chebi_id in well.get("chebi_id", []):
                    edge_row = [None] * len(edge_header)
                    edge_row[subject_idx] = assay_id
                    edge_row[predicate_idx] = ASSAY_HAS_INPUT_PREDICATE
                    edge_row[object_idx] = chebi_id
                    if relation_idx is not None:
                        edge_row[relation_idx] = ASSAY_INPUT_RELATION
                    if pks_idx is not None:
                        edge_row[pks_idx] = "infores:assay-metadata"
                    if knowledge_level_idx is not None:
                        edge_row[knowledge_level_idx] = "knowledge_assertion"
                    if agent_type_idx is not None:
                        edge_row[agent_type_idx] = "manual_agent"
                    edges.append(edge_row)

    return edges
