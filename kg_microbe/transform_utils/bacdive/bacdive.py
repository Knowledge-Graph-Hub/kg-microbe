"""
BacDive KG transform.

Input: any file in data/raw/ (that was downloaded by placing a URL in incoming.txt/yaml
and running `run.py download`.

Output: transformed data in data/raw/bacdive_strains.json:

Output these two files:
- nodes.tsv
- edges.tsv
"""

import csv
import hashlib
import json
import logging
import os
import re
from collections import Counter
from functools import cached_property, partial
from pathlib import Path
from typing import Dict, List, Optional, Union

import yaml
from tqdm import tqdm

from kg_microbe.transform_utils.bacdive import (
    clinical_categories,
    isolation_categories,
    ncit_category_claims,
    supplied_taxid_policy,
    taxonomy_evidence,
)
from kg_microbe.transform_utils.bacdive.ec_substrate_corrections import (
    AUDIT_FIELDS as EC_SUBSTRATE_AUDIT_FIELDS,
)
from kg_microbe.transform_utils.bacdive.ec_substrate_corrections import (
    AUDIT_FILE as EC_SUBSTRATE_AUDIT_FILE,
)
from kg_microbe.transform_utils.bacdive.ec_substrate_corrections import (
    POLICY_RELATIVE as EC_SUBSTRATE_POLICY,
)
from kg_microbe.transform_utils.bacdive.ec_substrate_corrections import (
    REQUIRED_INPUTS as EC_SUBSTRATE_INPUTS,
)
from kg_microbe.transform_utils.bacdive.ec_substrate_corrections import (
    prepare_corrections,
)
from kg_microbe.transform_utils.bacdive.emission import (
    DEPOSIT_CONFLICT_HEADER,
    RESOLUTION_COLLAPSED,
    RESOLUTION_SUPPRESSED,
    RESOLUTION_SUPPRESSED_NO_ANCESTRY,
    RESOLUTION_SUPPRESSED_WITHHELD,
    contested_deposit_description,
    deposit_conflict_rows,
    resolution_asserts_a_parent,
)
from kg_microbe.transform_utils.bacdive.emission import StrainProvenanceWriter as _StrainProvenanceWriter
from kg_microbe.transform_utils.bacdive.references import (
    item_publications,
    publication_doi,
    reference_dois,
    reference_key,
)
from kg_microbe.transform_utils.constants import (
    ACTIVITY_KEY,
    AGENT_TYPE_COLUMN,
    ANTIBIOGRAM,
    ANTIBIOTIC_RESISTANCE,
    API_X_COLUMN,
    ASSAY_KITS_FILE,
    ASSAY_PREFIX,
    ASSOCIATED_WITH,
    AUTOMATED_AGENT,
    BACDIVE,
    BACDIVE_API_BASE_URL,
    BACDIVE_ASSAY_PREDICATE,
    BACDIVE_DEPOSIT_CLAIMS_FILE,
    BACDIVE_ENVIRONMENT_CATEGORY,
    BACDIVE_GROWTH_MEDIUM_CLASS,
    BACDIVE_ID_COLUMN,
    BACDIVE_MAPPING_CAS_RN_ID,
    BACDIVE_MAPPING_CHEBI_ID,
    BACDIVE_MAPPING_EC_ID,
    BACDIVE_MAPPING_FILE,
    BACDIVE_MAPPING_KEGG_ID,
    BACDIVE_MEDIUM_DICT,
    BACDIVE_PREFIX,
    BACDIVE_TMP_DIR,
    BIOSAFETY_LEVEL_PREDICATE,
    CAPABLE_OF,
    CAPABLE_OF_PREDICATE,
    CATEGORY_COLUMN,
    CELL_MORPHOLOGY,
    CHEBI_KEY,
    CHEBI_NODES_FILE,
    CHEBI_PREFIX,
    CLASS,
    CLOSE_MATCH_PREDICATE,
    CLOSE_MATCH_RELATION,
    COLONY_MORPHOLOGY,
    COMPOUND_PREFIX,
    COMPOUND_PRODUCTION,
    CULTURE_AND_GROWTH_CONDITIONS,
    CULTURE_GROWTH,
    CULTURE_LINK,
    CULTURE_MEDIUM,
    CULTURE_NAME,
    CURIE_COLUMN,
    CUSTOM_CURIES_YAML_FILE,
    DESCRIPTION_COLUMN,
    DOES_NOT_GROW_IN,
    DOMAIN,
    DSM_NUMBER,
    DSM_NUMBER_COLUMN,
    EC_CATEGORY,
    EC_KEY,
    EC_PREFIX,
    ENZYME_TO_SUBSTRATE_EDGE,
    ENZYMES,
    EXACT_MATCH,
    EXTERNAL_LINKS,
    EXTERNAL_LINKS_CULTURE_NUMBER,
    EXTERNAL_LINKS_CULTURE_NUMBER_COLUMN,
    FAMILY,
    FATTY_ACID_PROFILE,
    FULL_SCIENTIFIC_NAME,
    GENERAL,
    GENERAL_DESCRIPTION,
    GENUS,
    HALOPHILY,
    HAS_ATTRIBUTE_PREDICATE,
    HAS_ATTRIBUTE_RELATION,
    HAS_INPUT_RELATION,
    HAS_PHENOTYPE,
    HAS_PHENOTYPE_PREDICATE,
    ID_COLUMN,
    IN_TAXON_PREDICATE,
    IN_TAXON_RELATION,
    INFERRED_SUBCLASS_RELATION,
    INTERACTS_WITH_RELATION,
    IS_GROWN_IN,
    ISOLATION,
    ISOLATION_COLUMN,
    ISOLATION_SAMPLING_ENV_INFO,
    ISOLATION_SOURCE_CATEGORIES,
    ISOLATION_SOURCE_CATEGORIES_COLUMN,
    ISOLATION_SOURCE_CATEGORY,
    ISOLATION_SOURCE_PREFIX,
    KEYWORDS,
    KEYWORDS_COLUMN,
    KNOWLEDGE_ASSERTION,
    KNOWLEDGE_LEVEL_COLUMN,
    LOCATION_OF,
    LPSN,
    MANUAL_AGENT,
    MATCHING_LEVEL,
    MEDIADIVE_MEDIUM_PREFIX,
    MEDIADIVE_REST_API_BASE_URL,
    MEDIADIVE_URL_COLUMN,
    MEDIUM_CATEGORY,
    MEDIUM_ID_COLUMN,
    MEDIUM_KEY,
    MEDIUM_LABEL_COLUMN,
    MEDIUM_URL_COLUMN,
    METABOLITE_CATEGORY,
    METABOLITE_CHEBI_KEY,
    METABOLITE_KEY,
    METABOLITE_MAPPING_FILE,
    METABOLITE_PRODUCTION,
    METABOLITE_TESTS,
    METABOLITE_UTILIZATION,
    MORPHOLOGY,
    MORPHOLOGY_CELL_MORPHOLOGY_COLUMN,
    MORPHOLOGY_COLONY_MORPHOLOGY_COLUMN,
    MORPHOLOGY_MULTICELLULAR_MORPHOLOGY_COLUMN,
    MORPHOLOGY_MULTIMEDIA_COLUMN,
    MORPHOLOGY_PIGMENTATION_COLUMN,
    MULTICELLULAR_MORPHOLOGY,
    MULTIMEDIA,
    MUREIN,
    NAME_COLUMN,
    NAME_TAX_CLASSIFICATION,
    NCBI_CATEGORY,
    NCBI_TO_ISOLATION_SOURCE_EDGE,
    NCBI_TO_MEDIUM_EDGE,
    NCBI_TO_MEDIUM_NEGATIVE_EDGE,
    NCBI_TO_METABOLITE_RESISTANCE_EDGE,
    NCBI_TO_METABOLITE_SENSITIVITY_EDGE,
    NCBITAXON_DESCRIPTION_COLUMN,
    NCBITAXON_ID,
    NCBITAXON_ID_COLUMN,
    NCBITAXON_NODES_FILE,
    NCBITAXON_PREFIX,
    NUTRITION_TYPE,
    OBJECT_COLUMN,
    OBSERVATION,
    ONTOLOGIES,
    ORDER,
    ORIGINAL_OBJECT_COLUMN,
    OXYGEN_TOLERANCE,
    PHENOTYPIC_CATEGORY,
    PHYLUM,
    PHYSIOLOGY_AND_METABOLISM,
    PIGMENTATION,
    PREDICATE_COLUMN,
    PREDICTION,
    PRIMARY_KNOWLEDGE_SOURCE_COLUMN,
    PRODUCES_PREDICATE,
    PRODUCES_RELATION,
    PRODUCTION_KEY,
    PROVIDED_BY_COLUMN,
    PROVISIONAL_GENUS_PREFIX,
    PROVISIONAL_SPECIES_PREFIX,
    PUBLICATIONS_COLUMN,
    RDFS_SUBCLASS_OF,
    RELATION_COLUMN,
    RESISTANCE_KEY,
    RISK_ASSESSMENT,
    RISK_ASSESSMENT_COLUMN,
    SAFETY_INFO,
    SAME_AS_COLUMN,
    SAME_AS_PREDICATE,
    SENSITIVITY_KEY,
    SPECIES,
    SPORE_FORMATION,
    SPORULATION_COLUMN,
    STRAIN,
    STRAIN_DESIGNATION,
    STRAIN_PREFIX,
    SUBCLASS_PREDICATE,
    SUBJECT_COLUMN,
    SYNONYM,
    SYNONYM_COLUMN,
    SYNONYMS,
    TOLERANCE,
    TRANSLATION_TABLE_FOR_IDS,
    TRANSLATION_TABLE_FOR_LABELS,
    TYPE_STRAIN,
    UTILIZATION_ACTIVITY,
    UTILIZATION_TYPE_TESTED,
    XREF_COLUMN,
)
from kg_microbe.transform_utils.transform import Transform
from kg_microbe.utils.atomic_io import atomic_write
from kg_microbe.utils.chemical_mapping_utils import ChemicalMappingLoader
from kg_microbe.utils.dummy_tqdm import DummyTqdm
from kg_microbe.utils.ingredient_identity import ingredient_mapping_allowed
from kg_microbe.utils.isolation_source_mapping_utils import (
    STUB_ONTOLOGY_CATEGORY,
    STUB_ONTOLOGY_PREFIXES,
    load_isolation_source_mappings,
    normalize_isolation_source_label,
)
from kg_microbe.utils.lpsn_utils import resolve_accepted_records
from kg_microbe.utils.mapping_file_utils import (
    _build_metpo_tree,
    load_assay_kit_mappings,
    load_metpo_enzyme_mappings,
    load_metpo_mappings,
    load_metpo_metabolite_production_mappings,
    load_metpo_metabolite_utilization_mappings,
    uri_to_curie,
)
from kg_microbe.utils.ontology_utils import (
    OntologyDbUnavailableError,
    get_ncbitaxon_adapter,
    resolve_adapter,
)

# Note: get_label and search_by_label are imported lazily in fallback methods
from kg_microbe.utils.pandas_utils import drop_duplicates
from kg_microbe.utils.string_coding import remove_nextlines
from kg_microbe.utils.tsv_io import tsv_writer

# Anitibiotic resistance
if Path(METABOLITE_MAPPING_FILE).is_file():
    with open(METABOLITE_MAPPING_FILE, "r") as f:
        METABOLITE_MAP = json.load(f)
else:
    METABOLITE_MAP = {}

# Initialize logger
logger = logging.getLogger(__name__)

CHEMICAL_IDENTITY_CONFLICTS_FILE = "chemical_identity_conflicts.jsonl"
POLYMYXIN_CONFLICT_DESCRIPTION = (
    "Source-local BacDive material: the supplied CHEBI:8309 identifier denotes polymyxin B1, "
    "but the source calls it polymyxin b. External identity is unresolved; neither B1 nor "
    "the B1/B2 mixture is inferred. Original source context is retained in chemical_identity_conflicts.jsonl."
)

#: Single deterministic lookup from emitted BacDive predicate to relation (#431).
#: Native METPO/MICRO predicates self-map in ``relation_for_predicate`` so negated
#: METPO predicates never pair with affirmative RO relations (e.g. ``RO:0002215``).
BACDIVE_PREDICATE_TO_RELATION: Dict[str, str] = {
    HAS_PHENOTYPE_PREDICATE: HAS_PHENOTYPE,
    HAS_ATTRIBUTE_PREDICATE: HAS_ATTRIBUTE_RELATION,
    CAPABLE_OF_PREDICATE: CAPABLE_OF,
    PRODUCES_PREDICATE: PRODUCES_RELATION,
    "biolink:interacts_with": INTERACTS_WITH_RELATION,
    NCBI_TO_ISOLATION_SOURCE_EDGE: LOCATION_OF,
    BIOSAFETY_LEVEL_PREDICATE: ASSOCIATED_WITH,
    NCBI_TO_METABOLITE_RESISTANCE_EDGE: ASSOCIATED_WITH,
    NCBI_TO_METABOLITE_SENSITIVITY_EDGE: ASSOCIATED_WITH,
    ENZYME_TO_SUBSTRATE_EDGE: HAS_INPUT_RELATION,
    IN_TAXON_PREDICATE: IN_TAXON_RELATION,
    CLOSE_MATCH_PREDICATE: CLOSE_MATCH_RELATION,
    SAME_AS_PREDICATE: EXACT_MATCH,
    SUBCLASS_PREDICATE: RDFS_SUBCLASS_OF,
}


def relation_for_predicate(predicate: str) -> str:
    """Return the deterministic edge relation for a BacDive predicate (#431)."""
    if not isinstance(predicate, str) or not predicate:
        raise ValueError(f"BacDive edge predicate must be a non-empty string, got {predicate!r}")
    if predicate.startswith(("METPO:", "MICRO:")):
        return predicate
    try:
        return BACDIVE_PREDICATE_TO_RELATION[predicate]
    except KeyError as exc:
        raise ValueError(f"No BacDive relation mapping defined for predicate {predicate!r}") from exc


class BacDiveTransform(Transform):
    """Template for how the transform class would be designed."""

    #: Reads ``ontologies/ncbitaxon_nodes.tsv`` and ``ontologies/chebi_nodes.tsv``
    #: via NCBITAXON_NODES_FILE / CHEBI_NODES_FILE. Undeclared until #1035: the
    #: path lives in constants.py, so the cross-transform guard never saw it.
    TRANSFORM_INPUTS = ("ontologies",)

    DATA_INPUTS = (
        "mappings/isolation_source_to_ontology.tsv",
        "mappings/kgmicrobe_unified_entity_mappings.sssom.tsv.gz",
        EC_SUBSTRATE_POLICY,
        isolation_categories.POLICY_RELATIVE,
        clinical_categories.POLICY_RELATIVE,
        ncit_category_claims.POLICY_RELATIVE,
        supplied_taxid_policy.POLICY_RELATIVE,
    )
    REQUIRED_CONSUMED_INPUTS = (
        EC_SUBSTRATE_INPUTS
        + isolation_categories.REQUIRED_INPUTS
        + clinical_categories.REQUIRED_INPUTS
        + ncit_category_claims.REQUIRED_INPUTS
        + (isolation_categories.RAW_INPUT,)
        + (supplied_taxid_policy.ROLE,)
    )
    REQUIRED_AUDIT_FILES = (
        EC_SUBSTRATE_AUDIT_FILE,
        isolation_categories.AUDIT_FILE,
        clinical_categories.AUDIT_FILE,
        ncit_category_claims.AUDIT_FILE,
        taxonomy_evidence.AUDIT_FILE,
    )
    OPTIONAL_RAW_CONSUMED_INPUTS = taxonomy_evidence.OPTIONAL_RAW_INPUTS

    def begin_consumed_inputs(self):
        """Reset source-local claim state only when starting a genuine producer run."""
        super().begin_consumed_inputs()
        self._ncit_category_claim_guard = None
        self.ncbitaxon_fallback_cache = {}
        self._taxonomy_evidence_guard = None
        self._ontology_dependency_declarations = None
        self._lpsn_stats = {"matched": 0, "unmatched": 0, "ambiguous": 0}
        self._ncbitaxon_ancestor_cache = {}
        self._ncbitaxon_ancestry_failures = set()
        self._ncit_claim_output_ready = False
        self._ncit_claim_graph_quoting = csv.QUOTE_MINIMAL

    def finalize(self, *, file_prefix="", fresh_run=False):
        """Record the canonical TSV dialect only after successful source publication."""
        result = super().finalize(file_prefix=file_prefix, fresh_run=fresh_run)
        self._ncit_claim_graph_quoting = csv.QUOTE_NONE
        return result

    @property
    def producer_native_inputs(self):
        """Retain mandatory native claim evidence even for genuinely zero-target runs."""
        if self._ncit_category_claim_guard is None:
            raise ValueError("BacDive finite NCIT claims were not prepared")
        if self._taxonomy_evidence_guard is None:
            raise ValueError("BacDive taxonomy evidence was not prepared")
        return {**self._ncit_category_claim_guard.contract, "taxonomy": self._taxonomy_evidence_guard.contract}

    @producer_native_inputs.setter
    def producer_native_inputs(self, recorded):
        """Restore a fresh-instance repeat only after an actual native/audit/graph rejoin."""
        if self._ncit_category_claim_guard is not None and self.producer_native_inputs != recorded:
            raise ValueError("BacDive finite NCIT claims differ from the original producer run")
        if self._ncit_category_claim_guard is not None:
            self.verify_native_inputs()
        ncit_contract, taxonomy_contract = taxonomy_evidence.split_native_contract(recorded)
        self._ncit_category_claim_guard = ncit_category_claims.verify_recorded(
            ncit_contract, self.consumed_input_snapshots, self.input_base_dir, self.output_dir
        )
        self._taxonomy_evidence_guard = taxonomy_evidence.verify_recorded(
            taxonomy_contract,
            self.consumed_input_snapshots,
            self.input_base_dir,
            self.output_dir,
            optional_state=self.optional_consumed_inputs["inputs"].get(taxonomy_evidence.GSS_ROLE),
            admission=self._ncit_category_claim_guard.admission,
            ontology_dependencies=self.ontology_dependency_declarations,
        )
        self._ncit_claim_output_ready = True
        self._ncit_claim_graph_quoting = csv.QUOTE_NONE

    @property
    def ontology_dependency_declarations(self):
        """Expose only the actual source-finalizer dependency proof, never constructor label membership."""
        return getattr(self, "_ontology_dependency_declarations", None)

    def bind_ontology_dependency_declarations(self, child):
        """Retain the exact ontology inventory that licenses the source finalizer's declaration exception."""
        existing = self.ontology_dependency_declarations
        if existing is not None:
            existing.verify(metadata_only=True)
            if existing.contract != child.contract:
                raise ValueError("BacDive original ontology dependency declaration proof changed")
            child = existing
        self._ontology_dependency_declarations = child
        guard = getattr(self, "_taxonomy_evidence_guard", None)
        if guard is not None:
            guard.bind_ontology_dependencies(child)

    def verify_native_inputs(self, *, byte_verified=False, output_dir=None):
        """Keep native roles and lossless source-claim dispositions fixed through publication."""
        del byte_verified
        if self._ncit_category_claim_guard is None:
            raise ValueError("BacDive finite NCIT claims were not prepared")
        self._ncit_category_claim_guard.verify(
            self.consumed_input_snapshots,
            output_dir=(output_dir or self.output_dir) if self._ncit_claim_output_ready else None,
            quoting=csv.QUOTE_NONE if output_dir is not None else self._ncit_claim_graph_quoting,
            output_ready=self._ncit_claim_output_ready,
        )
        if self._taxonomy_evidence_guard is None:
            raise ValueError("BacDive taxonomy evidence was not prepared")
        self._taxonomy_evidence_guard.verify(
            self.consumed_input_snapshots,
            output_dir=(output_dir or self.output_dir) if self._taxonomy_evidence_guard.outputs_ready else None,
            quoting=csv.QUOTE_NONE if output_dir is not None else self._ncit_claim_graph_quoting,
            finalized=output_dir is not None or self._ncit_claim_graph_quoting == csv.QUOTE_NONE,
        )

    @classmethod
    def verify_recorded_native_inputs(cls, report, report_path, *, admission=None):
        """Enforce native cohort conservation during read-only merge admission."""
        if report_path is None or not report.get("raw_input_directory"):
            raise ValueError("BacDive finite NCIT claims require their completion location and raw directory")
        contract = report.get("producer_native_inputs")
        raw = contract.get("raw_locator") if isinstance(contract, dict) else None
        if (
            not isinstance(raw, str)
            or not Path(raw).is_absolute()
            or str(Path(raw).resolve()) != report["raw_input_directory"]
        ):
            raise ValueError("BacDive finite NCIT claims require their original raw locator")
        ncit_contract, taxonomy_contract = taxonomy_evidence.split_native_contract(contract)
        ncit_guard = ncit_category_claims.verify_recorded(
            ncit_contract,
            report.get("consumed_inputs", {}),
            raw,
            Path(report_path).parent,
            members=report.get("members", {}),
            admission=admission,
        )
        from kg_microbe.utils.ontology_dependency_declarations import OntologyDependencyDeclarations
        from kg_microbe.utils.source_finalization import SourceFinalizationRequired

        if not isinstance(report.get("ontology_dependency_declarations"), dict):
            raise SourceFinalizationRequired("BacDive original ontology dependency declaration proof is missing")

        dependency = OntologyDependencyDeclarations(
            Path(report_path).parent.parent / ONTOLOGIES,
            admission=ncit_guard.admission,
            recorded=report.get("ontology_dependency_declarations"),
            recorded_inputs=report.get("inputs"),
        )
        return taxonomy_evidence.verify_recorded(
            taxonomy_contract,
            report.get("consumed_inputs", {}),
            raw,
            Path(report_path).parent,
            optional_state=report.get("optional_consumed_inputs", {}).get("inputs", {}).get(taxonomy_evidence.GSS_ROLE),
            members=report.get("members", {}),
            admission=ncit_guard.admission,
            ontology_dependencies=dependency,
        ).admission

    def _scoped_isolation_leaf(self, index, category, field, value, *, record, ncit_audit_writer, **clinical):
        """Compose finite leaf rules without filtering or renumbering PRIDE/clinical source groups."""
        if self._ncit_category_claim_guard.emit(
            self,
            index,
            category,
            field,
            value,
            record=record,
            organism_id=clinical["organism_id"],
            node_writer=clinical["node_writer"],
            edge_writer=clinical["edge_writer"],
            audit_writer=ncit_audit_writer,
        ):
            return True
        return clinical_categories.emit_occurrence(self, index, category, field, value, **clinical)

    def __init__(
        self,
        input_dir: Optional[Path] = None,
        output_dir: Optional[Path] = None,
    ):
        """Instantiate part."""
        source_name = BACDIVE
        super().__init__(source_name, input_dir, output_dir)
        # Extend edge schema with `value`/`unit` for quantitative provenance
        # (e.g. antibiogram zone-of-inhibition diameter in mm).
        self.edge_header = self.edge_header + ["value", "unit", PUBLICATIONS_COLUMN, ORIGINAL_OBJECT_COLUMN]
        self.knowledge_source = "infores:bacdive"  # InforES standard knowledge source
        self.ncbi_impl = get_ncbitaxon_adapter()

        # Initialize ontology adapters for reuse

        self.bacdive_metpo_mappings = load_metpo_mappings("bacdive keyword synonym")
        self.bacdive_metpo_tree = _build_metpo_tree()
        self.metpo_metabolite_utilization_mappings = load_metpo_metabolite_utilization_mappings()
        self.metpo_metabolite_production_mappings = load_metpo_metabolite_production_mappings()
        self.metpo_enzyme_mappings = load_metpo_enzyme_mappings()
        try:
            self.assay_kit_mappings = load_assay_kit_mappings(Path(self.input_base_dir) / ASSAY_KITS_FILE.name)
        except FileNotFoundError:
            logger.warning(
                "Assay metadata file not found. Assay generation will be skipped. "
                "Run 'poetry run kg download' to download it."
            )
            self.assay_kit_mappings = {}

        # Build reverse index for O(1) METPO mapping lookups
        self.metpo_iri_to_mapping = self._build_metpo_iri_index()

        # Assay data will be fetched and processed in run() to generate nodes and edges
        self.assay_raw_data: Optional[dict] = None  # Raw JSON from assay_kits_simple.json
        self.assay_nodes_generated: Optional[List] = None  # Generated assay node rows
        self.assay_edges_generated: Optional[List] = None  # Generated assay→entity edge rows
        self.assay_target_nodes_generated: Optional[List] = None
        self.go_authority = None  # Validated once, before assay output is opened.

        # LPSN name → record_no index, loaded from data/raw/lpsn_gss.csv when
        # present. Used to emit kgmicrobe.strain:bacdive_<id> →
        # biolink:subclass_of → lpsn:<record_no> for every strain whose LPSN block names an
        # exactly-known LPSN species. Silent skip on missing CSV so a fresh
        # checkout that hasn't downloaded LPSN still runs the BacDive
        # transform cleanly.
        self.lpsn_name_index = self._load_lpsn_name_index()
        # Track cross-ref outcomes for the end-of-run summary.
        self._lpsn_stats = {"matched": 0, "unmatched": 0, "ambiguous": 0}

        # Load NCBITaxon labels from ontologies transform output (fast TSV lookup).
        # NOTE: This depends on TSV files produced by the ontologies transform being present.
        # If the required files are missing, _load_ncbitaxon_labels() will silently skip loading,
        # and self.ncbitaxon_labels and self.ncbitaxon_name_to_id will remain empty.
        self.ncbitaxon_labels: Dict[str, str] = {}  # {ncbitaxon_id: label}
        self.ncbitaxon_name_to_id: Dict[str, str] = {}  # {label: ncbitaxon_id} for reverse lookup
        self.ncbitaxon_synonyms: Dict[str, frozenset] = {}  # {ncbitaxon_id: frozenset(lowercased synonyms)}
        self.ncbitaxon_fallback_cache: Dict[tuple, Optional[str]] = {}  # Exact rank-selector inputs per run
        self._ncbitaxon_rank_cache: Dict[str, Optional[str]] = {}  # {ncbitaxon_id: rank_name}
        self._ncbitaxon_ancestor_cache: Dict[str, frozenset] = {}  # {ncbitaxon_id: proper is_a ancestors}
        self._ncbitaxon_ancestry_failures: set = set()  # taxa whose ancestry could not be read (#897)
        self._load_ncbitaxon_labels()

        # Load CHEBI categories from ontologies transform output (for category alignment).
        # This ensures BacDive uses the same categories as the ontologies transform,
        # preventing multi-category issues during merge (e.g., ChemicalEntity|SmallMolecule).
        self.chebi_categories: Dict[str, str] = {}  # {chebi_id: category}
        self._load_chebi_categories()

        # Initialize unified chemical mapping loader for ChEBI lookups.
        # This replaces the old metabolite_mapping.json-based reverse lookups.
        try:
            self.chemical_loader = ChemicalMappingLoader()
        except FileNotFoundError:
            logger.warning(
                "Unified chemical mappings file not found. Falling back to legacy METABOLITE_MAP for chemical lookups."
            )
            self.chemical_loader = None

        # Load curated BacDive isolation-source → ontology mappings.
        # Only high-confidence / manually-curated rows are honored; auto-generated
        # lexical close-matches are dropped by the loader. Family-mismatched rows
        # (units→anatomy, facilities→substrates, etc.) are also rejected. See
        # kg_microbe/utils/isolation_source_mapping_utils.py for the policy.
        self.isolation_source_mappings: Dict[str, tuple] = load_isolation_source_mappings()
        self._validate_isolation_source_target_prefixes()

        # Load BacDive phenotype-field → METPO-parent routing.
        # Each row says: when processing this BacDive value blob, walk the
        # METPO tree starting from this parent class to resolve the
        # phenotype value. Previously these were 7 inline calls hardcoded
        # at the call site; consolidating to a TSV makes the routing
        # auditable and curatable without code edits.
        repo_root = Path(__file__).resolve().parents[3]
        self.phenotype_routing: List[Dict[str, str]] = self._load_phenotype_routing(
            repo_root / "mappings" / "bacdive_phenotype_routing.tsv"
        )
        # Same pattern for the small pathogenicity (risk_assessment subkey)
        # → METPO host-class table.
        self.pathogenicity_mappings: Dict[str, tuple] = self._load_pathogenicity_mappings(
            repo_root / "mappings" / "bacdive_pathogenicity_to_metpo.tsv"
        )

    @staticmethod
    def _load_phenotype_routing(path: Path) -> List[Dict[str, str]]:
        """
        Load the BacDive phenotype-field → METPO-parent routing table.

        Each row defines a single ``_process_phenotype_by_metpo_parent``
        invocation. The ``bacdive_json_path`` column is curator-facing
        documentation and is not consumed by the call.
        """
        rows: List[Dict[str, str]] = []
        if not path.is_file():
            return rows
        with path.open("r", newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                metpo_id = (row.get("metpo_parent_id") or "").strip()
                field = (row.get("bacdive_field") or "").strip()
                if metpo_id and field:
                    rows.append(
                        {
                            "bacdive_field": field,
                            "metpo_parent_id": metpo_id,
                            "metpo_parent_label": (row.get("metpo_parent_label") or "").strip(),
                            "bacdive_json_path": (row.get("bacdive_json_path") or "").strip(),
                        }
                    )
        return rows

    @staticmethod
    def _load_pathogenicity_mappings(path: Path) -> Dict[str, tuple]:
        """Load the pathogenicity-subkey → (METPO id, label) mapping table."""
        mappings: Dict[str, tuple] = {}
        if not path.is_file():
            return mappings
        with path.open("r", newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                key = (row.get("bacdive_pathogenicity_field") or "").strip()
                metpo_id = (row.get("metpo_object_id") or "").strip()
                label = (row.get("metpo_object_label") or "").strip()
                if key and metpo_id:
                    mappings[key] = (metpo_id, label)
        return mappings

    def _validate_isolation_source_target_prefixes(self) -> None:
        """
        Fail fast if a trusted isolation-source mapping has no node source.

        Every trusted mapping target prefix must be either loaded by the
        ontologies transform or in STUB_ONTOLOGY_PREFIXES; otherwise the
        emitted edge would point at a non-existent node in the merged graph.

        BacDive's emit path writes the mapped CURIE directly as the edge
        subject. For that to land cleanly in the merged graph, *something* has
        to supply a node for that CURIE — either the ontologies transform (if
        the prefix is in ONTOLOGIES_MAP) or BacDive itself (if the prefix is in
        STUB_ONTOLOGY_PREFIXES, in which case the emit path writes a thin
        node row per occurrence).

        Codex adversarial review #558 found 21 trusted mappings whose targets
        had neither node source (mesh:*, NCIT:*, GENEPIO:*, FAO:*, BTO:*,
        SNOMED:*), creating dangling references in the merged graph. The
        STUB_ONTOLOGY_PREFIXES set has been extended to cover those, and this
        check enforces the invariant going forward — any future curator who
        adds a row with a new ontology prefix gets a clear, fail-fast error
        instead of silently creating dangling edges.
        """
        from kg_microbe.transform_utils.ontologies.ontologies_transform import ONTOLOGIES_MAP

        loaded_prefixes = {k.upper() for k in ONTOLOGIES_MAP}
        loaded_prefixes.update(k for k in ONTOLOGIES_MAP)  # also accept lowercase
        loaded_prefixes.add("NCBITaxon")  # canonical-case alias for ncbitaxon
        permitted = loaded_prefixes | {p.upper() for p in STUB_ONTOLOGY_PREFIXES} | set(STUB_ONTOLOGY_PREFIXES)

        bad: Dict[str, List[str]] = {}
        for label, mapping_value in self.isolation_source_mappings.items():
            curie = mapping_value[0]
            prefix = curie.split(":", 1)[0] if ":" in curie else ""
            if not prefix:
                continue
            if prefix not in permitted and prefix.upper() not in permitted:
                bad.setdefault(prefix, []).append(f"{label!r}→{curie}")

        if bad:
            details = "; ".join(
                f"{prefix} ({len(rows)} mapping(s); examples: {', '.join(rows[:3])})"
                for prefix, rows in sorted(bad.items())
            )
            raise RuntimeError(
                "BacDive isolation_source_to_ontology.tsv contains trusted mappings "
                "whose target prefix is neither loaded by the ontologies transform "
                "nor in STUB_ONTOLOGY_PREFIXES. These would create dangling node "
                f"references in the merged graph: {details}. "
                "Fix: add the prefix to ONTOLOGIES_MAP (in "
                "kg_microbe/transform_utils/ontologies/ontologies_transform.py) if "
                "it is a real OBO ontology you want loaded, or add it to "
                "STUB_ONTOLOGY_PREFIXES (in "
                "kg_microbe/utils/isolation_source_mapping_utils.py) if BacDive "
                "should emit a thin stub node per occurrence."
            )

    def _build_metpo_iri_index(self) -> Dict[str, dict]:
        """
        Build reverse index from IRI to mapping info for O(1) lookup.

        Eliminates O(n) search through bacdive_metpo_mappings in
        _build_keyword_map_from_record() (previously at line 705).

        Returns:
            Dictionary mapping IRI (CURIE) to mapping metadata

        """
        iri_index = {}
        for _synonym, map_info in self.bacdive_metpo_mappings.items():
            iri = map_info.get("curie")
            if iri:
                iri_index[iri] = map_info
        return iri_index

    def _lookup_chebi_by_name(self, name: str) -> Optional[str]:
        """
        Look up ChEBI ID by chemical name using unified chemical mappings.

        Falls back to legacy METABOLITE_MAP reverse lookup if the unified
        loader is unavailable or returns no result.

        :param name: Chemical/metabolite name to look up
        :return: ChEBI ID (e.g., "CHEBI:12345") or None if not found
        """
        # Try unified chemical mappings first
        if self.chemical_loader is not None:
            result = self.chemical_loader.find_chebi_by_name(name)
            if result and ingredient_mapping_allowed(name, result):
                return result

        # Fall back to legacy METABOLITE_MAP reverse lookup
        for key, value in METABOLITE_MAP.items():
            if value == name and ingredient_mapping_allowed(name, key):
                return key
        return None

    def _load_lpsn_name_index(self) -> Dict[str, list]:
        """
        Load ``data/raw/lpsn_gss.csv`` into ``{full_name: [record_no, ...]}``.

        The GSS CSV isn't shipped in the repo (LPSN download requires a
        free account) so absence is expected and non-fatal — we log
        and return an empty dict, and the LPSN cross-ref emission
        becomes a no-op. Fast enough (~34K rows) that no dedicated
        cache is needed.
        """
        lpsn_csv = Path(self.input_base_dir) / "lpsn_gss.csv"
        if not lpsn_csv.is_file():
            logger.info(
                "LPSN GSS CSV not found at %s — BacDive → LPSN cross-refs skipped. "
                "Download the GSS CSV from https://lpsn.dsmz.de/downloads and place "
                "it at data/raw/lpsn_gss.csv to enable.",
                lpsn_csv,
            )
            return {}
        name_index: Dict[str, list] = {}
        gss_rows: Dict[str, dict] = {}
        with open(lpsn_csv, newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                record_no = (row.get("record_no") or "").strip()
                if not record_no:
                    continue
                # Collected before the name check so the resolver sees every
                # record, exactly as microbedecoder passes it. Both callers share
                # one walk (#746); feeding it different subsets would let a chain
                # hopping through a nameless record resolve for one transform and
                # dead-end for the other. No GSS row is nameless today, so this
                # is fragility rather than a live difference.
                gss_rows[record_no] = row
                genus = (row.get("genus_name") or "").strip()
                sp = (row.get("sp_epithet") or "").strip()
                subsp = (row.get("subsp_epithet") or "").strip()
                # Assemble the same scientific-name form BacDive's LPSN
                # block reports (`species` field): "Genus species [subspecies]".
                full_name = " ".join(p for p in (genus, sp, subsp) if p)
                if not full_name:
                    continue
                name_index.setdefault(full_name, []).append(record_no)
        accepted = resolve_accepted_records(gss_rows)
        repointed = 0
        for full_name, record_nos in name_index.items():
            remapped = [accepted.get(no, no) for no in record_nos]
            repointed += sum(1 for before, after in zip(record_nos, remapped, strict=True) if before != after)
            name_index[full_name] = list(dict.fromkeys(remapped))
        logger.info(
            "LPSN name index loaded: %d distinct names for BacDive cross-refs "
            "(%d re-pointed from a synonym to its accepted name)",
            len(name_index),
            repointed,
        )
        return name_index

    @staticmethod
    def _strain_curie(bacdive_key: str) -> str:
        """
        Return the ``kgmicrobe.strain:bacdive_NNN`` CURIE for a BacDive record key.

        Every edge touching a BacDive strain must build its subject here.
        Composing a strain reference from ``BACDIVE_PREFIX`` alone yields
        ``bacdive:NNN``, which this transform never emits as a node row.

        :param bacdive_key: BacDive record ID as a string.
        :return: The strain CURIE used for the corresponding node row.
        """
        return STRAIN_PREFIX + BACDIVE_PREFIX.replace(":", "_") + bacdive_key

    def _lookup_lpsn(self, lpsn_block: dict, *, ordinal=None) -> Optional[str]:
        """
        Return the LPSN ``record_no`` for ``lpsn_block``, or None.

        BacDive's LPSN block reports the species-rank name in the
        ``species`` field (e.g. ``"Moraxella canis"``); subspecies rows
        add the epithet at the end. We match on ``species`` first
        because it's the cleanest form; only when it is blank do we use
        the first two tokens of ``full scientific name`` (stripping
        the HTML italics tags LPSN wraps around genus/species).
        """
        if ordinal is not None:
            guard = self._taxonomy_evidence_guard
            target = guard.lookup(ordinal, lpsn_block)
            lookup = guard.gss.lookup(lpsn_block)
            if guard.gss._names and lookup["candidate"]:
                status = "matched" if target else "ambiguous" if lookup["distinct_resolved_ids"] else "unmatched"
                self._lpsn_stats[status] += 1
            return target
        if not lpsn_block or not self.lpsn_name_index:
            return None
        # Prefer the plain species field.
        candidate = (lpsn_block.get("species") or "").strip()
        if not candidate:
            # Fallback: strip the HTML tags from full scientific name and
            # keep the first two words (genus + species). Authorities and
            # dates (e.g. "Jannes et al. 1993") sit past that, so slicing
            # is safe.
            raw = (lpsn_block.get("full scientific name") or "").strip()
            cleaned = re.sub(r"<[^>]+>", "", raw).strip()
            candidate = " ".join(cleaned.split()[:2]) if cleaned else ""
        if not candidate:
            return None

        hits = list(dict.fromkeys(self.lpsn_name_index.get(candidate, [])))
        if len(hits) == 1:
            self._lpsn_stats["matched"] += 1
            return hits[0]
        if not hits:
            self._lpsn_stats["unmatched"] += 1
        else:
            self._lpsn_stats["ambiguous"] += 1
        return None

    def _create_node_row(
        self,
        node_id: str,
        category: str,
        name: str,
        description: str = None,
        xref: str = None,
        synonym: str = None,
        same_as: str = None,
    ) -> list:
        """
        Create a properly formatted node row with all columns.

        Automatically populates the provided_by field with self.knowledge_source.

        :param node_id: Node ID (CURIE format)
        :param category: Biolink category
        :param name: Node name/label
        :param description: Optional description
        :param xref: Optional cross-references (pipe-separated string)
        :param synonym: Optional synonyms (pipe-separated string)
        :param same_as: Optional equivalent identifiers (pipe-separated string)
        :return: List representing a complete node row matching node_header
        """
        # Positions follow base Transform.node_header:
        # [id, category, name, description, xref, provided_by, synonym, deprecated, same_as]
        node_row = [None] * len(self.node_header)
        node_row[self.node_header.index(ID_COLUMN)] = node_id
        node_row[self.node_header.index(CATEGORY_COLUMN)] = category
        node_row[self.node_header.index(NAME_COLUMN)] = name
        node_row[self.node_header.index(DESCRIPTION_COLUMN)] = description
        node_row[self.node_header.index(XREF_COLUMN)] = xref
        node_row[self.node_header.index(PROVIDED_BY_COLUMN)] = self.knowledge_source
        node_row[self.node_header.index(SYNONYM_COLUMN)] = synonym
        node_row[self.node_header.index(SAME_AS_COLUMN)] = same_as
        return node_row

    def _write_medium_edges(self, organism_id, medium_id, growth, edge_writer):
        """
        Emit BacDive's recipe-class assertion separately from observed growth.

        A catalogue recipe denotes a medium class, not a particular culture batch.
        BacDive supplies this assertion; METPO supplies only the parent class.
        Keep positive/negative growth predicates and their metadata unchanged.
        """
        edge_writer.writerow(
            [
                medium_id,
                SUBCLASS_PREDICATE,
                BACDIVE_GROWTH_MEDIUM_CLASS,
                RDFS_SUBCLASS_OF,
                self.knowledge_source,
                KNOWLEDGE_ASSERTION,
                MANUAL_AGENT,
            ]
        )
        if not isinstance(growth, str):
            return
        if growth.lower() == "yes":
            predicate, relation = NCBI_TO_MEDIUM_EDGE, IS_GROWN_IN
        elif growth.lower() == "no":
            predicate, relation = NCBI_TO_MEDIUM_NEGATIVE_EDGE, DOES_NOT_GROW_IN
        else:
            return
        knowledge_level, agent_type = self._add_edge_metadata(predicate, relation, medium_id)
        edge_writer.writerow(
            [organism_id, predicate, medium_id, relation, self.knowledge_source, knowledge_level, agent_type]
        )

    def _load_ncbitaxon_labels(self):
        """
        Load NCBITaxon labels from ontologies transform output.

        This is much faster than querying the NCBITaxon SQLite database via OakLib
        for each record. Creates both id->label and label->id mappings.
        """
        ncbitaxon_nodes_file = NCBITAXON_NODES_FILE

        if ncbitaxon_nodes_file.exists():
            try:
                print("Loading NCBITaxon labels from ontologies transform output...")
                with open(ncbitaxon_nodes_file) as f:
                    header = f.readline().rstrip("\n").split("\t")
                    syn_col = header.index("synonym") if "synonym" in header else 6
                    for line in f:
                        parts = line.rstrip("\n").split("\t")
                        if len(parts) >= 3:
                            # KGX nodes.tsv columns: [0]=id, [1]=category, [2]=name, ...
                            node_id = parts[0]
                            name = parts[2]
                            if node_id.startswith("NCBITaxon:") and name:
                                self.ncbitaxon_labels[node_id] = name
                                # Also store reverse mapping (lowercase for case-insensitive search)
                                self.ncbitaxon_name_to_id[name.lower()] = node_id
                                if len(parts) > syn_col and parts[syn_col]:
                                    self.ncbitaxon_synonyms[node_id] = frozenset(
                                        s.strip().lower() for s in parts[syn_col].split("|") if s.strip()
                                    )
                print(f"  Loaded {len(self.ncbitaxon_labels)} NCBITaxon labels")
            except Exception as e:
                print(f"Warning: Could not load NCBITaxon labels: {e}")
        else:
            print(f"Warning: NCBITaxon nodes file not found at {ncbitaxon_nodes_file}")
            print("  Will fall back to OakLib queries (slower)")

    def _load_chebi_categories(self):
        """
        Load CHEBI categories from ontologies transform output.

        This ensures BacDive uses the same categories assigned by the ontologies transform,
        preventing multi-category conflicts during merge (e.g., ChemicalEntity|SmallMolecule).
        Falls back to METABOLITE_CATEGORY if CHEBI ID not found in ontologies.
        """
        chebi_nodes_file = CHEBI_NODES_FILE

        if chebi_nodes_file.exists():
            try:
                print("Loading CHEBI categories from ontologies transform output...")
                with open(chebi_nodes_file) as f:
                    f.readline()  # skip header
                    for line in f:
                        parts = line.strip().split("\t")
                        if len(parts) >= 2:
                            # KGX nodes.tsv columns: [0]=id, [1]=category, [2]=name, ...
                            node_id = parts[0]
                            category = parts[1]
                            if node_id.startswith("CHEBI:") and category:
                                self.chebi_categories[node_id] = category
                print(f"  Loaded {len(self.chebi_categories)} CHEBI categories")
            except Exception as e:
                print(f"Warning: Could not load CHEBI categories: {e}")
        else:
            print(f"Warning: CHEBI nodes file not found at {chebi_nodes_file}")
            print("  Will fall back to METABOLITE_CATEGORY (biolink:ChemicalEntity)")

    def _get_chebi_category(self, chebi_id: str) -> str:
        """
        Get the category for a CHEBI ID from preloaded categories.

        Args:
            chebi_id: CHEBI CURIE (e.g., "CHEBI:16828")

        Returns:
            The Biolink category for the CHEBI ID (e.g., "biolink:SmallMolecule"),
            or METABOLITE_CATEGORY (biolink:ChemicalEntity) if not found

        """
        return self.chebi_categories.get(chebi_id, METABOLITE_CATEGORY)

    def _generate_ec_substrate_rows(self, mappings: List[dict]) -> tuple[List[list], List[list]]:
        """Emit enzyme-substrate assertions, independently of assay-reagent predicates (#1078)."""
        edges, nodes = [], []
        seen_chebi = set()
        for mapping in mappings:
            ec_id = (mapping.get("EC_ID") or "").strip()
            chebi_id = (mapping.get("CHEBI_ID") or "").strip()
            if not ec_id or not chebi_id:
                continue
            fields = {
                SUBJECT_COLUMN: ec_id,
                PREDICATE_COLUMN: ENZYME_TO_SUBSTRATE_EDGE,
                OBJECT_COLUMN: chebi_id,
                RELATION_COLUMN: HAS_INPUT_RELATION,
                PRIMARY_KNOWLEDGE_SOURCE_COLUMN: self.knowledge_source,
                KNOWLEDGE_LEVEL_COLUMN: KNOWLEDGE_ASSERTION,
                AGENT_TYPE_COLUMN: MANUAL_AGENT,
            }
            edges.append([fields.get(column, "") for column in self.edge_header])
            if chebi_id not in seen_chebi:
                seen_chebi.add(chebi_id)
                nodes.append(
                    self._create_node_row(
                        chebi_id, self._get_chebi_category(chebi_id), (mapping.get("substrate") or "").strip()
                    )
                )
        return edges, nodes

    def _prepare_assay_outputs(self):
        """Validate GO and all assay references before opening graph outputs (#1079)."""
        if not self.assay_kit_mappings:
            return
        from kg_microbe.utils.go_authority import load_go_authority
        from kg_microbe.utils.mapping_file_utils import (
            generate_assay_entity_edges,
            generate_assay_entity_nodes,
            generate_assay_nodes,
        )

        self.go_authority = load_go_authority(Path(self.input_base_dir))
        if self.assay_raw_data is None:
            with (Path(self.input_base_dir) / ASSAY_KITS_FILE.name).open(encoding="utf-8") as stream:
                self.assay_raw_data = json.load(stream)
        self.assay_nodes_generated = generate_assay_nodes(
            self.assay_raw_data, self.node_header, provided_by=self.knowledge_source
        )
        self.assay_edges_generated = generate_assay_entity_edges(
            self.assay_raw_data, self.edge_header, go_authority=self.go_authority
        )
        self.assay_target_nodes_generated = generate_assay_entity_nodes(
            self.assay_raw_data, self.node_header, provided_by=self.knowledge_source, go_authority=self.go_authority
        )

    def _add_edge_metadata(self, predicate: str, relation: str, object_id: str) -> tuple[str, str]:
        """
        Return appropriate knowledge_level and agent_type for an edge.

        Direct BacDive observations retain manual-curation metadata, including:
        - Taxonomic assignments explicitly supplied in the native record
        - Phenotype data (experimental observations)
        - Growth media (observed growth conditions)
        - Metabolites (observed interactions)

        Args:
        ----
            predicate: The predicate for the edge (e.g., biolink:subclass_of)
            relation: The relation for the edge (e.g., rdfs:subClassOf)
            object_id: The object ID for the edge (e.g., NCBITaxon:1234)

        Returns:
        -------
            Tuple of (knowledge_level, agent_type)

        """
        # A computational fallback is not a directly reported native taxid.
        # Match the explicit derivation relation, not all subclass assertions.
        if relation == INFERRED_SUBCLASS_RELATION:
            return PREDICTION, AUTOMATED_AGENT
        return OBSERVATION, MANUAL_AGENT

    def _get_ncbitaxon_label(self, ncbitaxon_id: str) -> Optional[str]:
        """
        Look up the label for an NCBITaxon ID from preloaded labels.

        Falls back to OakLib query if not found in preloaded data.

        Args:
        ----
            ncbitaxon_id: NCBITaxon CURIE (e.g., "NCBITaxon:9606").

        Returns:
        -------
            The label for the NCBITaxon ID, or None if not found.

        """
        # Try fast dictionary lookup first
        label = self.ncbitaxon_labels.get(ncbitaxon_id)
        if label:
            return label
        # Fall back to OakLib if not in preloaded data
        from kg_microbe.utils.oak_utils import get_label

        return get_label(self.ncbi_impl, ncbitaxon_id)

    @staticmethod
    def _ncbitaxon_fallback_key(classification: dict) -> tuple:
        """Key the actual ordered rank searches, preserving missing/null/empty inputs (#1365)."""
        selectors = []
        for field in (SPECIES, GENUS, FAMILY, ORDER, CLASS, PHYLUM, DOMAIN):
            # Do not validate unused later ranks before an earlier successful lookup.
            value = json.dumps(classification.get(field), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            selectors.append((field, field in classification, value))
        return tuple(selectors)

    def _search_ncbitaxon_by_label(self, search_name: str) -> Optional[str]:
        """
        Search for an NCBITaxon ID by label using preloaded reverse mapping.

        Falls back to OakLib query if not found in preloaded data.

        Args:
        ----
            search_name: The taxon name to search for.

        Returns:
        -------
            The NCBITaxon ID if found, or None if not found.

        """
        # Try fast dictionary lookup first (case-insensitive)
        ncbitaxon_id = self.ncbitaxon_name_to_id.get(search_name.lower())
        if ncbitaxon_id:
            return ncbitaxon_id
        # Fall back to OakLib if not in preloaded data
        from kg_microbe.utils.oak_utils import search_by_label

        results = search_by_label(self.ncbi_impl, search_name, limit=1)
        return results[0] if results else None

    def _normalize_special_taxon_names(self, full_name: str) -> tuple[Optional[str], bool]:
        """
        Handle special taxonomic name patterns.

        Patterns handled:
        - "Rhizobiales (not further classified)" -> "Rhizobiales unclassified"
        - "Planctomycetia, not further classified" -> "Planctomycetia unclassified"
        - "Unidentified actinobacterium" -> "actinobacterium unclassified"

        Args:
        ----
            full_name: The full scientific name string

        Returns:
        -------
            Tuple of (normalized_name, is_special_case)
            - normalized_name: The taxon name to look up (e.g., "Rhizobiales", "Actinobacteria")
            - is_special_case: True if this was a special case pattern

        """
        # Pattern 1: "(not further classified)" or ", not further classified"
        # Extract the taxon name before these phrases
        not_classified_patterns = [
            r"^(.+?)\s*\(not further classified\)",  # Rhizobiales (not further classified)
            r"^(.+?),\s*not further classified",  # Planctomycetia, not further classified
        ]

        for pattern in not_classified_patterns:
            match = re.match(pattern, full_name, re.IGNORECASE)
            if match:
                taxon_name = match.group(1).strip()
                # Debug, not print: finalization and freshness checks rerun this parser (#1596).
                logger.debug("Detected '(not further classified)' pattern. Extracted taxon name: %s", taxon_name)
                return taxon_name, True

        # Pattern 2: "Unidentified [taxon]" -> "[taxon] unclassified"
        unidentified_match = re.match(r"^Unidentified\s+(.+?)$", full_name, re.IGNORECASE)
        if unidentified_match:
            taxon_name = unidentified_match.group(1).strip()
            logger.debug("Detected 'Unidentified [taxon]' pattern. Extracted taxon name: %s", taxon_name)
            return taxon_name, True

        return None, False

    # Common-noun → NCBI-taxon-label translations for BacDive's "Unidentified
    # [foo]" naming. BacDive uses singular bacterial common nouns (all lowercase),
    # but NCBI stores the class/phylum form. Keys are the singular common-noun;
    # values are ordered candidates to try against NCBITaxon label search.
    _UNIDENTIFIED_TAXON_MAP = {
        "actinobacterium": ("Actinobacteria", "Actinomycetia", "Actinomycetota"),
        "proteobacterium": ("Proteobacteria", "Pseudomonadota"),
        "alphaproteobacterium": ("Alphaproteobacteria",),
        "betaproteobacterium": ("Betaproteobacteria",),
        "gammaproteobacterium": ("Gammaproteobacteria",),
        "deltaproteobacterium": ("Deltaproteobacteria",),
        "epsilonproteobacterium": ("Epsilonproteobacteria", "Campylobacterota"),
        "zetaproteobacterium": ("Zetaproteobacteria",),
        "cyanobacterium": ("Cyanobacteria", "Cyanobacteriota"),
        "firmicute": ("Firmicutes", "Bacillota"),
        "bacteroidete": ("Bacteroidetes", "Bacteroidota"),
        "spirochete": ("Spirochaetes", "Spirochaetota"),
        "planctomycete": ("Planctomycetes", "Planctomycetota"),
        "verrucomicrobium": ("Verrucomicrobia", "Verrucomicrobiota"),
        "archaeon": ("Archaea",),
        "eubacterium": ("Bacteria",),
        "bacterium": ("Bacteria",),
    }

    def _higher_rank_candidates(self, extracted: str) -> List[str]:
        """
        Yield NCBITaxon-label candidates to try for a special-pattern extract.

        The extract may be: the as-is token, a title-cased form, or one of the
        explicit mappings in ``_UNIDENTIFIED_TAXON_MAP`` (BacDive's singular
        common nouns like "actinobacterium" → NCBI's "Actinobacteria"). Returned
        in order of specificity — callers stop at the first hit.
        """
        candidates: List[str] = []
        stripped = extracted.strip()
        if not stripped:
            return candidates
        candidates.append(stripped)
        # Title-case variant covers lowercase singletons that match NCBI directly
        # (rare, but cheap to try).
        titled = stripped[:1].upper() + stripped[1:]
        if titled != stripped:
            candidates.append(titled)
        mapped = self._UNIDENTIFIED_TAXON_MAP.get(stripped.lower())
        if mapped:
            candidates.extend(mapped)
        # Deduplicate while preserving order.
        seen = set()
        out = []
        for c in candidates:
            if c not in seen:
                seen.add(c)
                out.append(c)
        return out

    _VALID_HIGHER_RANKS = frozenset({"phylum", "class", "order", "family"})
    _MIN_SHARED_PREFIX = 8  # chars required for fuzzy prefix agreement

    def _get_ncbitaxon_rank(self, ncbitaxon_id: str) -> Optional[str]:
        """Return taxonomic rank name (e.g. ``'phylum'``) for an NCBITaxon CURIE, or None."""
        if ncbitaxon_id in self._ncbitaxon_rank_cache:
            return self._ncbitaxon_rank_cache[ncbitaxon_id]
        rank: Optional[str] = None
        try:
            for _, _, obj in self.ncbi_impl.relationships(
                subjects=[ncbitaxon_id], predicates=["obo:ncbitaxon#has_rank"]
            ):
                rank = obj.split(":", 1)[-1].lower() if obj else None
                break
        except OntologyDbUnavailableError:
            # An unusable NCBITaxon DB is not a missing rank — surface it rather
            # than silently emitting None for every taxon.
            raise
        except Exception:
            rank = None
        self._ncbitaxon_rank_cache[ncbitaxon_id] = rank
        return rank

    def _validate_higher_rank_match(self, ncbitaxon_id: str, original_token: str) -> bool:
        """
        Confirm a dict-hit NCBITaxon id is plausibly the rank-ancestor of ``original_token``.

        Two cheap guards against a bad curator mapping in ``_UNIDENTIFIED_TAXON_MAP``:
        (1) the matched term's rank is phylum/class/order/family; (2) the label or a
        synonym shares either case-insensitive substring containment or a prefix of
        ≥8 chars with the token (covers ``actinobacterium``↔``Actinobacteria`` while
        rejecting unrelated mappings).
        """
        rank = self._get_ncbitaxon_rank(ncbitaxon_id)
        if rank not in self._VALID_HIGHER_RANKS:
            return False
        token = (original_token or "").strip().lower()
        if not token:
            return False
        names = {self.ncbitaxon_labels.get(ncbitaxon_id, "").lower()}
        names |= self.ncbitaxon_synonyms.get(ncbitaxon_id, frozenset())
        names.discard("")
        for name in names:
            if token in name or name in token:
                return True
            n = min(len(token), len(name))
            if n >= self._MIN_SHARED_PREFIX and token[: self._MIN_SHARED_PREFIX] == name[: self._MIN_SHARED_PREFIX]:
                return True
        return False

    def _resolve_special_taxon_parent(self, token: str) -> Optional[str]:
        """Resolve an unclassified higher-rank label/synonym without first-hit ambiguity (#1081)."""
        # Special patterns are rare. Scan the already loaded label/synonym maps
        # instead of allocating another graph-size index or searching only OAK labels.
        for candidate in self._higher_rank_candidates(token):
            name = candidate.lower()
            matches = {
                curie
                for curie, label in self.ncbitaxon_labels.items()
                if (label.lower() == name or name in self.ncbitaxon_synonyms.get(curie, ()))
                and self._validate_higher_rank_match(curie, token)
            }
            if len(matches) == 1:
                return next(iter(matches))
            if len(matches) > 1:
                logger.warning("Ambiguous higher-rank taxon %r: %s; no inferred parent", token, sorted(matches))
                return None
        logger.warning("Unresolved higher-rank taxon %r; no genus inferred from an unclassified name", token)
        return None

    def _genus_for_unmatched_name(self, full_name: str, is_special: bool) -> Optional[str]:
        """Unclassified higher-rank tokens are never provisionally relabelled as genera."""
        return None if is_special else self._parse_genus_from_scientific_name(full_name)

    def _ncbitaxon_ancestors(self, ncbitaxon_id: str) -> frozenset:
        """
        Return the proper ``is_a`` ancestors of an NCBITaxon CURIE, cached.

        Used to tell a real taxonomic disagreement between two records citing one
        culture-collection deposit from two claims at different depths of the same
        lineage (#892). Only a few hundred deposits ever reach this, so the cost is
        a handful of adapter calls per run.
        """
        cached = self._ncbitaxon_ancestor_cache.get(ncbitaxon_id)
        if cached is not None:
            return cached
        try:
            ancestors = frozenset(self.ncbi_impl.ancestors([ncbitaxon_id], predicates=[RDFS_SUBCLASS_OF]))
            ancestors -= {ncbitaxon_id}
        except OntologyDbUnavailableError:
            # An unusable NCBITaxon DB is not an empty ancestry — surface it rather
            # than silently declaring every pair of claims disjoint.
            raise
        except Exception:
            # An empty ancestry makes two claims on one lineage look disjoint, which
            # suppresses a correct edge. Record the taxon so the suppression can be
            # reported as a precaution rather than a verdict about BacDive (#897).
            self._ncbitaxon_ancestry_failures.add(ncbitaxon_id)
            ancestors = frozenset()
        self._ncbitaxon_ancestor_cache[ncbitaxon_id] = ancestors
        return ancestors

    def _emit_stubs_for_unresolvable_taxa(self) -> int:
        """
        Give every NCBITaxon this run pointed at a typed node, or KGX invents one.

        A ``subclass_of`` edge whose object has no node row anywhere makes KGX
        synthesize a bare ``biolink:NamedThing`` with no label. #892 saw 1,652 of
        those in the 20240826 build and asked whether they were still being
        emitted; 113 were. They are taxids BacDive carries that the pinned
        NCBITaxon release does not contain -- retired or merged by NCBI, or newer
        than the release -- and none of them appear anywhere in the extract, not
        even as an alternative id.

        Dropping the edges instead was measured and rejected: 857 of the 862
        affected strains have no other parent, so removing the edge orphans them
        from the taxonomy entirely, which is worse than an unresolvable parent.

        Reads back this run's own edges rather than hooking the ten places that
        emit a taxon edge, so a path added later is covered without being
        remembered.

        :return: Number of stub nodes written.
        """
        edge_objects: set = set()
        with open(self.output_edge_file, encoding="utf-8", errors="replace") as handle:
            handle.readline()
            for line in handle:
                fields = line.split("\t")
                if len(fields) > 2 and fields[2].startswith(NCBITAXON_PREFIX):
                    edge_objects.add(fields[2])
        if not edge_objects:
            return 0
        node_ids: set = set()
        with open(self.output_node_file, encoding="utf-8", errors="replace") as handle:
            handle.readline()
            for line in handle:
                node_id = line.split("\t", 1)[0]
                if node_id.startswith(NCBITAXON_PREFIX):
                    node_ids.add(node_id)
        # Ids in the extract get their node row from the ontologies transform at
        # merge time, so they are not missing even though we did not write them.
        missing = sorted(edge_objects - node_ids - set(self.ncbitaxon_labels))
        if not missing:
            return 0
        with open(self.output_node_file, "a", encoding="utf-8", newline="") as handle:
            writer = tsv_writer(handle)
            for curie in missing:
                label = self._get_ncbitaxon_label(curie)
                writer.writerow(
                    self._create_node_row(
                        curie,
                        NCBI_CATEGORY,
                        label or curie,
                        description=(
                            "Referenced by BacDive but absent from the pinned NCBITaxon release"
                            + (
                                " (label recovered from the ontology adapter)."
                                if label
                                else ", including as an alternative id; most likely retired or merged by NCBI."
                            )
                        ),
                    )
                )
        logger.info(
            "[bacdive] %s NCBITaxon parents are not in the pinned release; "
            "wrote typed stub nodes so they do not become untyped NamedThing (#895)",
            f"{len(missing):,}",
        )
        return len(missing)

    def _parse_genus_from_scientific_name(self, scientific_name: str) -> Optional[str]:
        """
        Extract genus name from binomial nomenclature.

        Handles: single words, strain designations, subspecies, qualifiers, HTML tags, punctuation

        :param scientific_name: Full scientific name (e.g., "Proactinomyces roseus")
        :return: Genus name (first word) or None if invalid
        """
        if not scientific_name or not scientific_name.strip():
            return None

        # Remove HTML tags (e.g., <I>Kiloninella</I> sp. -> Kiloninella sp.)
        cleaned_name = re.sub(r"<[^>]+>", "", scientific_name)

        # Split on whitespace and take first word (genus)
        words = cleaned_name.strip().split()
        if not words:
            return None

        genus = words[0]

        # Strip trailing punctuation (e.g., "Planctomycetia," -> "Planctomycetia")
        genus = genus.rstrip(".,;:")

        # Validate: genus should start with uppercase letter
        if not genus or not genus[0].isupper():
            return None

        # Validate: should be alphabetic (allowing hyphens for some genera)
        if not all(c.isalpha() or c == "-" for c in genus):
            logger.debug("Genus '%s' contains non-alphabetic characters, skipping", genus)
            return None

        return genus

    def _create_provisional_species_node(
        self,
        genus: str,
        species: str,
        node_writer,
    ) -> str:
        """
        Create a provisional species node for unmapped taxa.

        :param genus: Genus name (e.g., "Proactinomyces")
        :param species: Species epithet (e.g., "roseus")
        :param node_writer: CSV writer for nodes
        :return: Provisional species node ID
        """
        species_id = f"{PROVISIONAL_SPECIES_PREFIX}{genus}_{species}"
        species_label = f"{genus} {species}"

        node_writer.writerow(
            self._create_node_row(
                species_id,
                NCBI_CATEGORY,
                species_label,
                description=f"Provisional species node for {species_label} (inferred from BacDive)",
            )
        )

        logger.debug("Created provisional species node: %s", species_id)
        return species_id

    def _create_provisional_genus_node(
        self,
        genus: str,
        node_writer,
    ) -> str:
        """
        Create a provisional genus node for unmapped taxa.

        :param genus: Genus name (e.g., "Proactinomyces")
        :param node_writer: CSV writer for nodes
        :return: Provisional genus node ID
        """
        genus_id = f"{PROVISIONAL_GENUS_PREFIX}{genus}"

        node_writer.writerow(
            self._create_node_row(
                genus_id,
                NCBI_CATEGORY,
                genus,
                description=f"Provisional genus node for {genus} (inferred from BacDive)",
            )
        )

        logger.debug("Created provisional genus node: %s", genus_id)
        return genus_id

    def _search_higher_ranks_in_ncbitaxon(
        self,
        name_tax_classification: dict,
    ) -> Optional[tuple[str, str]]:
        """
        Search BacDive's higher taxonomic ranks in NCBITaxon.

        Searches: family → order → class → phylum → domain

        :param name_tax_classification: Dict with taxonomic hierarchy from BacDive
        :return: Tuple of (ncbitaxon_id, rank_name) if found, None otherwise
        """
        higher_rank_fields = [FAMILY, ORDER, CLASS, PHYLUM, DOMAIN]

        for rank_field in higher_rank_fields:
            rank_name = name_tax_classification.get(rank_field)

            # Skip empty values or "Not assigned" placeholders
            if not rank_name or rank_name.startswith("Not assigned"):
                continue

            ncbitaxon_id = self._search_ncbitaxon_by_label(rank_name)
            if ncbitaxon_id:
                logger.debug("Found higher rank '%s' (%s) in NCBITaxon: %s", rank_name, rank_field, ncbitaxon_id)
                return (ncbitaxon_id, rank_field)

        return None

    def _extract_value_from_json_path(self, record: dict, json_path: str):
        """
        Extract values from a BacDive record using a JSON path.

        :param record: The BacDive record dictionary
        :param json_path: Dot-separated path like "Physiology and metabolism.oxygen tolerance.oxygen tolerance"
        :return: List of extracted values (empty list if path not found)
        """
        parts = json_path.split(".")

        # Traverse as a frontier rather than a single cursor. BacDive gives the
        # same path either shape: `Morphology.cell morphology` is a dict on one
        # strain and a list of per-reference dicts on the next. The old cursor
        # bailed (`return []`) the moment an *intermediate* node was a list, so
        # every value under it was dropped — 24,808 of 118,613 record-path
        # combinations, 20.9%, and 66.9% of halophily alone (#474). Note the
        # final-value handling below already coped with a list; only the
        # traversal did not.
        #
        # With no intermediate lists the frontier holds exactly one node, which
        # is the old `current`, so the object path is unchanged by construction.
        frontier = [record]
        for part in parts[:-1]:
            nxt = []
            for node in frontier:
                for candidate in node if isinstance(node, list) else [node]:
                    if isinstance(candidate, dict):
                        child = candidate.get(part)
                        if child is not None:
                            nxt.append(child)
            if not nxt:
                return []
            frontier = nxt

        results = []
        for current in frontier:
            results.extend(self._values_at_leaf(current, parts))
        return results

    @staticmethod
    def _values_at_leaf(current, parts):
        """
        Pull the final key out of one traversed node.

        Split out of :meth:`_extract_value_from_json_path` so the frontier can
        apply it per branch. The logic is the original final-value handling,
        unchanged: a list yields the key from each dict member, a dict yields the
        key once, and a scalar is returned as-is.

        :param current: Node reached by traversing all but the last path part.
        :param parts: The split JSON path.
        :return: List of stringified values.
        """
        last_key = parts[-1]
        if isinstance(current, list):
            # A list *at* the leaf position: flatten one level so a nested list
            # yields its members rather than being stringified, then take the key
            # from each dict. Members that are neither are not the requested key
            # and are dropped — returning them would invent a value for a path
            # that does not exist (#739).
            flattened = []
            for item in current:
                flattened.extend(item if isinstance(item, list) else [item])
            return [str(item[last_key]).strip() for item in flattened if isinstance(item, dict) and item.get(last_key)]
        if not isinstance(current, dict):
            # A scalar frontier member means the *second-to-last* path part
            # resolved to a scalar, so `last_key` was never applied and there is
            # nothing to return. The legitimate scalar case — a one-part path, or
            # the last part resolving to a scalar — arrives here as a dict lookup
            # below.
            return []
        current = current.get(last_key)
        if isinstance(current, list):
            # A list of dicts: take the key from each member.
            result = []
            for item in current:
                if isinstance(item, dict):
                    value = item.get(last_key)
                    if value:
                        result.append(str(value).strip())
                elif item:
                    result.append(str(item).strip())
            return result
        elif isinstance(current, dict):
            value = current.get(last_key)
            if value:
                return [str(value).strip()]
            return []
        elif current is not None:
            # It's a scalar value
            return [str(current).strip()]
        else:
            return []

    @cached_property
    def _ambiguous_metpo_aliases(self):
        """Identify bare aliases whose contextual mappings name different terms."""
        parent_labels = {node.label for node in self.bacdive_metpo_tree.values()}
        targets = {}
        for alias, mapping in self.bacdive_metpo_mappings.items():
            targets.setdefault(alias, set()).add(mapping["curie"])
            parent, separator, value = alias.partition(".")
            if separator and parent in parent_labels:
                targets.setdefault(value, set()).add(mapping["curie"])
        return {alias for alias, curies in targets.items() if len(curies) > 1}

    def _phenotype_mapping(self, value, parent_node, json_path):
        """Resolve field values in their native trait context, never by last-wins alias."""
        explicit_spore_keyword = json_path == f"{GENERAL}.{KEYWORDS}" and value == "spore-forming"
        if json_path == f"{GENERAL}.{KEYWORDS}":
            # This shared tag path happens to be listed under sporulation in
            # METPO. Its unambiguous tags can describe any phenotype branch.
            if value == "spore-forming":
                # BacDive's explicit keyword names the native positive trait
                # (#1178). Do not infer it from motility or normalize other
                # tags/negations. Keep the same target/ancestry checks below.
                if parent_node.label != SPORULATION_COLUMN:
                    return None
                mapping = self.bacdive_metpo_mappings.get(f"{SPORULATION_COLUMN}.yes")
                if mapping is None or mapping.get("curie") != "METPO:1000871":
                    raise ValueError("BacDive spore-forming keyword requires native sporulation.yes -> METPO:1000871")
            else:
                if value in self._ambiguous_metpo_aliases:
                    return None
                return self.bacdive_metpo_mappings.get(value)
        else:
            mapping = self.bacdive_metpo_mappings.get(f"{parent_node.label}.{value}")
            if mapping is None:
                mapping = self.bacdive_metpo_mappings.get(value)
        if mapping is None:
            return None
        target = self.bacdive_metpo_tree.get(mapping["curie"])
        if target is None:
            raise ValueError(f"BacDive phenotype mapping target is absent from METPO: {mapping['curie']}")
        if explicit_spore_keyword and (
            mapping.get("label") != target.label
            or uri_to_curie(mapping.get("inferred_category", "")) != PHENOTYPIC_CATEGORY
            or uri_to_curie(mapping.get("predicate_biolink_equivalent", "")) != HAS_PHENOTYPE_PREDICATE
        ):
            raise ValueError("BacDive spore-forming keyword has inconsistent native METPO metadata")
        seen = set()
        while target is not None:
            if target.iri == parent_node.iri:
                return mapping
            if target.iri in seen:
                raise ValueError(f"Cycle in BacDive METPO phenotype ancestry: {target.iri}")
            seen.add(target.iri)
            target = target.parent
        if explicit_spore_keyword:
            raise ValueError("BacDive spore-forming keyword target is outside native sporulation ancestry")
        # A missing contextual alias must not fall back to another trait's
        # identically spelled value (e.g. motility.no -> non-spore forming).
        return None

    @staticmethod
    def _bo7_shape_projection(record: dict) -> dict:
        """Exclude only the reviewed Bo7 observation that conflicts with its own paper (#2141)."""
        general = record.get("General")
        classification = record.get("Name and taxonomic classification")
        links = record.get("External links")
        if not all(isinstance(section, dict) for section in (general, classification, links)):
            return record
        if not (
            str(general.get("BacDive-ID")) == "132413"
            and classification.get("species") == "Acetobacter musti"
            and classification.get("strain designation") == "Bo7"
            and classification.get("type strain") == "yes"
            and isinstance(links.get("culture collection no."), str)
            and {"DSM 23824", "CECT 7722"} <= {s.strip() for s in links["culture collection no."].split(",")}
        ):
            return record
        references = record.get("Reference")
        if isinstance(references, dict):
            references = [references]
        if not isinstance(references, list):
            return record
        owners = [r for r in references if isinstance(r, dict) and reference_key(r.get("@id")) == "43764"]
        if len(owners) != 1 or publication_doi(owners[0].get("doi/url")) != "doi:10.1099/ijsem.0.000818":
            return record
        morphology = record.get("Morphology")
        if not isinstance(morphology, dict) or "cell morphology" not in morphology:
            return record

        def reviewed_owner(item):
            """Preserve other fields and any independently referenced morphology observations."""
            if isinstance(item, list):
                return [reviewed_owner(member) for member in item]
            if isinstance(item, dict) and item.get("cell shape") == "coccus-shaped":
                refs = item.get("@ref")
                refs = refs if isinstance(refs, list) else [refs]
                if len(refs) == 1 and reference_key(refs[0]) == "43764":
                    # The paper's formal description supports METPO:1000688.
                    # This stream represents BacDive assertions, so it must not
                    # emit the paper's different object as a direct observation.
                    return {k: v for k, v in item.items() if k != "cell shape"}
            return item

        return {
            **record,
            "Morphology": {**morphology, "cell morphology": reviewed_owner(morphology["cell morphology"])},
        }

    def _process_phenotype_by_metpo_parent(
        self, record: dict, parent_iri: str, organism_id: str, key: str, node_writer, edge_writer
    ):
        """
        Process phenotype data using METPO tree parent node to extract values dynamically.

        :param record: The BacDive record dictionary
        :param parent_iri: The METPO IRI of the parent node (e.g., "METPO:1000601" for oxygen preference)
        :param organism_id: Strain ID to create edges for
        :param key: BacDive ID for provenance
        :param node_writer: CSV writer for nodes
        :param edge_writer: CSV writer for edges
        """
        parent_node = self.bacdive_metpo_tree.get(parent_iri)
        if not parent_node or not parent_node.bacdive_json_paths:
            return

        for json_path in parent_node.bacdive_json_paths:
            source = record
            if (
                key == "132413"
                and organism_id == "kgmicrobe.strain:bacdive_132413"
                and parent_iri == "METPO:1000666"
                and json_path == "Morphology.cell morphology.cell shape"
            ):
                source = self._bo7_shape_projection(record)
            extracted_values = self._extract_value_from_json_path(source, json_path)

            for extracted_value in extracted_values:
                if not extracted_value:
                    continue

                metpo_mapping = self._phenotype_mapping(extracted_value.strip(), parent_node, json_path)
                if metpo_mapping:
                    # Use METPO term
                    node_id = metpo_mapping["curie"]
                    label = metpo_mapping["label"]
                    category_url = metpo_mapping.get("inferred_category", PHENOTYPIC_CATEGORY)
                    predicate_biolink = metpo_mapping.get("predicate_biolink_equivalent", "")

                    # convert category URL to CURIE in nodes.tsv (KGX transform output)
                    if category_url:
                        category = uri_to_curie(category_url)
                    else:
                        category = "biolink:PhenotypicQuality"  # fallback default

                    # fallback: if no biolink equivalent use `biolink:has_phenotype`
                    if predicate_biolink:
                        predicate = uri_to_curie(predicate_biolink)
                    else:
                        predicate = HAS_PHENOTYPE_PREDICATE

                    # Write node
                    node_writer.writerow(self._create_node_row(node_id, category, label))

                    # Write edge from organism to phenotype
                    relation = relation_for_predicate(predicate)
                    knowledge_level, agent_type = self._add_edge_metadata(predicate, relation, node_id)
                    edge_writer.writerow(
                        [
                            organism_id,
                            predicate,
                            node_id,
                            relation,
                            self.knowledge_source,
                            knowledge_level,
                            agent_type,
                        ]
                    )

    def _build_keyword_map_from_record(self, record: dict, custom_curie_data: dict):
        """
        Build a keyword map for a specific BacDive record by extracting values from JSON paths.

        :param record: The BacDive record dictionary
        :param custom_curie_data: Custom CURIE data from YAML file
        :return: Dictionary mapping keywords to METPO information
        """
        # Start with the custom curie data (for non-METPO mappings)
        keyword_map = {
            second_level_key: nested_data
            for first_level_value in custom_curie_data.values()
            for second_level_key, nested_data in first_level_value.items()
        }

        # Add METPO mappings from bacdive_metpo_mappings
        for bacdive_label, mapping in self.bacdive_metpo_mappings.items():
            if bacdive_label in self._ambiguous_metpo_aliases:
                continue
            # use biolink_equivalent URL from METPO tree traversal or fallback to default
            category_url = mapping.get("inferred_category", "")
            predicate_biolink = mapping.get("predicate_biolink_equivalent", "")

            # Convert category URL to CURIE
            if category_url:
                category = uri_to_curie(category_url)
            else:
                category = "biolink:PhenotypicQuality"  # fallback default

            # fallback: if no biolink equivalent use `biolink:has_phenotype`
            if predicate_biolink:
                predicate = uri_to_curie(predicate_biolink)
            else:
                predicate = "biolink:has_phenotype"

            keyword_map[bacdive_label] = {
                "category": category,
                "predicate": predicate,
                "curie": mapping["curie"],
                "name": mapping["label"],
            }

        # Now traverse the tree to find nodes with JSON paths and extract values from this record
        for node in self.bacdive_metpo_tree.values():
            if node.bacdive_json_paths:
                # This node has JSON paths - extract values from the record
                for json_path in node.bacdive_json_paths:
                    extracted_values = self._extract_value_from_json_path(record, json_path)

                    # For each extracted value, find matching child nodes with that synonym
                    for value in extracted_values:
                        if value in self._ambiguous_metpo_aliases:
                            continue
                        # Normalize the value for lookup
                        normalized_value = value.lower().replace(" ", "_").replace("-", "_")

                        # Check if this value matches any synonyms in child nodes
                        for child in node.children:
                            if value in child.synonyms:
                                # Found a match - add to keyword_map using normalized key
                                if normalized_value not in keyword_map:
                                    # Use O(1) lookup instead of O(n) search
                                    map_info = self.metpo_iri_to_mapping.get(child.iri)
                                    if map_info:
                                        category_url = map_info.get("inferred_category", "")
                                        predicate_biolink = map_info.get("predicate_biolink_equivalent", "")

                                        # Convert category URL to CURIE
                                        if category_url:
                                            category = uri_to_curie(category_url)
                                        else:
                                            category = "biolink:PhenotypicQuality"

                                        predicate = (
                                            uri_to_curie(predicate_biolink)
                                            if predicate_biolink
                                            else "biolink:has_phenotype"
                                        )

                                        keyword_map[normalized_value] = {
                                            "category": category,
                                            "predicate": predicate,
                                            "curie": child.iri,
                                            "name": child.label,
                                        }
                                    elif child.iri:
                                        # No mapping found, create basic entry
                                        keyword_map[normalized_value] = {
                                            "category": "biolink:PhenotypicQuality",
                                            "predicate": "biolink:has_phenotype",
                                            "curie": child.iri,
                                            "name": child.label,
                                        }

        return keyword_map

    def _flatten_to_dicts(self, obj):
        if isinstance(obj, dict):
            # If it's a dictionary, return it in a list
            return [obj]
        elif isinstance(obj, list):
            # If it's a list, iterate over its elements
            dicts = []
            for item in obj:
                # Recursively flatten each item and extend the result list
                dicts.extend(self._flatten_to_dicts(item))
            return dicts
        else:
            # If it's neither a list nor a dictionary, return an empty list
            return []

    def _get_substrate_id(self, record):
        # Check for 'CHEBI_ID' first
        if record.get(BACDIVE_MAPPING_CHEBI_ID):
            return record[BACDIVE_MAPPING_CHEBI_ID]

        # If 'CHEBI_ID' is empty or not present, check 'KEGG_ID'
        if record.get(BACDIVE_MAPPING_KEGG_ID):
            return record[BACDIVE_MAPPING_KEGG_ID]

        # If 'KEGG_ID' is empty or not present, check 'CAS_RN_ID'
        if record.get(BACDIVE_MAPPING_CAS_RN_ID):
            return record[BACDIVE_MAPPING_CAS_RN_ID]

        # If none are present, return None or an appropriate default value
        return None

    def _get_enzyme_id(self, record):
        # Check for 'EC_ID' first
        if record.get(BACDIVE_MAPPING_EC_ID):
            return record[BACDIVE_MAPPING_EC_ID]

        # If none are present, return None or an appropriate default value
        return None

    def _get_isolation_edge(self, cat_dictionary):
        """Return the lowest level environment from categories."""
        # Replace keys with integers
        numbered_dict = {
            int(key.replace(BACDIVE_ENVIRONMENT_CATEGORY, "")): value for key, value in cat_dictionary.items()
        }
        # Get value with highest category integer
        val = numbered_dict[max(numbered_dict.keys())]

        return val

    def _get_cat_hierarchy(self, cat_dictionary):
        """Return the lowest level environment from categories."""
        edge_pairs = []

        # Replace keys with integers
        numbered_dict = {
            int(key.replace(BACDIVE_ENVIRONMENT_CATEGORY, "")): value for key, value in cat_dictionary.items()
        }
        # Sort keys in descending order
        sorted_keys = sorted(numbered_dict.keys(), reverse=True)
        for i in range(len(sorted_keys) - 1):
            key1 = sorted_keys[i]
            key2 = sorted_keys[i + 1]
            edge_pairs.append([numbered_dict[key1], numbered_dict[key2]])

        return edge_pairs

    def _explicit_chemical_identity(
        self, item, supplied_id, organism_id, predicate, references, source_path, conflict_context
    ):
        """Preserve the finite explicit Polymyxin B/B1 conflict without choosing an external identity (#1185)."""
        name = item.get(METABOLITE_KEY)
        if (
            supplied_id != "CHEBI:8309"
            or not isinstance(name, str)
            or not re.fullmatch(r"polymyxin[ _-]+b", name.strip(), re.IGNORECASE)
        ):
            return supplied_id, False
        if not conflict_context or conflict_context.get("diagnostics") is None:
            raise ValueError("BacDive chemical identity conflict requires source context and diagnostics")
        position = conflict_context.get("record_position")
        if type(position) is not int or position < 1 or "record_id" not in conflict_context:
            raise ValueError("BacDive chemical identity conflict requires a raw record position and identifier")
        if (
            not isinstance(source_path, list)
            or len(source_path) not in {2, 3}
            or source_path[0] != PHYSIOLOGY_AND_METABOLISM
            or source_path[1] not in {ANTIBIOTIC_RESISTANCE, METABOLITE_UTILIZATION}
            or (len(source_path) == 3 and (type(source_path[2]) is not int or source_path[2] < 0))
        ):
            raise ValueError("BacDive chemical identity conflict requires the exact source item path")
        identity = {
            "record_id": conflict_context["record_id"],
            "record_position": position,
            "source_path": source_path,
        }
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        local_id = COMPOUND_PREFIX + "bacdive_conflict_" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        diagnostic = {
            **identity,
            "organism_id": organism_id,
            "local_id": local_id,
            ORIGINAL_OBJECT_COLUMN: supplied_id,
            PRIMARY_KNOWLEDGE_SOURCE_COLUMN: self.knowledge_source,
            "reason": "explicit_polymyxin_b_name_b1_identifier_conflict",
            "source_record": item,
            "item_publications": item_publications(item, references),
            PREDICATE_COLUMN: predicate,
            "emitted": bool(predicate),
        }
        # Serialize one complete typed item before writing so invalid nested
        # values cannot leave a partial JSONL record. Repeated items are retained.
        payload = json.dumps(diagnostic, sort_keys=True, ensure_ascii=False, allow_nan=False)
        conflict_context["diagnostics"].write(payload + "\n")
        return local_id, True

    def _conflict_edge_row(self, row):
        """Retain the supplied identifier as evidence, never an equivalence xref."""
        if ORIGINAL_OBJECT_COLUMN not in self.edge_header:
            raise ValueError("BacDive chemical identity conflict requires original_object in edge_header")
        row = list(row)
        row.extend([""] * (len(self.edge_header) - len(row)))
        row[self.edge_header.index(ORIGINAL_OBJECT_COLUMN)] = "CHEBI:8309"
        return row

    def _process_antibiotic_resistance(
        self, item, organism_id: str, key, *, references=None, source_path=None, conflict_context=None
    ):
        chebi_key = CHEBI_PREFIX + str(item[CHEBI_KEY])

        if item.get(RESISTANCE_KEY) == "yes":
            antibiotic_predicate = NCBI_TO_METABOLITE_RESISTANCE_EDGE
        elif item.get(SENSITIVITY_KEY) == "yes":
            antibiotic_predicate = NCBI_TO_METABOLITE_SENSITIVITY_EDGE
        else:
            antibiotic_predicate = None

        chebi_key, conflict = self._explicit_chemical_identity(
            item, chebi_key, organism_id, antibiotic_predicate, references or {}, source_path, conflict_context
        )
        if not conflict:
            METABOLITE_MAP[chebi_key] = (
                item[METABOLITE_KEY] if not METABOLITE_MAP.get(chebi_key) else METABOLITE_MAP[chebi_key]
            )
        if antibiotic_predicate:
            ar_enrich = (
                self.chemical_loader.get_node_enrichment(chebi_key)
                if self.chemical_loader is not None and not conflict
                else {"xref": "", "synonym": ""}
            )
            self.ar_nodes_data_to_write.append(
                self._create_node_row(
                    chebi_key,
                    METABOLITE_CATEGORY if conflict else self._get_chebi_category(chebi_key),
                    item[METABOLITE_KEY],
                    description=POLYMYXIN_CONFLICT_DESCRIPTION if conflict else None,
                    xref=ar_enrich["xref"] or None,
                    synonym=ar_enrich["synonym"] or None,
                )
            )
            # Create edge from organism to metabolite
            row = [
                organism_id,
                antibiotic_predicate,
                chebi_key,
                ASSOCIATED_WITH,
                self.knowledge_source,  # Use infores:bacdive
                OBSERVATION,
                MANUAL_AGENT,
            ]
            if conflict:
                row = self._conflict_edge_row(row)
                # Only this item's explicit reference, never record-wide DOI spray.
                row[self.edge_header.index(PUBLICATIONS_COLUMN)] = item_publications(item, references or {})
            self.ar_edges_data_to_write.append(row)

    def _process_metabolites(self, dictionary, organism_id: str, key, node_writer, edge_writer):
        """
        Process a single antibiotic dictionary entry.

        Maps medium label -> node, and antibiotic name -> node, plus the appropriate edges.
        Includes debug print statements showing exactly which nodes and edges are written.
        Now uses numeric thresholds:
        * < 10 => NCBI_TO_METABOLITE_RESISTANCE_EDGE
        * > 30 => NCBI_TO_METABOLITE_SENSITIVITY_EDGE.
        """

        def parse_numeric_value(value_str: str) -> float:
            """
            Parse the antibiotic value string and return a single float.

            Handles strings like "30", "42-44", ">50". For ranges, returns the mean.
            For '>50', parses as 50. If parsing fails, returns None.
            """
            value_str = value_str.strip()
            if not value_str:
                return None
            # Case: range "42-44"
            if "-" in value_str and not value_str.startswith(">"):
                try:
                    lo, hi = value_str.split("-")
                    return (float(lo) + float(hi)) / 2
                except ValueError:
                    return None
            # Case: strictly ">" notation, e.g. ">50"
            if value_str.startswith(">"):
                # parse remainder
                try:
                    val = float(value_str[1:])
                    return val  # If you want to treat >50 as "50" or "50.1" is up to you
                except ValueError:
                    return None
            # Case: single numeric "30"
            try:
                return float(value_str)
            except ValueError:
                return None

        # print(f"\n--- DEBUG: Entering _process_metabolites ---")
        # print(f"Dictionary contents:\n{dictionary}\n")

        # 1) Handle 'medium' label
        medium_label = dictionary.get(MEDIUM_KEY)
        if medium_label:
            medium_id = MEDIADIVE_MEDIUM_PREFIX + medium_label.replace(" ", "_").replace("-", "_").lower()
            #    print(f"--> Found medium_label: '{medium_label}' => medium_id: '{medium_id}'")
            node_writer.writerow(self._create_node_row(medium_id, METABOLITE_CATEGORY, medium_label))
        # else:
        #    print("--> No medium label found in this dictionary.")

        # 2) Map items in 'dictionary' to known metabolites
        #    (K = antibiotic key, V = numeric/range/'>' string, e.g. "30-32")
        #    Use unified chemical mappings (with METABOLITE_MAP fallback) for name->ID lookup
        metabolites_with_curies = {k: v for k, v in dictionary.items() if self._lookup_chebi_by_name(k) is not None}
        if metabolites_with_curies:
            for k, v in metabolites_with_curies.items():
                numeric_val = parse_numeric_value(v)

                # Determine whether it indicates resistance (<10) or sensitivity (>30)
                if numeric_val is not None and numeric_val < 15:
                    antibiotic_predicate = NCBI_TO_METABOLITE_RESISTANCE_EDGE
                elif numeric_val is not None and numeric_val > 25:
                    antibiotic_predicate = NCBI_TO_METABOLITE_SENSITIVITY_EDGE
                else:
                    # No edge if between 10 and 30 (inclusive)
                    antibiotic_predicate = None

                # Lookup ChEBI ID by name using unified chemical mappings
                metabolite_id = self._lookup_chebi_by_name(k)
                #        print(f"    antibiotic_predicate = {antibiotic_predicate}")
                #        print(f"    metabolite_id = {metabolite_id}")

                # If there's a valid predicate and ID, write node & edge
                if antibiotic_predicate and metabolite_id:
                    #            print(f"    Writing node row for antibiotic: {metabolite_id}")
                    # Use category from ontologies transform for CHEBI IDs
                    met_enrich = (
                        self.chemical_loader.get_node_enrichment(metabolite_id)
                        if self.chemical_loader is not None
                        else {"xref": "", "synonym": ""}
                    )
                    node_writer.writerow(
                        self._create_node_row(
                            metabolite_id,
                            self._get_chebi_category(metabolite_id),
                            k,
                            xref=met_enrich["xref"] or None,
                            synonym=met_enrich["synonym"] or None,
                        )
                    )

                    # Create edge from organism to metabolite
                    knowledge_level, agent_type = self._add_edge_metadata(
                        antibiotic_predicate, ASSOCIATED_WITH, metabolite_id
                    )
                    edge_row = [
                        organism_id,
                        antibiotic_predicate,
                        metabolite_id,
                        ASSOCIATED_WITH,
                        self.knowledge_source,
                        knowledge_level,
                        agent_type,
                        numeric_val if numeric_val is not None else "",
                        "mm",
                    ]
                    #            print(f"    Writing edge row for antibiotic: {edge_row}")
                    edge_writer.writerow(edge_row)
        #        else:
        #            print("    ==> No edge created (value in [10..30] range or parse failed).")
        # else:
        #    print("--> No matching antibiotics found in METABOLITE_MAP for this dictionary.")

        # print("--- DEBUG: Exiting _process_metabolites ---\n")

    def _process_medium(self, dictionary, organism_id: str, key, edge_writer):
        medium_label = dictionary.get(MEDIUM_KEY)
        if medium_label:
            medium_id = MEDIADIVE_MEDIUM_PREFIX + medium_label.replace(" ", "_").replace("-", "_").lower()

            # Check growth value to determine edge type
            growth = dictionary.get(CULTURE_GROWTH)
            if growth and isinstance(growth, str):
                growth_lower = growth.lower()
                if growth_lower == "yes":
                    # Positive growth: organism grows in this medium
                    predicate = NCBI_TO_MEDIUM_EDGE
                    relation = IS_GROWN_IN
                elif growth_lower == "no":
                    # Negative growth: organism does not grow in this medium
                    predicate = NCBI_TO_MEDIUM_NEGATIVE_EDGE
                    relation = DOES_NOT_GROW_IN
                else:
                    # Skip ambiguous cases (inconsistent, etc.)
                    return

                # Create edge from organism to medium
                knowledge_level, agent_type = self._add_edge_metadata(predicate, relation, medium_id)
                edge_writer.writerow(
                    [
                        organism_id,
                        predicate,
                        medium_id,
                        relation,
                        self.knowledge_source,
                        knowledge_level,
                        agent_type,
                    ]
                )

    def _process_pathogenicity(self, record: dict, organism_id: str, key: str, node_writer, edge_writer):
        """
        Process pathogenicity information from Safety information.risk assessment.

        Extracts pathogenicity for human, animal, and plant from the risk_assessment
        field. The values can be "yes" or "yes, in single cases".

        :param record: The BacDive record dictionary
        :param organism_id: Strain ID to create edges for
        :param key: BacDive ID for provenance
        :param node_writer: CSV writer for nodes
        :param edge_writer: CSV writer for edges
        """
        # Pathogenicity mappings (BacDive risk_assessment subkey → METPO
        # host-class CURIE/label) loaded from
        # ``mappings/bacdive_pathogenicity_to_metpo.tsv`` at __init__.
        pathogenicity_mappings = self.pathogenicity_mappings

        # Get risk assessment data
        safety_info = record.get(SAFETY_INFO, {})
        risk_assessment = safety_info.get(RISK_ASSESSMENT)

        if not risk_assessment:
            return

        # Normalize to list (can be dict or list)
        if isinstance(risk_assessment, dict):
            risk_assessment_list = [risk_assessment]
        elif isinstance(risk_assessment, list):
            risk_assessment_list = risk_assessment
        else:
            return

        # Track which pathogenicity types we've already processed to avoid duplicates
        processed_pathogenicity = set()

        for assessment in risk_assessment_list:
            if not isinstance(assessment, dict):
                continue

            for pathogen_key, (node_id, label) in pathogenicity_mappings.items():
                pathogen_value = assessment.get(pathogen_key)

                # Check for positive pathogenicity values
                if pathogen_value and pathogen_value.lower() in ["yes", "yes, in single cases"]:
                    # Skip if already processed this pathogenicity type
                    if pathogen_key in processed_pathogenicity:
                        continue
                    processed_pathogenicity.add(pathogen_key)

                    # Write node
                    node_writer.writerow(self._create_node_row(node_id, PHENOTYPIC_CATEGORY, label))

                    # Write edge from organism to pathogenicity phenotype
                    knowledge_level, agent_type = self._add_edge_metadata(
                        HAS_PHENOTYPE_PREDICATE, HAS_PHENOTYPE, node_id
                    )
                    edge_writer.writerow(
                        [
                            organism_id,
                            HAS_PHENOTYPE_PREDICATE,
                            node_id,
                            HAS_PHENOTYPE,
                            self.knowledge_source,
                            knowledge_level,
                            agent_type,
                        ]
                    )

    def _emit_metabolite_utilization(
        self, block, organism_id, node_writer, edge_writer, references, *, conflict_context=None
    ):
        """Emit signed utilization with only each item's own publication references."""
        items = [block] if isinstance(block, dict) else block
        if not isinstance(items, list):
            print(f"{block} data not recorded.")
            return
        for item_index, item in enumerate(items):
            if not isinstance(item, dict) or not item.get(METABOLITE_CHEBI_KEY):
                continue
            activity = item.get(UTILIZATION_ACTIVITY)
            utilization_type = item.get(UTILIZATION_TYPE_TESTED)
            mapping = self.metpo_metabolite_utilization_mappings.get(utilization_type, {})
            matched = mapping.get(activity) if utilization_type and activity else None
            predicate = matched.get("curie") if matched else None
            chebi_id = f"{CHEBI_PREFIX}{item[METABOLITE_CHEBI_KEY]}"
            source_path = [PHYSIOLOGY_AND_METABOLISM, METABOLITE_UTILIZATION]
            if isinstance(block, list):
                source_path.append(item_index)
            chebi_id, conflict = self._explicit_chemical_identity(
                item, chebi_id, organism_id, predicate, references, source_path, conflict_context
            )
            if not predicate:
                continue
            enrichment = (
                self.chemical_loader.get_node_enrichment(chebi_id)
                if self.chemical_loader is not None and not conflict
                else {"xref": "", "synonym": ""}
            )
            node_writer.writerow(
                self._create_node_row(
                    chebi_id,
                    METABOLITE_CATEGORY if conflict else self._get_chebi_category(chebi_id),
                    item.get(METABOLITE_KEY),
                    description=POLYMYXIN_CONFLICT_DESCRIPTION if conflict else None,
                    xref=enrichment["xref"] or None,
                    synonym=enrichment["synonym"] or None,
                )
            )
            relation = relation_for_predicate(predicate)
            knowledge_level, agent_type = self._add_edge_metadata(predicate, relation, chebi_id)
            row = [
                organism_id,
                predicate,
                chebi_id,
                relation,
                self.knowledge_source,
                knowledge_level,
                agent_type,
            ]
            edge_writer.writerow(
                self._conflict_edge_row(row) if conflict else row,
                publications=item_publications(item, references),
            )

    def run(self, data_file: Union[Optional[Path], Optional[str]] = None, show_status: bool = True):
        """Run the transformation."""
        self.begin_consumed_inputs()
        # Resolve the ontology adapter before any output file is opened. The
        # adapters are lazy, so without this the first lookup happens deep inside
        # the write loop — and a fatal ontology error there leaves the previous,
        # complete nodes/edges truncated to whatever had been flushed. Failing
        # before the truncation costs a run; failing after costs the outputs.
        resolve_adapter(self.ncbi_impl)
        # Prepare the complete node schema before materializing assay rows.
        isolation_category_policy = isolation_categories.prepare_policy(self)
        clinical_category_policy = clinical_categories.prepare_policy(self)
        self._prepare_assay_outputs()
        # The finite source policy owns the real immutable JSON read and seals
        # its eligible records before any graph/audit output is opened.
        taxonomy_evidence.prepare(self)
        _, input_json = ncit_category_claims.prepare(
            self,
            native_observer=lambda payload: self._taxonomy_evidence_guard.capture_native(
                payload, self.consumed_input_snapshots
            ),
        )
        taxonomy_evidence.prepare_fallback(self, NCBITAXON_NODES_FILE, lambda: resolve_adapter(self.ncbi_impl))
        self.lpsn_name_index = self._taxonomy_evidence_guard.gss.preview_index()
        ec_substrate_rows, ec_substrate_audit, ec_substrate_admission = prepare_corrections(
            self, BACDIVE_TMP_DIR / BACDIVE_MAPPING_FILE
        )

        # Detect format and convert to consistent format
        # Old format: dict with string keys, New format: list of dicts
        if isinstance(input_json, dict):
            # Old format: convert dict values to list
            input_json = list(input_json.values())
        elif isinstance(input_json, list):
            # New format: already a list, use as-is
            pass
        else:
            raise ValueError(f"Unexpected JSON format: expected dict or list, got {type(input_json)}")

        translation_table_for_ids = str.maketrans(TRANSLATION_TABLE_FOR_IDS)
        translation_table_for_labels = str.maketrans(TRANSLATION_TABLE_FOR_LABELS)

        # Track non-matching media links
        non_matching_media_links = set()

        # Culture-collection deposit numbers are shared identifiers: several BacDive
        # records can cite the same deposit, and they do not always agree on the taxon.
        # Which parent a deposit should get therefore cannot be decided while streaming
        # records, so claims are buffered here and resolved after the loop (see #892).
        # Shape: {kgmicrobe.strain:<deposit>: {NCBITaxon:<id>: [bacdive record key, ...]}}
        deposit_parent_claims: Dict[str, Dict[str, List[str]]] = {}
        # Every (BacDive record, deposit) citation seen, buffered for the same reason:
        # whether the link is safe to assert depends on what the other records citing
        # that deposit turn out to say (#899).
        deposit_citations: List[tuple] = []
        # Deposit CURIE -> the label first seen for it, written after resolution (#907).
        deposit_labels: Dict[str, str] = {}

        COLUMN_NAMES = [
            BACDIVE_ID_COLUMN,
            DSM_NUMBER_COLUMN,
            EXTERNAL_LINKS_CULTURE_NUMBER_COLUMN,
            NCBITAXON_ID_COLUMN,
            NCBITAXON_DESCRIPTION_COLUMN,
            KEYWORDS_COLUMN,
            MEDIUM_ID_COLUMN,
            MEDIUM_LABEL_COLUMN,
            MEDIUM_URL_COLUMN,
            MEDIADIVE_URL_COLUMN,
            ISOLATION_COLUMN,
            ISOLATION_SOURCE_CATEGORIES_COLUMN,
            MORPHOLOGY_MULTIMEDIA_COLUMN,
            MORPHOLOGY_MULTICELLULAR_MORPHOLOGY_COLUMN,
            MORPHOLOGY_COLONY_MORPHOLOGY_COLUMN,
            MORPHOLOGY_CELL_MORPHOLOGY_COLUMN,
            MORPHOLOGY_PIGMENTATION_COLUMN,
            RISK_ASSESSMENT_COLUMN,
        ]

        PHYS_AND_META_COL_NAMES = [
            BACDIVE_ID_COLUMN,
            OBSERVATION,
            ENZYMES,
            METABOLITE_UTILIZATION,
            METABOLITE_PRODUCTION,
            METABOLITE_TESTS,
            API_X_COLUMN,
            OXYGEN_TOLERANCE,
            SPORE_FORMATION,
            HALOPHILY,
            ANTIBIOTIC_RESISTANCE,
            MUREIN,
            COMPOUND_PRODUCTION,
            FATTY_ACID_PROFILE,
            TOLERANCE,
            ANTIBIOGRAM,
            NUTRITION_TYPE,
        ]

        NAME_TAX_CLASSIFICATION_COL_NAMES = [
            BACDIVE_ID_COLUMN,
            NCBITAXON_ID_COLUMN,
            DOMAIN,
            PHYLUM,
            CLASS,
            ORDER,
            FAMILY,
            GENUS,
            SPECIES,
            FULL_SCIENTIFIC_NAME,
            STRAIN_DESIGNATION,
            TYPE_STRAIN,
            SYNONYMS,
            LPSN,
        ]

        # make directory in data/transformed
        os.makedirs(self.output_dir, exist_ok=True)

        with (
            open(str(BACDIVE_TMP_DIR / "bacdive.tsv"), "w") as tsvfile_1,
            open(str(BACDIVE_TMP_DIR / "bacdive_physiology_metabolism.tsv"), "w") as tsvfile_2,
            open(str(BACDIVE_TMP_DIR / "bacdive_name_tax_classification.tsv"), "w") as tsvfile_4,
            # Atomic: a run that dies here used to leave a truncated pair on
            # disk with nothing marking it partial -- a SIGTERM during the
            # 2026-09-10 rebuild left 173 MB of a 633 MB build, which the merge
            # would have read as complete (#1036). The later
            # `drop_duplicates` rewrite is already atomic; this was the gap
            # before it. Same rule as lpsn (#820) and lpsn_api (#985).
            atomic_write(self.output_node_file, newline="") as node,
            atomic_write(self.output_edge_file, newline="") as edge,
            atomic_write(Path(self.output_dir) / EC_SUBSTRATE_AUDIT_FILE, newline="") as ec_audit,
            atomic_write(Path(self.output_dir) / isolation_categories.AUDIT_FILE, newline="") as isolation_audit,
            atomic_write(Path(self.output_dir) / clinical_categories.AUDIT_FILE, newline="") as clinical_audit,
            atomic_write(Path(self.output_dir) / ncit_category_claims.AUDIT_FILE, newline="") as ncit_audit,
            atomic_write(Path(self.output_dir) / taxonomy_evidence.AUDIT_FILE, newline="") as taxonomy_audit,
            # This source-local diagnostic is not covered by the ordinary graph
            # receipt: postbuild acceptance must hash/admit it explicitly (#1185).
            atomic_write(Path(self.output_dir) / CHEMICAL_IDENTITY_CONFLICTS_FILE) as chemical_conflicts,
            open(CUSTOM_CURIES_YAML_FILE, "r") as cc_file,
        ):
            writer = tsv_writer(tsvfile_1)
            # Write the column names to the output file
            writer.writerow(COLUMN_NAMES)
            writer_2 = tsv_writer(tsvfile_2)
            writer_2.writerow(PHYS_AND_META_COL_NAMES)
            writer_3 = tsv_writer(tsvfile_4)
            writer_3.writerow(NAME_TAX_CLASSIFICATION_COL_NAMES)
            ec_audit_writer = tsv_writer(ec_audit, quoting=csv.QUOTE_NONE, quotechar=None)
            ec_audit_writer.writerow(EC_SUBSTRATE_AUDIT_FIELDS)
            ec_audit_writer.writerows(
                [entry[column] for column in EC_SUBSTRATE_AUDIT_FIELDS] for entry in ec_substrate_audit
            )
            isolation_audit_writer = tsv_writer(isolation_audit, quoting=csv.QUOTE_NONE, quotechar=None)
            isolation_audit_writer.writerow(isolation_categories.AUDIT_FIELDS)
            clinical_audit_writer = tsv_writer(clinical_audit, quoting=csv.QUOTE_NONE, quotechar=None)
            clinical_audit_writer.writerow(clinical_categories.AUDIT_FIELDS)
            ncit_audit_writer = tsv_writer(ncit_audit, quoting=csv.QUOTE_NONE, quotechar=None)
            ncit_audit_writer.writerow(ncit_category_claims.AUDIT_FIELDS)
            taxonomy_audit_writer = tsv_writer(taxonomy_audit, quoting=csv.QUOTE_NONE, quotechar=None)
            taxonomy_audit_writer.writerow(taxonomy_evidence.AUDIT_FIELDS)

            node_writer = tsv_writer(node)
            node_writer.writerow(self.node_header)
            # Wrap edge_writer so every infores:bacdive-sourced edge that
            # involves a kgmicrobe.strain:bacdive_NNN node (subject or object)
            # gets its public BacDive record page added to publications.
            # PKS remains the scalar information resource infores:bacdive.
            raw_edge_writer = tsv_writer(edge)
            raw_edge_writer.writerow(self.edge_header)
            edge_writer = _StrainProvenanceWriter(
                raw_edge_writer,
                knowledge_source=self.knowledge_source,
                ks_column_index=self.edge_header.index(PRIMARY_KNOWLEDGE_SOURCE_COLUMN),
                publications_column_index=self.edge_header.index(PUBLICATIONS_COLUMN),
            )

            # GO/reference validation and all generation completed in preflight.
            # Publication errors must abort the atomic output pair, not silently
            # publish a graph missing its methodological assay declarations.
            if self.assay_kit_mappings:
                if self.assay_nodes_generated:
                    print(f"Writing {len(self.assay_nodes_generated)} assay nodes...")
                    node_writer.writerows(self.assay_nodes_generated)
                    id_idx = self.node_header.index(ID_COLUMN)
                    assay_subclass_edges = []
                    for assay_node in self.assay_nodes_generated:
                        if not assay_node[id_idx]:
                            continue
                        fields = {
                            SUBJECT_COLUMN: assay_node[id_idx],
                            PREDICATE_COLUMN: SUBCLASS_PREDICATE,
                            OBJECT_COLUMN: "MICRO:0000903",
                            RELATION_COLUMN: RDFS_SUBCLASS_OF,
                            PRIMARY_KNOWLEDGE_SOURCE_COLUMN: self.knowledge_source,
                            KNOWLEDGE_LEVEL_COLUMN: KNOWLEDGE_ASSERTION,
                            AGENT_TYPE_COLUMN: MANUAL_AGENT,
                        }
                        assay_subclass_edges.append([fields.get(column, "") for column in self.edge_header])
                    edge_writer.writerows(assay_subclass_edges)
                if self.assay_edges_generated:
                    print(f"Writing {len(self.assay_edges_generated)} assay→entity edges...")
                    edge_writer.writerows(self.assay_edges_generated)
                if self.assay_target_nodes_generated:
                    print(f"Writing {len(self.assay_target_nodes_generated)} assay-target nodes...")
                    node_writer.writerows(self.assay_target_nodes_generated)

            custom_curie_data = yaml.safe_load(cc_file)

            # Generate EC→substrate edges from bacdive_mappings.tsv
            # These represent enzymatic reactions where an enzyme (EC number) acts on a substrate (ChEBI)
            # Note: EC and ChEBI nodes are normally created by the ontologies transform.
            # A missing native ID is not proof of obsolescence or a replacement.
            # Exact reviewed row corrections run before graph output (#1249);
            # other legacy claims retain their original endpoint and label.
            ec_substrate_edges, ec_substrate_stub_nodes = self._generate_ec_substrate_rows(ec_substrate_rows)

            # Write EC→substrate edges
            if ec_substrate_edges:
                print(f"Writing {len(ec_substrate_edges)} EC→substrate edges from bacdive_mappings.tsv...")
                edge_writer.writerows(ec_substrate_edges)
            if ec_substrate_stub_nodes:
                print(f"Writing {len(ec_substrate_stub_nodes)} EC→substrate ChEBI stub nodes...")
                node_writer.writerows(ec_substrate_stub_nodes)

            # ! DEPRECATED 2026-01-12: Old BacDive Mapping file processing.
            # This section has been replaced with comprehensive assay metadata from
            # assay_kits_simple.json which provides:
            # - 503 complete assay nodes (vs 349 incomplete nodes from mappings file)
            # - Rich metadata (names, descriptions, kit info, test types)
            # - Complete coverage of all API kits including growth tests
            # - Proper Biolink v4.3.6 compliant predicates
            #
            # The old approach created:
            # - EC nodes (now created by ontologies transform)
            # - Substrate nodes (now created by ontologies transform)
            # - EC→assay edges using ENZYME_TO_ASSAY_EDGE (deprecated pattern)
            # - Substrate→assay edges
            # - EC→substrate edges
            #
            # New approach (implemented above in lines 1154-1197):
            # - Assay nodes created from assay_kits_simple.json with full metadata
            # - Assay→GO/EC edges (has_output) for enzyme tests
            # - Assay→ChEBI edges (has_input) for chemical tests
            # - Organism→assay edges created in API kit processing loop (lines 2447-2528)
            #
            # Keeping bacdive_mappings.tsv variable for potential future use, but not
            # processing it for assay-related edges/nodes anymore.
            #
            # OLD CODE COMMENTED OUT:
            # assay_nodes_to_write = []
            # assay_edges_to_write = []
            # for assay in bacdive_mappings_list_of_dicts:
            #     ec_id = self._get_enzyme_id(assay)
            #     if ec_id:
            #         ec_id = ec_id.replace(" ", "_")
            #         assay_nodes_to_write.append([...])
            #         assay_edges_to_write.append([...])  # EC→assay edge (deprecated)
            #     substrate_id = self._get_substrate_id(assay)
            #     if substrate_id:
            #         substrate_id = substrate_id.replace(" ", "_")
            #         assay_nodes_to_write.append([...])
            #         assay_edges_to_write.append([...])  # substrate→assay edge
            #     if ec_id and substrate_id:
            #         assay_edges_to_write.append([...])  # EC→substrate edge
            #     if assay_edges_to_write:
            #         edge_writer.writerows(assay_edges_to_write)
            #     if assay_nodes_to_write:
            #         node_writer.writerows(assay_nodes_to_write)

            progress_class = tqdm if show_status else DummyTqdm
            with progress_class(total=len(input_json) + 1, desc="Processing files") as progress:
                for index, record in enumerate(input_json):
                    # Keep record evidence independent of keyword/enzyme field
                    # values; those locals must not replace the record (#1173).
                    record_reference_dois = reference_dois(record)
                    # Build keyword_map for this specific record using JSON paths
                    keyword_map = self._build_keyword_map_from_record(record, custom_curie_data)
                    # * Uncomment this block ONLY if you want to view the split *******
                    # * contents of the JSON file source into YAML files.
                    # import yaml
                    # from kg_microbe.transform_utils.constants import BACDIVE_YAML_DIR
                    # fn: Path = Path(str(BACDIVE_YAML_DIR / key) + ".yaml")
                    # if not fn.is_file():
                    #     with open(str(fn), "w") as outfile:
                    #         yaml.dump(record, outfile)
                    # *******************************************************************

                    # Get "General" information
                    general_info = record.get(GENERAL, {})

                    # Extract BacDive-ID from the new format, fallback to index if not found
                    bacdive_id = general_info.get("BacDive-ID", index)
                    key = str(bacdive_id)
                    chemical_conflict_context = {
                        "record_id": bacdive_id,
                        "record_position": index + 1,
                        "diagnostics": chemical_conflicts,
                    }

                    dsm_number = general_info.get(DSM_NUMBER)

                    # Extract parent dictionaries ONCE to avoid repeated .get() calls
                    external_links = record.get(EXTERNAL_LINKS, {})
                    isolation_dict = record.get(ISOLATION_SAMPLING_ENV_INFO, {})
                    morphology_dict = record.get(MORPHOLOGY, {})
                    physiology_dict = record.get(PHYSIOLOGY_AND_METABOLISM, {})
                    safety_dict = record.get(SAFETY_INFO, {})
                    name_tax_classification = record.get(NAME_TAX_CLASSIFICATION, {})

                    culture_number_from_external_links = None
                    isolation = isolation_dict.get(ISOLATION)
                    isolation_source_categories = isolation_dict.get(ISOLATION_SOURCE_CATEGORIES, [])

                    morphology_multimedia = morphology_dict.get(MULTIMEDIA)
                    morphology_multicellular = morphology_dict.get(MULTICELLULAR_MORPHOLOGY)
                    morphology_colony = morphology_dict.get(COLONY_MORPHOLOGY)
                    morphology_cell = morphology_dict.get(CELL_MORPHOLOGY)
                    morphology_pigmentation = morphology_dict.get(PIGMENTATION)
                    phys_and_metabolism_observation = physiology_dict.get(OBSERVATION)
                    phys_and_metabolism_enzymes = physiology_dict.get(ENZYMES)

                    phys_and_metabolism_metabolite_utilization = physiology_dict.get(METABOLITE_UTILIZATION)
                    phys_and_metabolism_metabolite_production = physiology_dict.get(METABOLITE_PRODUCTION)
                    phys_and_metabolism_metabolite_tests = physiology_dict.get(METABOLITE_TESTS)
                    phys_and_metabolism_API = (
                        {k: v for k, v in physiology_dict.items() if k.startswith("API ")}
                        if any(k.startswith("API ") for k in physiology_dict)
                        else None
                    )
                    phys_and_metabolism_oxygen_tolerance = physiology_dict.get(OXYGEN_TOLERANCE)
                    phys_and_metabolism_spore_formation = physiology_dict.get(SPORE_FORMATION)
                    phys_and_metabolism_halophily = physiology_dict.get(HALOPHILY)
                    phys_and_metabolism_antibiotic_resistance = physiology_dict.get(ANTIBIOTIC_RESISTANCE)
                    phys_and_metabolism_murein_type = physiology_dict.get(MUREIN)
                    phys_and_metabolism_compound_production = physiology_dict.get(COMPOUND_PRODUCTION)
                    phys_and_metabolism_fatty_acid_profile = physiology_dict.get(FATTY_ACID_PROFILE)
                    phys_and_metabolism_tolerance = physiology_dict.get(TOLERANCE)
                    phys_and_metabolism_antibiogram = physiology_dict.get(ANTIBIOGRAM)
                    phys_and_metabolism_nutrition_type = physiology_dict.get(NUTRITION_TYPE)

                    risk_assessment = safety_dict.get(RISK_ASSESSMENT)

                    if EXTERNAL_LINKS_CULTURE_NUMBER in external_links:
                        culture_number_from_external_links = (
                            external_links[EXTERNAL_LINKS_CULTURE_NUMBER] or ""
                        ).split(",")
                        culture_number_translation_table = str.maketrans("", "", '()"')
                        culture_number_from_external_links = [
                            culture_number.translate(culture_number_translation_table).replace('""', "").strip()
                            for culture_number in culture_number_from_external_links
                        ]

                        if dsm_number is None:
                            dsm_number = next(
                                (
                                    re.search(r"DSM (\d+)", item).group(1)
                                    for item in culture_number_from_external_links
                                    if re.search(r"DSM (\d+)", item)
                                ),
                                None,
                            )

                    # SUBJECT part
                    ncbitaxon_id = None
                    ncbi_label = None
                    ncbi_description = None
                    inferred_ncbi_parent = False

                    if NCBITAXON_ID in general_info:
                        if isinstance(general_info[NCBITAXON_ID], list):
                            # Find the best NCBITaxon match (prefer strain-level, fall back to species-level)
                            selected_ncbi = next(
                                (
                                    ncbi
                                    for ncbi in general_info[NCBITAXON_ID]
                                    if MATCHING_LEVEL in ncbi
                                    and (
                                        ncbi[MATCHING_LEVEL] == STRAIN
                                        or (
                                            ncbi[MATCHING_LEVEL] == SPECIES
                                            and not any(
                                                ncbi_temp[MATCHING_LEVEL] == STRAIN
                                                for ncbi_temp in general_info[NCBITAXON_ID]
                                            )
                                        )
                                    )
                                ),
                                None,
                            )
                            if selected_ncbi is not None:
                                ncbitaxon_id = NCBITAXON_PREFIX + str(selected_ncbi[NCBITAXON_ID])
                        else:
                            ncbitaxon_id = NCBITAXON_PREFIX + str(general_info[NCBITAXON_ID][NCBITAXON_ID])
                        ncbi_description = general_info.get(GENERAL_DESCRIPTION, "")
                        ncbi_label = self._get_ncbitaxon_label(ncbitaxon_id)
                        # Deliberately not falling back to ncbi_description here. It is
                        # a free-text sentence about one strain ("... was isolated from
                        # wastewater from paper mill."), and using it as a taxon's name
                        # gave 93 nodes a 130-character sentence for a label -- worse
                        # than being unlabelled, because it passes every "does this node
                        # have a name" check while being unusable. The sentence goes to
                        # the description slot at the write sites instead (#919).

                    # Native input, selected label tier and owned actual native
                    # authority determine fallback choices before any parent is
                    # cached, named, or supplied to deposit-resolution buffers.
                    supplied_parent_withheld = self._taxonomy_evidence_guard.supplied_parent_withheld(index, record)
                    if supplied_parent_withheld:
                        ncbitaxon_id = None
                        ncbi_label = None
                    if ncbitaxon_id is None and not supplied_parent_withheld:
                        ncbitaxon_id, ncbi_label, inferred_ncbi_parent = self._taxonomy_evidence_guard.fallback_choice(
                            index, self.ncbitaxon_fallback_cache
                        )

                    # Create strain node for every BacDive record
                    # Keep the early parent choice separate from later special
                    # inference paths, which do not populate deposit parents.
                    self._taxonomy_evidence_guard.observe_parent_choice(
                        index, record, ncbitaxon_id, inferred_ncbi_parent
                    )
                    # Extract strain designation
                    strain_designation = None
                    if name_tax_classification:
                        if name_tax_classification.get(STRAIN_DESIGNATION):
                            strain_designation = name_tax_classification.get(STRAIN_DESIGNATION).strip()

                    # Construct strain ID using BacDive ID
                    organism_id = self._strain_curie(key)

                    # Construct strain label
                    bacdive_key = BACDIVE_PREFIX.replace(":", "_") + key
                    if strain_designation and ncbitaxon_id:
                        organism_label = f"{bacdive_key} as {strain_designation} of {ncbitaxon_id}"
                    elif ncbitaxon_id:
                        organism_label = f"{bacdive_key} strain of {ncbitaxon_id}"
                    elif name_tax_classification and name_tax_classification.get(FULL_SCIENTIFIC_NAME):
                        scientific_name = name_tax_classification.get(FULL_SCIENTIFIC_NAME)
                        organism_label = f"{bacdive_key} strain of {scientific_name}"
                    else:
                        organism_label = f"{bacdive_key} strain"

                    # Write strain node
                    node_writer.writerow(
                        self._create_node_row(
                            organism_id,
                            NCBI_CATEGORY,
                            organism_label,
                        )
                    )

                    # Write subClassOf edge to NCBITaxon (if available) or infer taxonomic hierarchy
                    if ncbitaxon_id:
                        # Cached and uncached label/rank fallbacks have the
                        # same inferred status; only a supplied taxid is direct.
                        parent_relation = INFERRED_SUBCLASS_RELATION if inferred_ncbi_parent else RDFS_SUBCLASS_OF
                        knowledge_level, agent_type = self._add_edge_metadata(
                            SUBCLASS_PREDICATE, parent_relation, ncbitaxon_id
                        )
                        edge_writer.writerow(
                            [
                                organism_id,
                                SUBCLASS_PREDICATE,
                                ncbitaxon_id,
                                parent_relation,
                                self.knowledge_source,
                                knowledge_level,
                                agent_type,
                            ]
                        )
                    elif name_tax_classification and not supplied_parent_withheld:
                        # Reuse the exact existing provisional node writers;
                        # rejected native identities cannot start another route.
                        self._taxonomy_evidence_guard.emit_fallback_hierarchy(index, self, node_writer, edge_writer)

                    # All feature edges now target the strain node directly (organism_id)
                    # NCBITaxon relationship is preserved via subclass edge (strain -> NCBITaxon)

                    keywords = general_info.get(KEYWORDS, "")
                    nodes_from_keywords = {
                        key: keyword_map[key.lower().replace(" ", "_").replace("-", "_")]
                        for key in keywords
                        if key.lower().replace(" ", "_").replace("-", "_") in keyword_map
                    }

                    # OBJECT PART
                    medium_ids = []
                    medium_labels = []
                    medium_urls = []
                    mediadive_urls = []
                    growth_values = []

                    if CULTURE_AND_GROWTH_CONDITIONS in record and record[CULTURE_AND_GROWTH_CONDITIONS]:
                        if (
                            CULTURE_MEDIUM in record[CULTURE_AND_GROWTH_CONDITIONS]
                            and record[CULTURE_AND_GROWTH_CONDITIONS][CULTURE_MEDIUM]
                        ):
                            media = record[CULTURE_AND_GROWTH_CONDITIONS][CULTURE_MEDIUM]

                            if not isinstance(media, list):
                                media = [media]

                            for medium in media:
                                if CULTURE_LINK in medium and medium[CULTURE_LINK]:
                                    medium_url = str(medium[CULTURE_LINK])

                                    # Skip URLs that are just "None" as string
                                    if medium_url == "None":
                                        continue

                                    medium_id_list = [
                                        medium_url.replace(val, key)
                                        for key, val in BACDIVE_MEDIUM_DICT.items()
                                        if medium_url.startswith(val)
                                    ]

                                    # Handle DSMZ PDF URLs: https://www.dsmz.de/microorganisms/medium/pdf/DSMZ_Medium*.pdf
                                    # introducing variable below to resolve E501 (defaulting on line length limit)
                                    dsmz_medium_pattern = "www.dsmz.de/microorganisms/medium/pdf/DSMZ_Medium"
                                    if not medium_id_list and dsmz_medium_pattern in medium_url:
                                        match = re.search(r"DSMZ_Medium(\d+)\.pdf", medium_url)
                                        if match:
                                            medium_number = match.group(1)
                                            medium_id_list = [f"{MEDIADIVE_MEDIUM_PREFIX}{medium_number}"]
                                    # Track non-matching URLs
                                    if not medium_id_list:
                                        non_matching_media_links.add(medium_url)
                                        continue

                                    medium_label = medium.get(CULTURE_NAME, None)
                                    mediadive_url = medium_url.replace(
                                        BACDIVE_API_BASE_URL, MEDIADIVE_REST_API_BASE_URL
                                    )
                                    # Extract growth value (yes/no/inconsistent/etc.)
                                    growth_value = medium.get(CULTURE_GROWTH, None)

                                    # Store each medium's details in lists
                                    # Note: medium_ids.extend() can add multiple IDs for one medium
                                    # so we need to duplicate growth_value for each ID
                                    num_medium_ids = len(medium_id_list)
                                    medium_ids.extend(medium_id_list)
                                    for _ in range(num_medium_ids):
                                        medium_labels.append(
                                            remove_nextlines(medium_label).translate(translation_table_for_labels)
                                        )
                                        medium_urls.append(medium_url)
                                        mediadive_urls.append(mediadive_url)
                                        growth_values.append(growth_value)

                            for mid, mlabel, murl, mdurl, _growth in zip(
                                medium_ids,
                                medium_labels,
                                medium_urls,
                                mediadive_urls,
                                growth_values,
                                strict=False,
                            ):
                                data = [
                                    BACDIVE_PREFIX + key,
                                    dsm_number,
                                    culture_number_from_external_links,
                                    ncbitaxon_id,
                                    ncbi_description,
                                    str(keywords),
                                    mid,
                                    mlabel,
                                    murl,
                                    mdurl,
                                    isolation,
                                    isolation_source_categories,
                                    morphology_multimedia,
                                    morphology_multicellular,
                                    morphology_colony,
                                    morphology_cell,
                                    morphology_pigmentation,
                                    risk_assessment,
                                ]

                                writer.writerow(data)  # writing the data

                    phys_and_meta_data = [
                        BACDIVE_PREFIX + key,
                        phys_and_metabolism_observation,
                        phys_and_metabolism_enzymes,
                        phys_and_metabolism_metabolite_utilization,
                        phys_and_metabolism_metabolite_production,
                        phys_and_metabolism_metabolite_tests,
                        phys_and_metabolism_API,
                        phys_and_metabolism_oxygen_tolerance,
                        phys_and_metabolism_spore_formation,
                        phys_and_metabolism_halophily,
                        phys_and_metabolism_antibiotic_resistance,
                        phys_and_metabolism_murein_type,
                        phys_and_metabolism_compound_production,
                        phys_and_metabolism_fatty_acid_profile,
                        phys_and_metabolism_tolerance,
                        phys_and_metabolism_antibiogram,
                        phys_and_metabolism_nutrition_type,
                    ]

                    if not all(item is None for item in phys_and_meta_data[1:]):
                        writer_2.writerow(phys_and_meta_data)

                    lpsn = name_tax_classification.get(LPSN)
                    # BacDive → LPSN cross-ref via name-match against the
                    # LPSN GSS index actually consumed by this run. No-op when the CSV
                    # isn't on disk, or when the LPSN block is absent /
                    # ambiguous. Emitted per strain so the merge step
                    # naturally reconciles kgmicrobe.strain:bacdive_<id> with
                    # the LPSN transform's lpsn:<record_no> nodes when both
                    # sources ingest the same taxonomy.
                    lpsn_record_no = self._lookup_lpsn(lpsn, ordinal=index) if lpsn else None
                    if lpsn_record_no:
                        # Subject must be the strain node this transform
                        # actually emits (``kgmicrobe.strain:bacdive_NNN``).
                        # ``bacdive:NNN`` is never written as a node row, so
                        # using it here left every one of these edges orphaned
                        # and KGX synthesized a bare NamedThing stub per strain.
                        strain_curie = self._strain_curie(key)
                        # ``biolink:subclass_of`` matches how this transform
                        # already relates the same strain nodes to their
                        # NCBITaxon species. Both endpoints are typed
                        # biolink:OrganismTaxon, i.e. class-like, so the
                        # instance-of reading behind biolink:in_taxon
                        # contradicts the node typing in use.
                        knowledge_level, agent_type = self._add_edge_metadata(
                            SUBCLASS_PREDICATE, RDFS_SUBCLASS_OF, f"lpsn:{lpsn_record_no}"
                        )
                        edge_writer.writerow(
                            [
                                strain_curie,
                                SUBCLASS_PREDICATE,
                                f"lpsn:{lpsn_record_no}",
                                RDFS_SUBCLASS_OF,
                                self.knowledge_source,
                                knowledge_level,
                                agent_type,
                                "",  # value
                                "",  # unit
                            ]
                        )
                    synonyms = lpsn.get(SYNONYMS, {}) if lpsn and SYNONYMS in lpsn else None
                    if isinstance(synonyms, list):
                        synonym_parsed = " | ".join(synonym.get(SYNONYM, {}) for synonym in synonyms)
                    elif isinstance(synonyms, dict):
                        synonym_parsed = synonyms.get(SYNONYM, {})
                    else:
                        synonym_parsed = None

                    name_tax_classification_data = [
                        BACDIVE_PREFIX + key,
                        ncbitaxon_id,
                        name_tax_classification.get(DOMAIN),
                        name_tax_classification.get(PHYLUM),
                        name_tax_classification.get(CLASS),
                        name_tax_classification.get(ORDER),
                        name_tax_classification.get(FAMILY),
                        name_tax_classification.get(GENUS),
                        name_tax_classification.get(SPECIES),
                        name_tax_classification.get(FULL_SCIENTIFIC_NAME),
                        name_tax_classification.get(STRAIN_DESIGNATION),
                        name_tax_classification.get(TYPE_STRAIN),
                        synonym_parsed,
                        lpsn,
                    ]

                    # Biosafety level routing is now driven by
                    # mappings/bacdive_phenotype_routing.tsv
                    # (biosafety_level -> METPO:1001101) — no inline call needed,
                    # the loop below picks it up alongside the morphology /
                    # physiology rows.

                    # Pathogenicity - extracted from Safety information.risk assessment
                    # Paths:
                    #   - "Safety information.risk assessment.pathogenicity human"
                    #   - "Safety information.risk assessment.pathogenicity animal"
                    #   - "Safety information.risk assessment.pathogenicity plant"
                    # Note: Information from the above paths in being pulled in in a "hardcoded"
                    # manner and not by referencing any mapping column values from the METPO
                    # sheet. In the future we will be moving away from this behavior and making
                    # sure we appropriately use mappings from a decided sheet called
                    # "source_mappings" sheet
                    self._process_pathogenicity(record, organism_id, key, node_writer, edge_writer)

                    if not all(item is None for item in name_tax_classification_data[2:]):
                        writer_3.writerow(name_tax_classification_data)

                    # Medium edges - link to strain organism_id, create NCBITaxon node if needed
                    if medium_ids:
                        for mid, mlabel, growth in zip(medium_ids, medium_labels, growth_values, strict=False):
                            # Create nodes for medium and NCBITaxon (if available)
                            nodes_data_to_write = [
                                self._create_node_row(mid, MEDIUM_CATEGORY, mlabel),
                            ]
                            if ncbitaxon_id:
                                nodes_data_to_write.append(
                                    self._create_node_row(
                                        ncbitaxon_id,
                                        NCBI_CATEGORY,
                                        ncbi_label or ncbitaxon_id,
                                        description=None if ncbi_label else ncbi_description,
                                    )
                                )

                            node_writer.writerows(nodes_data_to_write)

                            self._write_medium_edges(organism_id, mid, growth, edge_writer)

                    if nodes_from_keywords:
                        # Convert to manual CHEBI ID for keywords (cache lookups to avoid duplicates)
                        keyword_to_chebi = {}
                        for _, value in nodes_from_keywords.items():
                            keyword = value[CURIE_COLUMN].split(":")[1]
                            chebi_id = self._lookup_chebi_by_name(keyword) or value[CURIE_COLUMN]
                            keyword_to_chebi[value[CURIE_COLUMN]] = chebi_id

                        nodes_data_to_write = [
                            self._create_node_row(
                                keyword_to_chebi[value[CURIE_COLUMN]],
                                value[CATEGORY_COLUMN],
                                value[NAME_COLUMN],
                            )
                            for _, value in nodes_from_keywords.items()
                        ]
                        if ncbitaxon_id:
                            nodes_data_to_write.append(
                                self._create_node_row(
                                    ncbitaxon_id,
                                    NCBI_CATEGORY,
                                    ncbi_label or ncbitaxon_id,
                                    description=None if ncbi_label else ncbi_description,
                                )
                            )

                        node_writer.writerows(nodes_data_to_write)

                        for _, value in nodes_from_keywords.items():
                            # Create edge from organism to keyword/CHEBI
                            object_id = keyword_to_chebi[value[CURIE_COLUMN]]
                            relation = relation_for_predicate(value[PREDICATE_COLUMN])
                            knowledge_level, agent_type = self._add_edge_metadata(
                                value[PREDICATE_COLUMN], relation, object_id
                            )
                            edge_writer.writerow(
                                [
                                    organism_id,
                                    value[PREDICATE_COLUMN],
                                    object_id,
                                    relation,
                                    self.knowledge_source,
                                    knowledge_level,
                                    agent_type,
                                ]
                            )

                    if culture_number_from_external_links:
                        for culture_number in culture_number_from_external_links:
                            # Clean culture number: replace spaces with hyphens and remove colons
                            # to avoid malformed CURIEs like "strain:NRRL-:-NRS-341"
                            culture_number_cleaned = culture_number.strip().replace(" ", "-").replace(":", "-")
                            strain_curie = (
                                STRAIN_PREFIX + culture_number_cleaned if len(culture_number_cleaned) > 3 else None
                            )
                            strain_label = culture_number.strip() if len(culture_number_cleaned) > 3 else None
                            if strain_curie and strain_label:
                                # The node is buffered too: whether it needs a description
                                # saying its claimants disagreed is not knowable until every
                                # record citing it has been read (#907).
                                deposit_labels.setdefault(strain_curie, strain_label)
                                # Buffer the record -> deposit link, mirroring the edge
                                # LPSN emits onto these same CURIEs
                                # (``lpsn.py::_make_close_match_edge``). It cannot be
                                # written yet: ``biolink:close_match`` is symmetric and
                                # maps to ``SEMMEDDB:same_as``, so on a deposit whose
                                # claimants turn out to be unrelated organisms it would
                                # assert an equivalence between them (#899).
                                deposit_citations.append((organism_id, strain_curie))
                                # Record this record's claim about the deposit's parent
                                # taxon. The edge itself is written after the loop, once
                                # every record that cites this deposit has been seen (#892).
                                # A record whose ambiguous supplied taxids were withheld
                                # claims nothing here; the taxonomy guard adds its
                                # candidates to resolution as contest evidence (#1421).
                                if ncbitaxon_id:
                                    deposit_parent_claims.setdefault(strain_curie, {}).setdefault(
                                        ncbitaxon_id, []
                                    ).append(key)

                    if phys_and_metabolism_enzymes:
                        # Normalize to list
                        enzyme_list = []
                        if isinstance(phys_and_metabolism_enzymes, list):
                            enzyme_list = phys_and_metabolism_enzymes
                        elif isinstance(phys_and_metabolism_enzymes, dict):
                            enzyme_list = [phys_and_metabolism_enzymes]
                        else:
                            print(f"{phys_and_metabolism_enzymes} data not recorded.")

                        # Process each enzyme entry
                        enzyme_data = []
                        for enzyme in enzyme_list:
                            if not isinstance(enzyme, dict):
                                continue

                            activity = enzyme.get(ACTIVITY_KEY)
                            ec_number = enzyme.get(EC_KEY)
                            enzyme_label = enzyme.get("value")

                            # Only process if we have an EC number and activity mapping
                            if not ec_number or activity not in self.metpo_enzyme_mappings:
                                continue

                            # Get METPO predicate from mapping
                            metpo_predicate = self.metpo_enzyme_mappings[activity]["curie"]

                            enzyme_data.append(
                                {
                                    "ec_id": f"{EC_PREFIX}{ec_number}",
                                    "label": enzyme_label,
                                    "predicate": metpo_predicate,
                                }
                            )

                        if enzyme_data:
                            # Write enzyme nodes (EC terms)
                            enzyme_nodes_to_write = [
                                self._create_node_row(item["ec_id"], EC_CATEGORY, item["label"]) for item in enzyme_data
                            ]
                            node_writer.writerows(enzyme_nodes_to_write)

                            # Write edges from organism to enzymes using METPO predicates
                            for item in enzyme_data:
                                relation = relation_for_predicate(item["predicate"])
                                knowledge_level, agent_type = self._add_edge_metadata(
                                    item["predicate"], relation, item["ec_id"]
                                )
                                edge_writer.writerow(
                                    [
                                        organism_id,
                                        item["predicate"],
                                        item["ec_id"],
                                        relation,
                                        self.knowledge_source,
                                        knowledge_level,
                                        agent_type,
                                    ]
                                )

                    if phys_and_metabolism_metabolite_utilization:
                        self._emit_metabolite_utilization(
                            phys_and_metabolism_metabolite_utilization,
                            organism_id,
                            node_writer,
                            edge_writer,
                            record_reference_dois,
                            conflict_context=chemical_conflict_context,
                        )

                    if phys_and_metabolism_metabolite_production:
                        metabolite_production_data = None
                        if isinstance(phys_and_metabolism_metabolite_production, list):
                            metabolite_production_data = []
                            for metabolite in phys_and_metabolism_metabolite_production:
                                # Process metabolites that have CHEBI ID
                                if METABOLITE_CHEBI_KEY in metabolite:
                                    chebi_key = f"{CHEBI_PREFIX}{metabolite[METABOLITE_CHEBI_KEY]}"
                                    production = metabolite.get(PRODUCTION_KEY)

                                    # Look up METPO predicate directly using production value (yes/no)
                                    metpo_predicate = None
                                    metpo_label = None
                                    if production and production in self.metpo_metabolite_production_mappings:
                                        metpo_predicate = self.metpo_metabolite_production_mappings[production]["curie"]
                                        metpo_label = self.metpo_metabolite_production_mappings[production]["label"]

                                    # Only add if we found a METPO predicate mapping
                                    if metpo_predicate:
                                        metabolite_production_data.append(
                                            {
                                                "chebi_key": chebi_key,
                                                "metabolite_name": metabolite[METABOLITE_KEY],
                                                "production": production,
                                                "metpo_predicate": metpo_predicate,
                                                "metpo_label": metpo_label,
                                            }
                                        )

                        elif isinstance(phys_and_metabolism_metabolite_production, dict):
                            production = phys_and_metabolism_metabolite_production.get(PRODUCTION_KEY)
                            if phys_and_metabolism_metabolite_production.get(METABOLITE_CHEBI_KEY):
                                chebi_key = (
                                    f"{CHEBI_PREFIX}"
                                    f"{phys_and_metabolism_metabolite_production.get(METABOLITE_CHEBI_KEY)}"
                                )
                                metabolite_value = phys_and_metabolism_metabolite_production.get(METABOLITE_KEY)

                                # Look up METPO predicate directly using production value (yes/no)
                                metpo_predicate = None
                                metpo_label = None
                                if production and production in self.metpo_metabolite_production_mappings:
                                    metpo_predicate = self.metpo_metabolite_production_mappings[production]["curie"]
                                    metpo_label = self.metpo_metabolite_production_mappings[production]["label"]

                                if metpo_predicate:
                                    metabolite_production_data = [
                                        {
                                            "chebi_key": chebi_key,
                                            "metabolite_name": metabolite_value,
                                            "production": production,
                                            "metpo_predicate": metpo_predicate,
                                            "metpo_label": metpo_label,
                                        }
                                    ]
                        else:
                            print(f"{phys_and_metabolism_metabolite_production} data not recorded.")

                        if metabolite_production_data:
                            # Write metabolite nodes
                            metabolite_production_nodes_to_write = []
                            for item in metabolite_production_data:
                                prod_enrich = (
                                    self.chemical_loader.get_node_enrichment(item["chebi_key"])
                                    if self.chemical_loader is not None
                                    else {"xref": "", "synonym": ""}
                                )
                                metabolite_production_nodes_to_write.append(
                                    self._create_node_row(
                                        item["chebi_key"],
                                        self._get_chebi_category(item["chebi_key"]),
                                        item["metabolite_name"],
                                        xref=prod_enrich["xref"] or None,
                                        synonym=prod_enrich["synonym"] or None,
                                    )
                                )
                            node_writer.writerows(metabolite_production_nodes_to_write)

                            # Write edges with METPO predicates
                            for item in metabolite_production_data:
                                relation = relation_for_predicate(item["metpo_predicate"])
                                knowledge_level, agent_type = self._add_edge_metadata(
                                    item["metpo_predicate"], relation, item["chebi_key"]
                                )
                                edge_writer.writerow(
                                    [
                                        organism_id,
                                        item["metpo_predicate"],
                                        item["chebi_key"],
                                        relation,
                                        self.knowledge_source,
                                        knowledge_level,
                                        agent_type,
                                    ]
                                )

                    # Process each phenotype field using path-based extraction
                    # from the METPO tree. The (bacdive_field, metpo_parent_id)
                    # pairs are loaded from
                    # ``mappings/bacdive_phenotype_routing.tsv`` at __init__
                    # — edit that TSV (not this loop) to add or change a
                    # phenotype routing rule.
                    for routing in self.phenotype_routing:
                        self._process_phenotype_by_metpo_parent(
                            record,
                            routing["metpo_parent_id"],
                            organism_id,
                            key,
                            node_writer,
                            edge_writer,
                        )

                    if phys_and_metabolism_API:
                        # Process each API key separately (e.g. "API zym", "API coryne", etc.)
                        for assay_name, assay_data in phys_and_metabolism_API.items():
                            # Check if we have mapping data for this kit
                            if assay_name not in self.assay_kit_mappings:
                                # Skip unmapped API kits
                                continue

                            # Use the new assay kit mappings
                            kit_data = self.assay_kit_mappings[assay_name]
                            kit_mappings = kit_data.get("wells", {})
                            metpo_predicates = kit_data.get("metpo_predicates", {})

                            # Process each well/test result directly from assay_data
                            # assay_data is a dict like {"GLY": "+", "ERY": "-", "@ref": 117142, ...}
                            if not isinstance(assay_data, dict):
                                continue

                            for test_label, test_result in assay_data.items():
                                # Skip metadata fields like "@ref"
                                if test_label.startswith("@"):
                                    continue

                                # Skip if not in the mapping or if no result
                                if test_label not in kit_mappings:
                                    continue

                                # Get the mapping info for this test
                                test_info = kit_mappings[test_label]
                                test_type = test_info["type"]

                                if test_type == "enzyme":
                                    # Use METPO enzyme activity mapping
                                    if test_result not in self.metpo_enzyme_mappings:
                                        continue

                                    metpo_predicate_info = self.metpo_enzyme_mappings[test_result]
                                    metpo_predicate = metpo_predicate_info["curie"]
                                    metpo_relation = relation_for_predicate(metpo_predicate)

                                    # Create edges for both GO terms and EC numbers
                                    go_terms = test_info.get("go_terms", [])
                                    ec_numbers = test_info.get("ec_number", [])

                                    # Process GO terms
                                    if go_terms:
                                        for go_term in go_terms:
                                            # Write edge from organism to GO term
                                            knowledge_level, agent_type = self._add_edge_metadata(
                                                metpo_predicate, metpo_relation, go_term
                                            )
                                            edge_writer.writerow(
                                                [
                                                    organism_id,
                                                    metpo_predicate,
                                                    go_term,
                                                    metpo_relation,
                                                    self.knowledge_source,
                                                    knowledge_level,
                                                    agent_type,
                                                ]
                                            )

                                    # Process EC numbers
                                    if ec_numbers:
                                        for ec_number in ec_numbers:
                                            ec_id = f"{EC_PREFIX}{ec_number}"
                                            # Write edge from organism to EC number
                                            knowledge_level, agent_type = self._add_edge_metadata(
                                                metpo_predicate, metpo_relation, ec_id
                                            )
                                            edge_writer.writerow(
                                                [
                                                    organism_id,
                                                    metpo_predicate,
                                                    ec_id,
                                                    metpo_relation,
                                                    self.knowledge_source,
                                                    knowledge_level,
                                                    agent_type,
                                                ]
                                            )

                                    # NEW: Add organism → assay edge (dual-edge pattern)
                                    # This is in addition to the direct organism→GO/EC edges above
                                    if go_terms or ec_numbers:
                                        # Build assay ID: assay:{kit_name}_{well_name}
                                        assay_id = f"{ASSAY_PREFIX}{assay_name}_{test_label}".replace(" ", "_")

                                        # Write organism→assay edge using same METPO predicate
                                        knowledge_level, agent_type = self._add_edge_metadata(
                                            metpo_predicate, metpo_relation, assay_id
                                        )
                                        edge_writer.writerow(
                                            [
                                                organism_id,
                                                metpo_predicate,
                                                assay_id,
                                                metpo_relation,
                                                self.knowledge_source,
                                                knowledge_level,
                                                agent_type,
                                            ]
                                        )

                                    # Skip if neither GO terms nor EC numbers are available
                                    if not go_terms and not ec_numbers:
                                        continue

                                elif test_type == "chemical":
                                    # Handle chemical substrates using METPO predicates
                                    # Map the test result sign ("+", "-") to the appropriate predicate
                                    if test_result == "+":
                                        predicate_info = metpo_predicates.get("positive", {})
                                    elif test_result == "-":
                                        predicate_info = metpo_predicates.get("negative", {})
                                    else:
                                        # Skip unknown results
                                        continue

                                    metpo_predicate = predicate_info.get("id")
                                    if not metpo_predicate:
                                        continue
                                    metpo_relation = relation_for_predicate(metpo_predicate)

                                    # Get ChEBI IDs for this chemical. Target stub nodes are
                                    # emitted upfront by generate_assay_entity_nodes — covers
                                    # obsolete IDs missing from chebi_nodes.tsv (CHEBI:17004 etc.).
                                    chebi_ids = test_info.get("chebi_id", [])

                                    if chebi_ids:
                                        for chebi_id in chebi_ids:
                                            # Write edge from organism to ChEBI chemical
                                            knowledge_level, agent_type = self._add_edge_metadata(
                                                metpo_predicate, metpo_relation, chebi_id
                                            )
                                            edge_writer.writerow(
                                                [
                                                    organism_id,
                                                    metpo_predicate,
                                                    chebi_id,
                                                    metpo_relation,
                                                    self.knowledge_source,
                                                    knowledge_level,
                                                    agent_type,
                                                ]
                                            )

                                        # NEW: Add organism → assay edge (dual-edge pattern)
                                        # This is in addition to the direct organism→ChEBI edges above.
                                        # Build assay ID: assay:{kit_name}_{well_name}
                                        assay_id = f"{ASSAY_PREFIX}{assay_name}_{test_label}".replace(" ", "_")

                                        # The assay node carries provenance for the trait claim, not the
                                        # trait itself, so it must NOT use the trait predicate (ferments /
                                        # assimilates etc.) — that would map an organism to a procedure as
                                        # if it were a substrate, violating the predicate's biolink-mapped
                                        # range.
                                        #
                                        # BACDIVE_ASSAY_PREDICATE is METPO:2000511, which upstream has
                                        # obsoleted with no successor declared. It is still emitted
                                        # deliberately and is the single entry on the known-deprecated
                                        # allowlist in tests/test_no_deprecated_metpo_terms.py — see #909
                                        # for why no live term replaces it, and metpo#461 for the upstream
                                        # modelling that would.
                                        assay_predicate = BACDIVE_ASSAY_PREDICATE
                                        assay_relation = relation_for_predicate(assay_predicate)
                                        knowledge_level, agent_type = self._add_edge_metadata(
                                            assay_predicate, assay_relation, assay_id
                                        )
                                        edge_writer.writerow(
                                            [
                                                organism_id,
                                                assay_predicate,
                                                assay_id,
                                                assay_relation,
                                                self.knowledge_source,
                                                knowledge_level,
                                                agent_type,
                                            ]
                                        )

                    # REPLACEMENT: simple approach — each Cat1, Cat2, Cat3 becomes a node + edge to organism

                    all_values = isolation_categories.emit_category_attributes(
                        self,
                        isolation_source_categories,
                        isolation_dict,
                        organism_id,
                        node_writer,
                        edge_writer,
                        isolation_audit_writer,
                        isolation_category_policy,
                        native_record_id=general_info.get("BacDive-ID"),
                        native_record=record,
                        clinical_handler=partial(
                            self._scoped_isolation_leaf,
                            record=record,
                            ncit_audit_writer=ncit_audit_writer,
                            isolation=isolation_dict,
                            organism_id=organism_id,
                            native_record_id=general_info.get("BacDive-ID"),
                            node_writer=node_writer,
                            edge_writer=edge_writer,
                            audit_writer=clinical_audit_writer,
                            policy=clinical_category_policy,
                        ),
                    )

                    # Normalize strings (strip + translate)
                    all_values = [val.strip().translate(translation_table_for_ids) for val in all_values]

                    # Create a node and an edge to the organism for each isolation source.
                    # Prefer a curated ontology CURIE (UBERON, ENVO, NCBITaxon, ...) when the
                    # mapping table has a trusted entry for this label; the matching ontology
                    # node is supplied by the ontologies transform on merge. Otherwise fall
                    # back to the historical ``isolation_source:<label>`` placeholder node.
                    for isol_source in all_values:
                        mapping = self.isolation_source_mappings.get(normalize_isolation_source_label(isol_source))
                        predicate_override: Optional[str] = None
                        if mapping is not None:
                            subject_id = mapping[0]
                            mapped_label = mapping[1]
                            # mapping = (object_id, object_label, object_source, predicate_override)
                            predicate_override = mapping[3] if len(mapping) > 3 else None

                            if predicate_override:
                                # Quality-aware emit (PATO targets via METPO:2000067/2000068).
                                # The PATO node is supplied by the ontologies transform
                                # (PATO is in ONTOLOGIES_MAP), so no node write here. The
                                # edge direction is INVERTED relative to the standard
                                # location_of shape: organism is the subject, the PATO
                                # quality is the object, and the predicate carries the
                                # "isolated from {host,environment} with quality" semantics.
                                knowledge_level, agent_type = self._add_edge_metadata(
                                    predicate_override, predicate_override, subject_id
                                )
                                edge_writer.writerow(
                                    [
                                        organism_id,
                                        predicate_override,
                                        subject_id,
                                        predicate_override,
                                        self.knowledge_source,
                                        knowledge_level,
                                        agent_type,
                                    ]
                                )
                                continue

                            # Stub-prefix targets (PRIDE, PCO, ...) point at ontologies the
                            # ontologies transform does not load — only a tiny number of
                            # distinct IDs are referenced (3 PRIDE, 1 active PCO), so we
                            # emit a thin node row here instead of pulling in the full
                            # ontology. Loaded-ontology targets (UBERON, ENVO, ...) get
                            # their canonical node from the ontologies transform.
                            #
                            # NCIT, mesh, BTO, PO, and MICRO stub nodes are NOT emitted
                            # here — the OntologiesStubsTransform
                            # (kg_microbe/transform_utils/ontologies_stubs/) writes
                            # label+synonym+xref-enriched stubs from the SemSQL DBs
                            # (NCIT/mesh/BTO/PO) or the obograph JSON (MICRO), which
                            # is strictly richer than the label-only fallback below.
                            # Emitting both here and there would produce duplicate node
                            # rows that the merge would have to dedupe. The PRIDE/PCO/
                            # GENEPIO/FAO/SNOMED prefixes stay on the inline path
                            # because each has 1-3 IDs in the whole repo — not
                            # worth a SemSQL fetch. (BTO was originally in that group
                            # too but moved to the SemSQL path after the MIM
                            # 2026-05-18 republish added `BTO:0004304 cell lysate`,
                            # doubling its in-repo footprint. PO and MICRO were
                            # promoted from full-ontology loading to the stub path
                            # in May 2026 because each has ~30 or fewer referenced
                            # CURIEs but contributes thousands of unrelated nodes
                            # when loaded fully.)
                            stub_prefix = subject_id.split(":", 1)[0] if ":" in subject_id else ""
                            if stub_prefix in STUB_ONTOLOGY_PREFIXES and stub_prefix not in {
                                "NCIT",
                                "mesh",
                                "BTO",
                                "PO",
                                "MICRO",
                            }:
                                node_writer.writerow(
                                    self._create_node_row(
                                        subject_id,
                                        STUB_ONTOLOGY_CATEGORY,
                                        mapped_label or isol_source,
                                    )
                                )
                            elif stub_prefix == "NCBITaxon" and subject_id not in self.ncbitaxon_labels:
                                # The prefix guard above permits NCBITaxon because the
                                # ontologies transform loads it — but that transform
                                # emits a *trimmed* taxonomy, so permission at prefix
                                # granularity does not imply the specific id is there.
                                # 8 of the 22 trusted NCBITaxon targets are absent
                                # (Nematoda, Annelida, Crustacea, Tunicata, Fishes,
                                # Salmonidae, Amphibia, Reptilia) and reached the merged
                                # graph as `biolink:NamedThing` with no label (#790).
                                #
                                # The ones that ARE typed are typed by accident: ENVO's
                                # import closure happens to carry 193 NCBITaxon nodes,
                                # Mammalia among them. Which host taxa resolve should not
                                # depend on that, so emit a typed stub for any the trim
                                # dropped. OrganismTaxon, not STUB_ONTOLOGY_CATEGORY —
                                # these are taxa, and typing them as OntologyClass is
                                # what breaks the Biolink domain check on `location_of`.
                                node_writer.writerow(
                                    self._create_node_row(
                                        subject_id,
                                        NCBI_CATEGORY,
                                        mapped_label or isol_source,
                                    )
                                )
                        else:
                            subject_id = ISOLATION_SOURCE_PREFIX + isol_source.lower()
                            # Only write a placeholder node when no ontology mapping exists;
                            # mapped CURIEs get their canonical node from the ontologies transform.
                            # Note: we deliberately do NOT add a blanket
                            # ``biolink:subclass_of ENVO:01000254`` edge for these
                            # placeholders. Many unmapped labels are NOT environmental
                            # materials (e.g. 'Human', 'Leaf-Phyllosphere',
                            # 'host_animal_endotherm_intratissue' are hosts / anatomy /
                            # niches), and a blanket parent assertion would poison the
                            # hierarchy for downstream reasoning over source type
                            # (Codex review #558). Placeholders stay unparented until a
                            # vetted host/anatomy/environment mapping is added to
                            # mappings/isolation_source_to_ontology.tsv.
                            node_writer.writerow(
                                self._create_node_row(
                                    subject_id,
                                    ISOLATION_SOURCE_CATEGORY,
                                    isol_source,
                                )
                            )
                        # Write edge from the isolation source to organism
                        # knowledge_source, not source_name: the bare "bacdive" that used
                        # to land here is not a CURIE, and 228,738 location_of edges
                        # shipped with it while every other edge said infores:bacdive (#432).
                        knowledge_level, agent_type = self._add_edge_metadata(
                            NCBI_TO_ISOLATION_SOURCE_EDGE, LOCATION_OF, organism_id
                        )
                        edge_writer.writerow(
                            [
                                subject_id,
                                NCBI_TO_ISOLATION_SOURCE_EDGE,
                                organism_id,
                                LOCATION_OF,
                                self.knowledge_source,
                                knowledge_level,
                                agent_type,
                            ]
                        )

                    if phys_and_metabolism_antibiotic_resistance and len(phys_and_metabolism_antibiotic_resistance) > 0:
                        self.ar_nodes_data_to_write = []
                        self.ar_edges_data_to_write = []

                        if isinstance(phys_and_metabolism_antibiotic_resistance, list):
                            for item_index, item in enumerate(phys_and_metabolism_antibiotic_resistance):
                                if item.get(CHEBI_KEY):
                                    self._process_antibiotic_resistance(
                                        item,
                                        organism_id,
                                        key,
                                        references=record_reference_dois,
                                        source_path=[PHYSIOLOGY_AND_METABOLISM, ANTIBIOTIC_RESISTANCE, item_index],
                                        conflict_context=chemical_conflict_context,
                                    )
                        elif isinstance(phys_and_metabolism_antibiotic_resistance, dict):
                            if phys_and_metabolism_antibiotic_resistance.get(CHEBI_KEY):
                                self._process_antibiotic_resistance(
                                    phys_and_metabolism_antibiotic_resistance,
                                    organism_id,
                                    key,
                                    references=record_reference_dois,
                                    source_path=[PHYSIOLOGY_AND_METABOLISM, ANTIBIOTIC_RESISTANCE],
                                    conflict_context=chemical_conflict_context,
                                )

                        if self.ar_edges_data_to_write and self.ar_nodes_data_to_write:
                            node_writer.writerows(self.ar_nodes_data_to_write)
                            edge_writer.writerows(self.ar_edges_data_to_write)

                    if phys_and_metabolism_antibiogram and len(phys_and_metabolism_antibiogram) > 0:
                        if isinstance(phys_and_metabolism_antibiogram, list):
                            for dictionary in phys_and_metabolism_antibiogram:
                                self._process_metabolites(dictionary, organism_id, key, node_writer, edge_writer)
                                self._process_medium(dictionary, organism_id, key, edge_writer)
                        elif isinstance(phys_and_metabolism_antibiogram, dict):
                            self._process_metabolites(
                                phys_and_metabolism_antibiogram,
                                organism_id,
                                key,
                                node_writer,
                                edge_writer,
                            )
                            self._process_medium(phys_and_metabolism_antibiogram, organism_id, key, edge_writer)

                    progress.set_description(f"Processing BacDive file: {str(index)}.yaml")
                    # After each iteration, call the update method to advance the progress bar.
                    progress.update()

                # Resolve the buffered culture-collection deposit claims: assert a
                # parent only where every record citing the deposit supports it (#892).
                resolved_deposits, contested_deposits = self._taxonomy_evidence_guard.resolve_deposits(
                    deposit_parent_claims,
                    lambda: resolve_adapter(self.ncbi_impl),
                )
                # A deposit whose claimants are taxonomically disjoint is a designation
                # two unrelated organisms happen to share, not one identifier. Linking a
                # record to it with a symmetric, same_as-mapped predicate would put those
                # organisms two hops apart over close_match, so the citation is recorded
                # in the claims report instead of asserted in the graph (#899).
                # Citing records that contributed neither a claim nor withheld candidates
                # are named too, so a suppression they caused is traceable (#1421).
                citing_records = {}
                for citing_record, cited_deposit in deposit_citations:
                    citing_records.setdefault(cited_deposit, set()).add(
                        citing_record.removeprefix(self._strain_curie(""))
                    )
                other_citers = {
                    curie: sorted(
                        citing_records.get(curie, set())
                        - {key for keys in parents.values() for key in keys}
                        - set(withheld)
                    )
                    for curie, parents, _, _, withheld in contested_deposits
                }
                contested_claims = {
                    curie: (parents, withheld, other_citers[curie], resolution)
                    for curie, parents, resolution, _, withheld in contested_deposits
                }
                unsafe_deposits = {
                    curie
                    for curie, _, resolution, _, _ in contested_deposits
                    if not resolution_asserts_a_parent(resolution)
                }
                for strain_curie, strain_label in deposit_labels.items():
                    node_writer.writerow(
                        self._create_node_row(
                            strain_curie,
                            NCBI_CATEGORY,
                            strain_label,
                            description=(
                                contested_deposit_description(*contested_claims[strain_curie])
                                if strain_curie in unsafe_deposits
                                else None
                            ),
                        )
                    )

                for organism_curie, strain_curie in deposit_citations:
                    if strain_curie in unsafe_deposits:
                        continue
                    knowledge_level, agent_type = self._add_edge_metadata(SAME_AS_PREDICATE, EXACT_MATCH, strain_curie)
                    edge_writer.writerow(
                        [
                            organism_curie,
                            SAME_AS_PREDICATE,
                            strain_curie,
                            EXACT_MATCH,
                            self.knowledge_source,
                            knowledge_level,
                            agent_type,
                        ]
                    )

                for strain_curie, deposit_parent_id in resolved_deposits:
                    fields = self._taxonomy_evidence_guard.classify_deposit(
                        strain_curie, deposit_parent_id, deposit_parent_claims[strain_curie]
                    )
                    edge_writer.writerow([fields.get(column, "") for column in self.edge_header])

                # Write metabolite_map to a file
                if len(METABOLITE_MAP) > 0 and not Path(METABOLITE_MAPPING_FILE).is_file():
                    with open(METABOLITE_MAPPING_FILE, "w") as f:
                        json.dump(METABOLITE_MAP, f, indent=4)

            ec_substrate_admission.verify()
            self._ncit_category_claim_guard.finish(self.consumed_input_snapshots)
            taxonomy_evidence.prepare_source_declarations(
                self, NCBITAXON_NODES_FILE, CUSTOM_CURIES_YAML_FILE, custom_curie_data
            )
            self._taxonomy_evidence_guard.complete(
                deposit_parent_claims, resolved_deposits, contested_deposits, taxonomy_audit_writer
            )
            self.verify_consumed_inputs()

        self._ncit_category_claim_guard.mark_output_ready(self.consumed_input_snapshots)
        self._taxonomy_evidence_guard.mark_output_ready(self.consumed_input_snapshots)
        self._ncit_claim_output_ready = True
        self.record_producer_audit(EC_SUBSTRATE_AUDIT_FILE)
        self.record_producer_audit(isolation_categories.AUDIT_FILE)
        self.record_producer_audit(clinical_categories.AUDIT_FILE)
        self.record_producer_audit(ncit_category_claims.AUDIT_FILE)
        self.record_producer_audit(taxonomy_evidence.AUDIT_FILE)

        # Write non-matching media links to a file
        media_links_file = os.path.join(self.output_dir, "bacdive_media_links.txt")
        with atomic_write(media_links_file) as f:
            f.write("# Non-matching media links found in BacDive data\n")
            f.write(f"# Total unique non-matching links: {len(non_matching_media_links)}\n")
            f.write("# These links do not match the https://mediadive.dsmz.de/medium/ pattern\n\n")
            for link in sorted(non_matching_media_links):
                f.write(f"{link}\n")

        # Every culture-collection deposit whose claiming records disagreed on the
        # parent taxon, and what became of it: `collapsed` rows carry the shared
        # ancestor that was asserted, `suppressed` rows got no subclass_of edge at
        # all. Both belong here — the file answers "what happened to this deposit
        # and why", not just "which ones lost their edge" (#892, #898).
        #
        # Written atomically: an absent or truncated report reads exactly like
        # "nothing was contested", which is the silent failure this file exists to
        # prevent (#903).
        claims_file = os.path.join(self.output_dir, BACDIVE_DEPOSIT_CLAIMS_FILE)
        with atomic_write(claims_file, newline="") as f:
            claims_writer = tsv_writer(f)
            claims_writer.writerow(DEPOSIT_CONFLICT_HEADER)
            claims_writer.writerows(deposit_conflict_rows(contested_deposits, other_citers))
        resolution_counts = Counter(resolution for _, _, resolution, _, _ in contested_deposits)
        logger.info(
            "[bacdive] culture-collection deposits claimed by disagreeing records: "
            "%s collapsed to the taxon every claimant entails, %s disjoint, "
            "%s undecidable because ancestry for %s taxa could not be read, "
            "%s unresolved because a withheld record's candidates could not be reconciled; "
            "%s contested by records whose ambiguous supplied taxids were withheld "
            "(all listed in %s)",
            f"{resolution_counts[RESOLUTION_COLLAPSED]:,}",
            f"{resolution_counts[RESOLUTION_SUPPRESSED]:,}",
            f"{resolution_counts[RESOLUTION_SUPPRESSED_NO_ANCESTRY]:,}",
            f"{len(self._ncbitaxon_ancestry_failures):,}",
            f"{resolution_counts[RESOLUTION_SUPPRESSED_WITHHELD]:,}",
            f"{sum(1 for entry in contested_deposits if entry[4]):,}",
            claims_file,
        )

        self._emit_stubs_for_unresolvable_taxa()

        drop_duplicates(
            self.output_node_file,
            sort_by_column=ID_COLUMN,
            dedup_on_sort_column=True,
        )
        drop_duplicates(self.output_edge_file)
        ec_substrate_admission.verify()
        self.verify_consumed_inputs()

        logger.info(
            "[bacdive] LPSN cross-refs: %s matched, %s unmatched, %s ambiguous",
            f"{self._lpsn_stats['matched']:,}",
            f"{self._lpsn_stats['unmatched']:,}",
            f"{self._lpsn_stats['ambiguous']:,}",
        )
