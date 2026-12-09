"""
MicrobeDecoder transform (Hackmann et al., Nucleic Acids Research 2026).

Ingests the wide LPSN-name-record CSV MicrobeDecoder publishes on GitHub —
`Shiny/MicrobeDecoder/data/database/database.zip` — into KGX-format nodes
and edges. The database is the actively-maintained successor to
FermentationExplorer and pre-joins four curated fermentation-metabolism
sources KG-Microbe does not otherwise cover:

- **Bergey's Manual of Systematics of Archaea and Bacteria** — expert
  curation of `Type_of_metabolism`, `Major_end_products`,
  `Minor_end_products`, `Substrates_for_end_products`
- **VPI Anaerobe Laboratory Manual** — independent second-opinion
  fermentation profiles for anaerobes
- **Primary literature** — hand-curated end-products with DOI/PMID
  citations
- **FAPROTAX** — taxon-based functional predictions joined to source records

Also emits crosswalks from every `lpsn:<LPSN_ID>` row: `biolink:close_match` to
`NCBITaxon:`, `GTDB:` taxonomy strings, and `gold:`; `<genome> biolink:in_taxon
lpsn:<LPSN_ID>` (`RO:0002162`) for `ncbi.assembly:` and `IMG:` genome tokens
(#1433); and `kgmicrobe.strain:bacdive_* biolink:subclass_of lpsn:<LPSN_ID>` for
BacDive strains. Verified unresolved GOLD referents instead retain the original
field observation as audited `biolink:related_to`, never identity (#1316).
An LPSN name record is not a strain identity, and its reported traits must not
be propagated as universal observations about every member of the taxon.

Design decisions locked from the plan-mode Q&A:

1. **Node identity**: normally attach edges to the *existing* `lpsn:<LPSN_ID>`
   node emitted by the LPSN transform. This transform emits edges only
   (plus terminal nodes for end-products / cross-refs / provisional
   placeholders); it does not re-emit LPSN taxon nodes.
   Six contradicted BacDive joins instead preserve nonempty snapshots on
   record-scoped InformationContentEntity nodes; independent metabolism and
   FAPROTAX observations retain their LPSN subject (#1363).
2. **BacDive_* replay**: graph emission is off by default. Complete original
   observations remain in reported_observations.tsv. Explicit opt-in emits
   source Attributes with infores:microbedecoder provenance; neither mode
   converts raw snapshot values into universal organism phenotypes.

License: CC BY 4.0 (matches the upstream repo).
"""

from __future__ import annotations

import base64
import csv
import hashlib
import json
import logging
import os
import shutil
import zipfile
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import pandas as pd

from kg_microbe.transform_utils.constants import (
    AGENT_TYPE_COLUMN,
    ATTRIBUTE_CATEGORY,
    ATTRIBUTE_TYPE_EVIDENCE_COLUMN,
    ATTRIBUTE_TYPE_RATIONALE_COLUMN,
    ATTRIBUTE_TYPE_SOURCE_COLUMN,
    BERGEY_KNOWLEDGE_SOURCE,
    CAPABLE_OF,
    CAPABLE_OF_PREDICATE,
    CATEGORY_COLUMN,
    CHEMICAL_CATEGORY,
    CLOSE_MATCH_PREDICATE,
    CLOSE_MATCH_RELATION,
    COMPOUND_PREFIX,
    COMPUTATIONAL_MODEL,
    DESCRIPTION_COLUMN,
    FAPROTAX_KNOWLEDGE_SOURCE,
    GENOME_CATEGORY,
    GOLD_PREFIX,
    HAS_ATTRIBUTE_PREDICATE,
    HAS_ATTRIBUTE_RELATION,
    HAS_ATTRIBUTE_TYPE_COLUMN,
    HAS_OUTPUT_RELATION,
    ID_COLUMN,
    IMG_PREFIX,
    IN_TAXON_PREDICATE,
    IN_TAXON_RELATION,
    INGREDIENT_PREFIX,
    KNOWLEDGE_ASSERTION,
    KNOWLEDGE_LEVEL_COLUMN,
    LITERATURE_KNOWLEDGE_SOURCE,
    LPSN_PREFIX,
    MANUAL_AGENT,
    METABOLISM_CATEGORY,
    MICROBEDECODER,
    MICROBEDECODER_KNOWLEDGE_SOURCE,
    MICROBEDECODER_RAW_DIR,
    NAME_COLUMN,
    NCBI_ASSEMBLY_PREFIX,
    NCBI_CATEGORY,
    NCBI_TO_SUBSTRATE_EDGE,
    OBJECT_COLUMN,
    ORIGINAL_OBJECT_COLUMN,
    PATHWAY_PREFIX,
    PREDICATE_COLUMN,
    PREDICTION,
    PRIMARY_KNOWLEDGE_SOURCE_COLUMN,
    PRODUCES_PREDICATE,
    PROVIDED_BY_COLUMN,
    PUBLICATIONS_COLUMN,
    RDFS_SUBCLASS_OF,
    RELATED_TO_PREDICATE,
    RELATION_COLUMN,
    SMALL_MOLECULE_CATEGORY,
    SOURCE_ATTRIBUTE_PREFIX,
    SOURCE_CITATION_BYTES_COLUMN,
    SOURCE_CITATION_COLUMN,
    SOURCE_COLUMN,
    SOURCE_RECORD_COLUMN,
    SUBCLASS_PREDICATE,
    SUBJECT_COLUMN,
    TROPHICALLY_INTERACTS_WITH,
    VALUE_COLUMN,
    VALUE_ENCODING_COLUMN,
    VPI_KNOWLEDGE_SOURCE,
)
from kg_microbe.transform_utils.gold.taxon_dispositions import load_gold_declarations
from kg_microbe.transform_utils.microbedecoder import (
    bacdive_join_dispositions,
    faprotax_dispositions,
    observation_audit,
)
from kg_microbe.transform_utils.microbedecoder.chemical_curation import RecordChemicalCuration
from kg_microbe.transform_utils.microbedecoder.crosswalk_quarantine import (
    ASSEMBLY_REVIEWS,
    DEFAULT_CROSSWALK_QUARANTINE_POLICY,
    FOUR_SOURCE_REVIEWS,
    QUARANTINE_REPORT_FIELDS,
    QUARANTINE_REPORT_FILENAME,
    CrosswalkQuarantine,
    QuarantinePolicy,
)
from kg_microbe.transform_utils.microbedecoder.curation import DEFAULT_PROCESS_MAPPINGS, ProcessCuration
from kg_microbe.transform_utils.microbedecoder.phenotype_curation import (
    ATTRIBUTE_TYPE_CURATION_SOURCE,
    DEFAULT_PHENOTYPE_MAPPINGS,
    PhenotypeCuration,
    PhenotypeMapping,
)
from kg_microbe.transform_utils.microbedecoder.process_scopes import (
    DEFAULT_PROCESS_SCOPE_DEFINITIONS,
    ProcessScope,
    ProcessScopeCuration,
)
from kg_microbe.transform_utils.microbedecoder.source_annotations import is_reported_metabolism_annotation
from kg_microbe.transform_utils.microbedecoder.utils import (
    BACDIVE_CROSSWALK_COLUMN,
    BACDIVE_SNAPSHOT_COLUMNS,
    CROSSWALK_COLUMNS,
    LPSN_GENUS_COLUMN,
    LPSN_ID_COLUMN,
    LPSN_SPECIES_COLUMN,
    LPSN_SUBSPECIES_COLUMN,
    METABOLISM_GROUPS,
    crosswalk_curie,
    format_citation,
    is_empty_cell,
    iter_metabolism_columns,
    slugify_label,
    split_multivalue,
    split_multivalue_comma_only,
    split_snapshot_values,
)
from kg_microbe.transform_utils.transform import Transform
from kg_microbe.utils.atomic_io import atomic_write
from kg_microbe.utils.external_identifiers import ASSEMBLY_ACCESSION, load_assembly_aliases
from kg_microbe.utils.lpsn_utils import resolve_accepted_records
from kg_microbe.utils.tsv_io import tsv_dict_writer, tsv_writer

logger = logging.getLogger(__name__)

# Default local zip name (matches the `download.yaml` local_name entry).
_DEFAULT_ZIP_NAME = "microbedecoder_database.zip"
# Filename inside the zip. MicrobeDecoder ships one CSV: `database.csv`.
_CSV_INSIDE_ZIP = "database.csv"
# Per-run curation report of labels that fell through the mapping chain
# and landed as ``kgmicrobe.*`` placeholders. Follows the metatraits
# ``unmapped_traits.tsv`` convention (per-source, in the transform's
# output dir, TSV with a stable header).
_UNMAPPED_REPORT_FILENAME = "unmapped_labels.tsv"
_PHENOTYPE_REPORT_FILENAME = "phenotype_normalizations.tsv"
_PHENOTYPE_REPORT_FIELDS = (
    SUBJECT_COLUMN,
    SOURCE_RECORD_COLUMN,
    SOURCE_COLUMN,
    VALUE_COLUMN,
    VALUE_ENCODING_COLUMN,
    PRIMARY_KNOWLEDGE_SOURCE_COLUMN,
    KNOWLEDGE_LEVEL_COLUMN,
    AGENT_TYPE_COLUMN,
    "target_curie",
    "target_label",
    "target_category",
    "evidence_uri",
    "curation_rationale",
    "disposition",
)

# Reviewed unresolved source uses, not a global disposition of Sugar (#1180).
# CSV ordinals 1200/6810 are evidence locators, not stable record identities.
_UNRESOLVED_BERGEY_SUGAR = {
    "773071": "https://doi.org/10.1002/9781118960608.gbm00239",
    "776427": "https://doi.org/10.1002/9781118960608.gbm00020",
}
_UNRESOLVED_SUGAR_DESCRIPTION = (
    "Unresolved MicrobeDecoder Bergey substrate material reported as sugar; "
    "source substrate explanation is literal NA. Historical NCIT:C71939 "
    "grounding is withdrawn for this record/field only (#1180); "
    "no exact chemical identity or sucrose identity is asserted."
)

# Predicate map from metabolism-source group_label to the InforES knowledge
# source used on every emitted edge. Kept as a dict so tests can override
# without patching the constants module.
_GROUP_TO_KS: Dict[str, str] = {
    "bergey": BERGEY_KNOWLEDGE_SOURCE,
    "vpi": VPI_KNOWLEDGE_SOURCE,
    "literature": LITERATURE_KNOWLEDGE_SOURCE,
    "faprotax": FAPROTAX_KNOWLEDGE_SOURCE,
}
_PROCESS_SOURCE_COLUMNS = {
    f"{group['group_label']}:type_of_metabolism": group["columns"]["type_of_metabolism"] for group in METABOLISM_GROUPS
}


def _crc32(path: Path) -> int:
    """Return a file's CRC-32, the checksum a zip records for each member."""
    value = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value = zlib.crc32(block, value)
    return value


class MicrobeDecoderTransform(Transform):
    """Transform the MicrobeDecoder wide CSV into KGX nodes and edges."""

    TSV_QUOTING = csv.QUOTE_NONE

    #: Reads this transform's output; see Transform.TRANSFORM_INPUTS (#845).
    TRANSFORM_INPUTS = ("lpsn", "gold", "gtdb", "ontologies")

    DATA_INPUTS = (
        "mappings/kgmicrobe_unified_entity_mappings.sssom.tsv.gz",
        "mappings/canonical/microbedecoder_process_mappings.tsv",
        "mappings/canonical/microbedecoder_phenotype_mappings.tsv",
        "mappings/canonical/microbedecoder_faprotax_dispositions.tsv",
        "mappings/canonical/microbedecoder_process_scope_definitions.tsv",
        "mappings/canonical/microbedecoder_crosswalk_quarantine.json",
        "mappings/canonical/microbedecoder_crosswalk_quarantine.tsv",
        "mappings/canonical/microbedecoder_crosswalk_quarantine_evidence.json.gz",
        "mappings/canonical/microbedecoder_assembly_crosswalk_reviews.json",
        "mappings/canonical/microbedecoder_four_source_crosswalk_reviews.json",
        "mappings/canonical/microbedecoder_bacdive_join_dispositions.json",
        "mappings/canonical/microbedecoder_bacdive_join_evidence.json",
    )
    REQUIRED_CONSUMED_INPUTS = (
        "process_mappings",
        "process_authority",
        "process_go_authority",
        "phenotype_mappings",
        faprotax_dispositions.ROLE,
        "process_scope_definitions",
        "chemical_authority",
        "crosswalk_policy",
        "crosswalk_decisions",
        "crosswalk_evidence",
        "crosswalk_assembly_reviews",
        "crosswalk_four_source_reviews",
        *bacdive_join_dispositions.REQUIRED_INPUTS,
    )
    REQUIRED_AUDIT_FILES = (
        QUARANTINE_REPORT_FILENAME,
        _PHENOTYPE_REPORT_FILENAME,
        "gold_crosswalk_dispositions.tsv",
        bacdive_join_dispositions.AUDIT_FILE,
        observation_audit.AUDIT_FILE,
    )

    def __init__(
        self,
        input_dir: Optional[Union[str, Path]] = None,
        output_dir: Optional[Union[str, Path]] = None,
        chemical_loader: Any = None,
        process_mappings: Optional[Union[str, Path]] = None,
        phenotype_mappings: Optional[Union[str, Path]] = None,
        process_scopes: Optional[Union[str, Path]] = None,
        crosswalk_quarantine_policy: Optional[Union[str, Path]] = None,
        bacdive_join_policy: Optional[Union[str, Path]] = None,
        include_bacdive_snapshot: Optional[bool] = None,
    ) -> None:
        """
        Instantiate.

        Parameters
        ----------
        input_dir:
            Directory holding the downloaded MicrobeDecoder zip (or an
            already-unzipped ``database.csv``). Defaults to
            :data:`kg_microbe.transform_utils.constants.RAW_DATA_DIR` via
            the base :class:`Transform`.
        output_dir:
            Where to write ``nodes.tsv`` / ``edges.tsv``. Defaults to
            ``data/transformed/microbedecoder``.
        chemical_loader:
            Injectable ChEBI resolver. When ``None`` (production default),
            :meth:`run` lazily loads a :class:`ChemicalMappingLoader` — same
            deferral pattern as ``lpsn._load_ncbi_adapter`` so a missing
            input CSV fails fast without triggering the full mapping-load
            path. Tests inject a fake to keep fixtures self-contained.
        process_mappings:
            Optional exact source-scoped process curation table. Defaults to
            the versioned canonical table; every actual read is fingerprinted.
        phenotype_mappings:
            Optional exact source field/literal attribute-type table. Original
            observations stay intact; reviewed types use a node slot, not an
            organism phenotype assertion. Every use retains a curation report.
        process_scopes:
            Reviewed source-local process meanings, without an external ontology
            identity assertion. Exact field/literal rules are fingerprinted.
        crosswalk_quarantine_policy:
            Exact-snapshot reviewed crosswalk disposition policy. The default
            is mandatory in production; tests may inject a separately pinned
            fixture policy. No missing/changed policy silently disables review.
        include_bacdive_snapshot:
            Explicit snapshot graph opt-in; otherwise use the off-by-default
            MICROBEDECODER_INCLUDE_BACDIVE_SNAPSHOT environment setting.
            Suppressed observations remain in the mandatory native-replayed audit.
        bacdive_join_policy:
            Finite reviewed BacDive join policy. Its default is mandatory;
            tests may inject a separately pinned fixture policy. Actual policy,
            native source and LPSN reads remain bound through finalization.

        """
        if include_bacdive_snapshot is None:
            setting = os.environ.get("MICROBEDECODER_INCLUDE_BACDIVE_SNAPSHOT", "false").strip().lower()
            if setting not in {"true", "false", "1", "0"}:
                raise ValueError("MICROBEDECODER_INCLUDE_BACDIVE_SNAPSHOT must be true/false or 1/0")
            include_bacdive_snapshot = setting in {"true", "1"}
        if type(include_bacdive_snapshot) is not bool:
            raise ValueError("include_bacdive_snapshot must be a boolean")
        self.include_bacdive_snapshot = include_bacdive_snapshot
        super().__init__(MICROBEDECODER, input_dir, output_dir)
        self.node_header = list(
            dict.fromkeys(
                [
                    *self.node_header,
                    HAS_ATTRIBUTE_TYPE_COLUMN,
                    ATTRIBUTE_TYPE_SOURCE_COLUMN,
                    ATTRIBUTE_TYPE_EVIDENCE_COLUMN,
                    ATTRIBUTE_TYPE_RATIONALE_COLUMN,
                ]
            )
        )
        self.edge_header = list(
            dict.fromkeys(
                [
                    *self.edge_header,
                    ORIGINAL_OBJECT_COLUMN,
                    DESCRIPTION_COLUMN,
                    PUBLICATIONS_COLUMN,
                    SOURCE_COLUMN,
                    SOURCE_RECORD_COLUMN,
                    SOURCE_CITATION_COLUMN,
                    SOURCE_CITATION_BYTES_COLUMN,
                    VALUE_COLUMN,
                    VALUE_ENCODING_COLUMN,
                ]
            )
        )
        self.knowledge_source = MICROBEDECODER_KNOWLEDGE_SOURCE
        self.chemical_loader = chemical_loader
        self.process_mappings = Path(process_mappings) if process_mappings is not None else DEFAULT_PROCESS_MAPPINGS
        self._process_curation: Optional[ProcessCuration] = None
        self.phenotype_mappings = (
            Path(phenotype_mappings) if phenotype_mappings is not None else DEFAULT_PHENOTYPE_MAPPINGS
        )
        self._phenotype_curation: Optional[PhenotypeCuration] = None
        self._faprotax_curation = None
        self.process_scopes = Path(process_scopes) if process_scopes is not None else DEFAULT_PROCESS_SCOPE_DEFINITIONS
        self._process_scopes: Optional[ProcessScopeCuration] = None
        self._record_chemical_curation: Optional[RecordChemicalCuration] = None
        self._phenotype_report_writer = None
        self._observation_report_writer = None
        self.crosswalk_quarantine_policy = (
            Path(crosswalk_quarantine_policy)
            if crosswalk_quarantine_policy is not None
            else DEFAULT_CROSSWALK_QUARANTINE_POLICY
        )
        self.bacdive_join_policy = (
            Path(bacdive_join_policy) if bacdive_join_policy is not None else bacdive_join_dispositions.DEFAULT_POLICY
        )
        self._bacdive_join_guard = None
        self._bacdive_join_writer = None
        self.producer_native_inputs = {}
        self._crosswalk_quarantine: Optional[CrosswalkQuarantine] = None
        self._quarantine_report_writer = None
        self._gold_crosswalk_writer = None
        self._gold_crosswalk_declarations = None
        # Track dedup state so unmatched-label placeholders are emitted
        # once per run. Cross-ref targets (NCBITaxon/GTDB/bacdive/GOLD)
        # and successfully-resolved CHEBI CURIEs are never stubbed here —
        # their authoritative nodes come from other transforms.
        self._seen_nodes: set = set()
        # Per-label tally of placeholder mintings so the end-of-run
        # ``unmapped_labels.tsv`` can prioritise curation by frequency.
        # Keyed by ``(placeholder_curie, category)``; value tracks the raw
        # label, the pipe-set of source columns it appeared in, and the
        # occurrence count. See ``_write_unmapped_report``.
        self._unmapped: Dict[tuple, Dict[str, object]] = {}
        # End-of-run summary counters.
        self._stats: Dict[str, int] = {
            "rows_processed": 0,
            "crosswalk_edges": 0,
            "crosswalk_quarantined": 0,
            "bacdive_join_quarantined": 0,
            "lpsn_repointed": 0,
            "metabolism_edges": 0,
            "bacdive_snapshot_edges": 0,
            "audit_only_observations": 0,
            "reviewed_phenotype_reports": 0,
            "unmatched_labels": 0,
            "lpsn_stubbed": 0,
            "lpsn_stub_unnamed": 0,
        }
        self._accepted_lpsn: Optional[Dict[str, str]] = None
        self._lpsn_supplied: Optional[set] = None
        self._stubbed_lpsn: set = set()
        self._assembly_declared = set()
        self._assembly_aliases = {}
        self._assembly_references = {}
        self._source_record = ""

    def _reset_run_state(self) -> None:
        """Reset producer caches so repeated runs never inherit old output state."""
        self._seen_nodes.clear()
        self._unmapped.clear()
        self._stats = dict.fromkeys(self._stats, 0)
        self._accepted_lpsn = None
        self._lpsn_supplied = None
        self._stubbed_lpsn.clear()
        self._assembly_references.clear()
        self._source_record = ""
        self._process_curation = None
        self._phenotype_curation = None
        self._faprotax_curation = None
        self._process_scopes = None
        self._record_chemical_curation = None
        self._phenotype_report_writer = None
        self._observation_report_writer = None
        self._crosswalk_quarantine = None
        self._bacdive_join_guard = None
        self._bacdive_join_writer = None
        self.producer_native_inputs = {}
        self._quarantine_report_writer = None
        self._gold_crosswalk_writer = None
        self._gold_crosswalk_declarations = None

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    @classmethod
    def verify_recorded_native_inputs(cls, report, report_path, *, admission=None):
        """Read-only rejoin of each retained GOLD field observation at source/merge admission."""
        from kg_microbe.transform_utils.microbedecoder.gold_crosswalk_dispositions import verify_recorded_inputs

        admission = verify_recorded_inputs(report, report_path, admission=admission)
        admission = bacdive_join_dispositions.verify_recorded_inputs(report, report_path, admission=admission)
        fields = report["producer_native_inputs"][bacdive_join_dispositions.CONTRACT_KEY]["edge_fields"]
        return faprotax_dispositions.verify_recorded(report, Path(report_path).parent, fields, admission=admission)

    def verify_native_inputs(self, *, byte_verified=False, output_dir=None):
        """Retain source-local six-link evidence through finalization and repeat."""
        del byte_verified
        bacdive_join_dispositions.verify_transform(self, output_dir=output_dir)
        _, actual = faprotax_dispositions.verify_outputs(
            self.consumed_input_snapshots, output_dir or self.output_dir, self.edge_header
        )
        if faprotax_dispositions.encoded(actual) != faprotax_dispositions.encoded(
            self.producer_native_inputs.get(faprotax_dispositions.CONTRACT_KEY)
        ):
            raise ValueError("FAPROTAX native contract changed")

    def run(
        self,
        data_file: Union[Optional[Path], Optional[str]] = None,
        show_status: bool = True,
    ) -> None:
        """
        Emit nodes.tsv and edges.tsv from ``database.csv``.

        Parameters
        ----------
        data_file:
            Optional override for the input path. Accepts either a zip
            (extracted here) or an already-unzipped CSV. Default resolves
            to ``<input_base_dir>/microbedecoder_database.zip`` when the
            zip is present, else ``<input_base_dir>/database.csv``.
        show_status:
            Accepted for CLI compatibility; unused because the parse pass
            is fast enough (~8 K rows) that a progress bar isn't worth
            pulling ``tqdm`` in for.

        """
        _ = show_status
        csv_path = self._resolve_input(data_file)
        if not csv_path.is_file():
            raise FileNotFoundError(
                f"MicrobeDecoder database not found at {csv_path}. "
                "Run `poetry run kg download -t microbedecoder` to fetch it "
                "(fetches the database.zip upload pinned in download.yaml; CC BY 4.0)."
            )

        assembly_nodes = self.output_dir.parent / "gtdb" / "nodes.tsv"
        if not assembly_nodes.is_file():
            raise FileNotFoundError(f"{assembly_nodes} is missing; run the gtdb transform first (#1064).")
        self._assembly_declared, self._assembly_aliases = load_assembly_aliases(assembly_nodes)
        self._reset_run_state()
        self.begin_consumed_inputs()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        # Parse and emit from one read-only raw snapshot. This prevents a
        # changed raw path from being stamped with an earlier source digest.
        with self.consume_input("crosswalk_raw", csv_path) as raw_snapshot:
            raw_snapshot.reconfigure(errors="surrogateescape")
            self._bacdive_join_guard = bacdive_join_dispositions.prepare(
                self, raw_snapshot, csv_path, self.bacdive_join_policy
            )
            # The same actual GSS snapshot supplies accepted IDs to both preflight and emitters.
            self._accepted_lpsn = dict(self._bacdive_join_guard.accepted)
            with self.consume_input("crosswalk_policy", self.crosswalk_quarantine_policy) as policy_input:
                policy = QuarantinePolicy.load(policy_input)
            with (
                self.consume_input(
                    "crosswalk_decisions", self.crosswalk_quarantine_policy.parent / policy.decisions_file
                ) as decisions,
                self.consume_input(
                    "crosswalk_evidence", self.crosswalk_quarantine_policy.parent / policy.evidence_file
                ) as evidence,
                self.consume_input("crosswalk_assembly_reviews", ASSEMBLY_REVIEWS) as assembly_reviews,
                self.consume_input("crosswalk_four_source_reviews", FOUR_SOURCE_REVIEWS) as four_source_reviews,
            ):
                self._crosswalk_quarantine = CrosswalkQuarantine(
                    policy,
                    decisions,
                    evidence,
                    assembly_reviews=assembly_reviews,
                    four_source_reviews=four_source_reviews,
                )
            source_fingerprint = self.consumed_input_snapshots["crosswalk_raw"]["sha256"]
            self._crosswalk_quarantine.preflight(raw_snapshot, source_fingerprint, self._accepted_lpsn_records())
            raw_snapshot.seek(0)
            requested_gold = set()
            for native_row in csv.DictReader(raw_snapshot):
                value = native_row.get("GOLD_Organism_ID")
                if not is_empty_cell(value):
                    for token in split_multivalue_comma_only(value):
                        target = crosswalk_curie(token, GOLD_PREFIX, "")
                        if target.startswith(GOLD_PREFIX):
                            requested_gold.add(target)
            self._gold_crosswalk_declarations = load_gold_declarations(self, requested_gold)
            self._run_snapshot(raw_snapshot, source_fingerprint)
            self.verify_consumed_inputs()
        self._log_summary()

    def _run_snapshot(self, raw_snapshot, source_fingerprint: str) -> None:
        """Emit only after the complete selected source has passed crosswalk preflight."""
        # Resolve only reviewed column/literal pairs, and require their actual
        # ontology-owned declarations before writing any graph output (#650).
        # Consumption guards bind both inputs through finalization/admission.
        with (
            self.consume_input("process_mappings", self.process_mappings) as mappings,
            self.consume_input(
                "process_authority", self.output_dir.parent / "ontologies" / "metpo_nodes.tsv"
            ) as authority,
            self.consume_input(
                "process_go_authority", self.output_dir.parent / "ontologies" / "go_nodes.tsv"
            ) as go_authority,
            self.consume_input("phenotype_mappings", self.phenotype_mappings) as phenotype_mappings,
            self.consume_input(
                faprotax_dispositions.ROLE, faprotax_dispositions.DEFAULT_DISPOSITIONS
            ) as faprotax_policy,
            self.consume_input("process_scope_definitions", self.process_scopes) as process_scopes,
            self.consume_input(
                "chemical_authority", self.output_dir.parent / "ontologies" / "chebi_nodes.tsv"
            ) as chemical_authority,
        ):
            self._process_curation = ProcessCuration(mappings, authority, go_authority)
            authority.seek(0)
            self._phenotype_curation = PhenotypeCuration(phenotype_mappings, authority)
            authority.seek(0)
            self._faprotax_curation = faprotax_dispositions.FaprotaxDispositions(faprotax_policy, authority)
            self._process_scopes = ProcessScopeCuration(process_scopes)
            process_keys = {column: key for key, column in _PROCESS_SOURCE_COLUMNS.items()}
            for scope in self._process_scopes.rules:
                if self._process_curation.resolve(process_keys[scope.source_column], scope.source_literal) or (
                    self._phenotype_curation.resolve(scope.source_column, scope.source_literal)
                ):
                    raise ValueError(f"Conflicting process scope disposition for {scope.source_literal!r}")
            self._record_chemical_curation = RecordChemicalCuration(chemical_authority)
        # Lazy loader: constructor stays inert with respect to expensive
        # chemical-mapping resources. Matches the round-34 lpsn pattern
        # (get_ontology_adapter is deferred to run()).
        if self.chemical_loader is None:
            from kg_microbe.utils.chemical_mapping_utils import ChemicalMappingLoader

            self.chemical_loader = ChemicalMappingLoader()

        self.output_dir.mkdir(parents=True, exist_ok=True)

        with (
            atomic_write(self.output_node_file, "w", newline="", encoding="utf-8") as node_fh,
            atomic_write(self.output_edge_file, "w", newline="", encoding="utf-8") as edge_fh,
            atomic_write(
                self.output_dir / _PHENOTYPE_REPORT_FILENAME, "w", newline="", encoding="utf-8"
            ) as phenotype_fh,
            atomic_write(
                self.output_dir / QUARANTINE_REPORT_FILENAME, "w", newline="", encoding="utf-8"
            ) as quarantine_fh,
            atomic_write(
                self.output_dir / "gold_crosswalk_dispositions.tsv", "w", newline="", encoding="utf-8"
            ) as gold_fh,
            atomic_write(
                self.output_dir / observation_audit.AUDIT_FILE, "w", newline="", encoding="utf-8"
            ) as observation_fh,
            atomic_write(
                self.output_dir / bacdive_join_dispositions.AUDIT_FILE, "w", newline="", encoding="utf-8"
            ) as bacdive_join_fh,
        ):
            # KGX reads TSV with QUOTE_NONE. Escape control characters in
            # literal values explicitly; CSV quotation is not a TSV escape.
            node_writer = tsv_writer(node_fh, quoting=csv.QUOTE_NONE, quotechar=None)
            edge_writer = tsv_writer(edge_fh, quoting=csv.QUOTE_NONE, quotechar=None)
            node_writer.writerow(self.node_header)
            edge_writer.writerow(self.edge_header)
            self._phenotype_report_writer = tsv_dict_writer(
                phenotype_fh,
                fieldnames=_PHENOTYPE_REPORT_FIELDS,
                quoting=csv.QUOTE_NONE,
                quotechar=None,
            )
            self._phenotype_report_writer.writeheader()
            self._quarantine_report_writer = tsv_dict_writer(
                quarantine_fh, fieldnames=QUARANTINE_REPORT_FIELDS, quoting=csv.QUOTE_NONE, quotechar=None
            )
            self._quarantine_report_writer.writeheader()
            self._gold_crosswalk_writer = tsv_dict_writer(
                gold_fh,
                fieldnames=(
                    "source_record",
                    "source_column",
                    "source_cell_json",
                    "source_token_json",
                    "native_record_json",
                    "original_claim_json",
                    "emitted_claim_json",
                    "gold_declaration_json",
                    "gold_native_node_json",
                    "gold_evidence_sha256",
                ),
                quoting=csv.QUOTE_NONE,
                quotechar=None,
            )
            self._gold_crosswalk_writer.writeheader()
            self._bacdive_join_writer = tsv_dict_writer(
                bacdive_join_fh,
                fieldnames=bacdive_join_dispositions.AUDIT_FIELDS,
                quoting=csv.QUOTE_NONE,
                quotechar=None,
            )
            self._bacdive_join_writer.writeheader()
            self._observation_report_writer = tsv_dict_writer(
                observation_fh,
                fieldnames=observation_audit.AUDIT_FIELDS,
                quoting=csv.QUOTE_NONE,
                quotechar=None,
            )
            self._observation_report_writer.writeheader()

            # CSV strings retain operators, zeros and leading zeros. Record
            # ordinals count CSV records, not physical lines (quoted cells
            # can contain newlines). The digest anchors the original bytes,
            # including the upstream file's rare non-UTF8 label bytes.
            raw_snapshot.seek(0)
            for ordinal, row in enumerate(csv.DictReader(raw_snapshot), start=1):
                self._source_record = f"sha256:{source_fingerprint}#record={ordinal}"
                self._process_row(row, node_writer, edge_writer)
            self._crosswalk_quarantine.require_complete()
            self._bacdive_join_guard.require_complete()
        self._phenotype_report_writer = None
        self._observation_report_writer = None
        self._quarantine_report_writer = None
        self._gold_crosswalk_writer = None
        self.record_producer_audit(QUARANTINE_REPORT_FILENAME)
        self.record_producer_audit(_PHENOTYPE_REPORT_FILENAME)
        self.record_producer_audit("gold_crosswalk_dispositions.tsv")
        self._bacdive_join_writer = None
        self.record_producer_audit(bacdive_join_dispositions.AUDIT_FILE)
        self.record_producer_audit(observation_audit.AUDIT_FILE)

        # Sorted dedup: keeps the output stable across runs and lets the
        # merged KG collapse duplicates cheaply.
        self._deduplicate_literal_tsv(self.output_node_file, ID_COLUMN)
        self._deduplicate_literal_tsv(self.output_edge_file, SUBJECT_COLUMN)
        # Curation queue: per-label placeholder tally sorted by frequency
        # descending. Matches the metatraits `unmapped_traits.tsv` pattern.
        self._write_unmapped_report()
        self._write_assembly_reference_report()
        self.producer_native_inputs[bacdive_join_dispositions.CONTRACT_KEY] = self._bacdive_join_guard.finish(self)
        _, self.producer_native_inputs[faprotax_dispositions.CONTRACT_KEY] = faprotax_dispositions.verify_outputs(
            self.consumed_input_snapshots, self.output_dir, self.edge_header
        )

    @staticmethod
    def _deduplicate_literal_tsv(path: Path, sort_column: str) -> None:
        """Deduplicate complete source assertions without numeric/NA coercion."""
        frame = pd.read_csv(path, sep="\t", dtype=str, keep_default_na=False, quoting=csv.QUOTE_NONE)
        frame.drop_duplicates(inplace=True)
        columns = [sort_column, *[column for column in frame.columns if column != sort_column]]
        frame.sort_values(columns, kind="stable", inplace=True)
        with atomic_write(path, "w", newline="", encoding="utf-8") as output:
            frame.to_csv(output, sep="\t", index=False, quoting=csv.QUOTE_NONE, quotechar=None, lineterminator="\n")

    # ------------------------------------------------------------------
    # Row processing
    # ------------------------------------------------------------------
    def _process_row(
        self,
        row: Dict[str, Any],
        node_writer: "csv._writer",
        edge_writer: "csv._writer",
    ) -> None:
        """
        Emit all crosswalk + metabolism + BacDive-snapshot edges for one row.

        Does not emit a node for an ``lpsn:<LPSN_ID>`` subject the ``lpsn``
        transform supplies: those are that transform's product, and stubbing
        them would create a shallow duplicate the merge has to dedup, against
        the add-transform skill's rule on cross-referenced entities.

        It *does* emit one for a subject ``lpsn`` cannot supply. The rule
        assumes the entity exists in KG-Microbe, and for **5,763** of these it
        does not: ``lpsn_gss.csv`` carries only names validly published under the
        **bacteriological** code (every record is ``VP;`` or ``VL;``), while
        MicrobeDecoder's crosswalk also spans the **botanical** code —
        ``Species;`` (4,500) / ``Variety;`` (822) / ``Form;`` (437) /
        ``Subspecies;`` (4). All 5,763 are Cyanobacteriota, which are
        historically named under the ICN rather than the ICNP (#811).

        Note 5,763, not the 5,242 quoted on #811: that figure counted only the
        ids appearing as ``capable_of`` subjects. This gate covers every
        ``LPSN_ID`` the crosswalk references, which is the set that actually
        needs nodes.

        Without the stub they reached the merged graph as untyped
        ``biolink:NamedThing`` endpoints and produced 21,196 ``capable_of``
        domain violations. Dropping the edges instead would have deleted every
        cyanobacterium this source describes.
        """
        lpsn_id = row.get(LPSN_ID_COLUMN)
        if is_empty_cell(lpsn_id):
            return
        lpsn_id = str(lpsn_id).strip()
        # Anchor on the accepted name, not whatever the source snapshot recorded.
        # Crosswalk/metabolism and undisputed snapshots use this CURIE. The
        # reviewed contradicted snapshots use source records instead. A synonym LPSN_ID drags the
        # whole row onto a deprecated record: 5,263 edges, 1.0% (#746). bacdive
        # got this treatment in #684; the resolver is shared so the two agree.
        accepted = self._accepted_lpsn_records()
        if lpsn_id in accepted:
            self._stats["lpsn_repointed"] += 1
            lpsn_id = accepted[lpsn_id]
        subject_curie = f"{LPSN_PREFIX}{lpsn_id}"
        self._stats["rows_processed"] += 1
        self._emit_lpsn_stub_if_unsupplied(subject_curie, row, node_writer)

        self._emit_crosswalk_edges(subject_curie, row, node_writer, edge_writer)
        self._emit_metabolism_edges(subject_curie, row, node_writer, edge_writer)
        self._emit_bacdive_snapshot_edges(subject_curie, row, node_writer, edge_writer)

    # ------------------------------------------------------------------
    # Crosswalk edges (novel identity mapping MicrobeDecoder pre-joins)
    # ------------------------------------------------------------------
    def _resolve_assembly_reference(self, curie: str, node_writer: "csv._writer") -> str:
        """Use exact GTDB aliases; declare unmatched versioned source accessions honestly."""
        if not ASSEMBLY_ACCESSION.fullmatch(curie):
            # Older releases also carry unversioned references. Keep their
            # original representation; never append an assumed version or
            # treat them as a uniquely resolved physical assembly.
            self._assembly_references[curie] = (curie, "unresolved_unversioned_reference")
            return curie
        canonical = self._assembly_aliases.get(curie, curie)
        status = "gtdb_same_as" if canonical != curie else "gtdb_declared"
        if canonical not in self._assembly_declared:
            # The accession is a source assertion, not an independently
            # validated NCBI record or an inferred GenBank/RefSeq identity.
            status = "source_reported_not_in_gtdb"
            if curie not in self._seen_nodes:
                node = self._make_node_row(curie, GENOME_CATEGORY, curie.removeprefix(NCBI_ASSEMBLY_PREFIX))
                node[self.node_header.index(DESCRIPTION_COLUMN)] = (
                    "Versioned assembly accession reported by MicrobeDecoder; "
                    "not declared in the current GTDB release; no cross-release identity inferred."
                )
                node_writer.writerow(node)
                self._seen_nodes.add(curie)
        self._assembly_references[curie] = (canonical, status)
        return canonical

    def _write_assembly_reference_report(self) -> None:
        """Keep the exact source accession and GTDB resolution disposition for every reference."""
        path = self.output_dir / "assembly_references.tsv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = tsv_writer(handle)
            writer.writerow(["original_id", "canonical_id", "disposition", "evidence_source"])
            for original, (canonical, status) in sorted(self._assembly_references.items()):
                evidence = "gtdb/nodes.tsv:same_as" if status == "gtdb_same_as" else self.knowledge_source
                writer.writerow([original, canonical, status, evidence])

    def _accepted_lpsn_records(self) -> Dict[str, str]:
        """
        Return the LPSN synonym-to-accepted mapping, loading it once.

        The GSS CSV is account-gated and not shipped, so absence is expected and
        non-fatal — exactly as in the bacdive transform. Without it the mapping
        is empty and every row anchors on the ID the source gave, which is the
        behaviour before #746.

        :return: ``record_no`` to accepted ``record_no``.
        """
        if self._accepted_lpsn is not None:
            return self._accepted_lpsn
        gss_csv = Path(self.input_base_dir) / "lpsn_gss.csv"
        if not gss_csv.is_file():
            print(
                f"[microbedecoder] {gss_csv} not found — LPSN IDs are used as given. "
                "Synonym IDs will anchor edges on deprecated records (#746)."
            )
            self._accepted_lpsn = {}
            return self._accepted_lpsn
        with gss_csv.open(newline="") as handle:
            gss_rows = {
                (r.get("record_no") or "").strip(): r
                for r in csv.DictReader(handle)
                if (r.get("record_no") or "").strip()
            }
        self._accepted_lpsn = resolve_accepted_records(gss_rows)
        print(
            f"[microbedecoder] LPSN: {len(self._accepted_lpsn):,} synonym records will be "
            "re-pointed to their accepted name"
        )
        return self._accepted_lpsn

    def _lpsn_supplied_ids(self) -> set:
        """
        CURIEs the ``lpsn`` transform emits, loaded once.

        Absence is non-fatal and deliberate: ``lpsn`` may not have run, and the
        GSS CSV it needs is account-gated. An empty set means every subject is
        treated as supplied, i.e. no stubs — the behaviour before #811, which
        under-reports rather than inventing nodes.

        :return: Set of ``lpsn:<record_no>`` CURIEs, empty when unavailable.
        """
        if self._lpsn_supplied is not None:
            return self._lpsn_supplied
        supplied: set = set()
        nodes_file = self.output_dir.parent / "lpsn" / "nodes.tsv"
        if nodes_file.is_file():
            with nodes_file.open(encoding="utf-8") as handle:
                handle.readline()
                for line in handle:
                    curie = line.split("\t", 1)[0]
                    if curie.startswith(LPSN_PREFIX):
                        supplied.add(curie)
        else:
            logger.warning(
                "%s not found — emitting no LPSN stubs; ids absent from the "
                "lpsn transform will stay untyped in the merged graph (#811)",
                nodes_file,
            )
        self._lpsn_supplied = supplied
        return supplied

    def _emit_lpsn_stub_if_unsupplied(
        self,
        subject_curie: str,
        row: Dict[str, str],
        node_writer: "csv._writer",
    ) -> None:
        """
        Emit a typed node for an LPSN subject the ``lpsn`` transform cannot supply.

        Named from the crosswalk's own genus/species/subspecies columns, which
        are populated for all 5,242 affected records — so these are real labelled
        taxa, not bare placeholders.

        :param subject_curie: The ``lpsn:<record_no>`` subject.
        :param row: The crosswalk row, for naming.
        :param node_writer: Open nodes.tsv writer.
        """
        supplied = self._lpsn_supplied_ids()
        if not supplied or subject_curie in supplied or subject_curie in self._stubbed_lpsn:
            return

        parts = [
            str(row.get(col, "") or "").strip()
            for col in (LPSN_GENUS_COLUMN, LPSN_SPECIES_COLUMN, LPSN_SUBSPECIES_COLUMN)
        ]
        # "NA" is the crosswalk's empty marker, not a name component.
        name = " ".join(p for p in parts if p and p.upper() != "NA")
        if not name:
            self._stats["lpsn_stub_unnamed"] += 1
            return

        self._stubbed_lpsn.add(subject_curie)
        self._stats["lpsn_stubbed"] += 1
        node_writer.writerow(self._make_node_row(subject_curie, NCBI_CATEGORY, name))

    def _emit_crosswalk_edges(
        self,
        subject: str,
        row: Dict[str, Any],
        node_writer: "csv._writer",
        edge_writer: "csv._writer",
    ) -> None:
        """
        Emit source crosswalks with the reviewed BacDive and unresolved-GOLD exceptions.

        Multi-value cells are split via :func:`split_multivalue_comma_only`
        before CURIE construction. Without a split the source's
        ``IMG_Genome_ID`` column — which packs multiple genome IDs per row
        separated by commas — landed as a single malformed CURIE like
        ``IMG:2547132264,2784746776`` on ~2.6 K edges in the first live
        merge (issue #655).

        Comma-only rather than the metabolism emitter's comma-or-semicolon
        split, because ``GTDB_ID`` uses ``;`` as an internal rank separator
        (``d__Bacteria;g__Bacillus;s__Bacillus subtilis``) — a semicolon
        split would shred a single GTDB CURIE into three orphan fragments.
        The other four crosswalk columns (NCBI, BacDive, GOLD) are
        single-value in practice; comma-only is safe there too.
        """
        for column, prefix, source_prefix in CROSSWALK_COLUMNS:
            raw = row.get(column)
            if is_empty_cell(raw):
                continue
            for local_id in split_multivalue_comma_only(raw):
                object_curie = crosswalk_curie(local_id, prefix, source_prefix)
                original_object = object_curie
                # Match the original column/token/target before declaration
                # admission or assembly resolution can emit any graph claim.
                decision = (
                    self._crosswalk_quarantine.match(
                        self._source_record, row, subject, column, local_id, original_object
                    )
                    if self._crosswalk_quarantine is not None
                    else None
                )
                if decision is not None:
                    if self._quarantine_report_writer is None:
                        raise ValueError("Crosswalk quarantine audit writer is unavailable")
                    claim = self._make_edge_row(
                        subject, CLOSE_MATCH_PREDICATE, original_object, CLOSE_MATCH_RELATION, self.knowledge_source
                    )
                    original_claim = {
                        key: value if value is not None else ""
                        for key, value in zip(self.edge_header, claim, strict=True)
                    }
                    self._quarantine_report_writer.writerow(
                        self._crosswalk_quarantine.audit_row(decision, row, original_claim)
                    )
                    self._stats["crosswalk_quarantined"] += 1
                    continue
                if object_curie.startswith(NCBI_ASSEMBLY_PREFIX):
                    object_curie = self._resolve_assembly_reference(object_curie, node_writer)
                gold_proof = (
                    self._gold_crosswalk_declarations.declaration_for(object_curie)
                    if prefix == GOLD_PREFIX and self._gold_crosswalk_declarations is not None
                    else None
                )
                if gold_proof is not None:
                    if self._gold_crosswalk_writer is None:
                        raise ValueError("GOLD crosswalk disposition audit writer is unavailable")
                    original = self._make_edge_row(
                        subject, CLOSE_MATCH_PREDICATE, original_object, CLOSE_MATCH_RELATION, self.knowledge_source
                    )
                    emitted = self._make_edge_row(
                        subject,
                        RELATED_TO_PREDICATE,
                        object_curie,
                        RELATED_TO_PREDICATE,
                        self.knowledge_source,
                        source_column=column,
                        value=local_id,
                    )

                    def encode(value):
                        """Serialize the original source claim deterministically for audit."""
                        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)

                    self._gold_crosswalk_writer.writerow(
                        {
                            "source_record": self._source_record,
                            "source_column": column,
                            "source_cell_json": encode(raw),
                            "source_token_json": encode(local_id),
                            "native_record_json": encode(row),
                            "original_claim_json": encode(
                                dict(zip(self.edge_header, (v or "" for v in original), strict=True))
                            ),
                            "emitted_claim_json": encode(
                                dict(zip(self.edge_header, (v or "" for v in emitted), strict=True))
                            ),
                            "gold_declaration_json": encode(gold_proof.declaration),
                            "gold_native_node_json": encode(gold_proof.original_node),
                            "gold_evidence_sha256": gold_proof.evidence_sha256,
                        }
                    )
                    edge_writer.writerow(emitted)
                    if object_curie not in self._seen_nodes:
                        node_writer.writerow([gold_proof.declaration.get(key, "") for key in self.node_header])
                        self._seen_nodes.add(object_curie)
                    self._stats["crosswalk_edges"] += 1
                    continue
                if column == BACDIVE_CROSSWALK_COLUMN:
                    # Keep the actual reversed assertion, except six reviewed record joins.
                    claim = self._make_edge_row(
                        object_curie, SUBCLASS_PREDICATE, subject, RDFS_SUBCLASS_OF, self.knowledge_source
                    )
                    if self._bacdive_join_guard is not None:
                        audit = self._bacdive_join_guard.dispatch(
                            self._source_record,
                            row,
                            subject,
                            local_id,
                            dict(zip(self.edge_header, claim, strict=True)),
                        )
                        if audit is not None:
                            if self._bacdive_join_writer is None:
                                raise ValueError("BacDive join disposition audit writer is unavailable")
                            self._bacdive_join_writer.writerow(audit)
                            self._stats["bacdive_join_quarantined"] += 1
                            continue
                    edge_writer.writerow(claim)
                elif object_curie.startswith(NCBI_ASSEMBLY_PREFIX) or prefix == IMG_PREFIX:
                    if prefix == IMG_PREFIX:
                        self._ensure_terminal_node(
                            object_curie,
                            GENOME_CATEGORY,
                            "IMG genome " + object_curie.removeprefix(IMG_PREFIX),
                            node_writer,
                            description=(
                                "Genome identifier reported by MicrobeDecoder; taxon membership is not identity."
                            ),
                        )
                    # Genome assembly and IMG genome tokens are individual genomes
                    # placed in a taxon, not taxon identity equivalences (#1433).
                    edge_writer.writerow(
                        self._make_edge_row(
                            object_curie,
                            IN_TAXON_PREDICATE,
                            subject,
                            IN_TAXON_RELATION,
                            self.knowledge_source,
                            original_object=original_object if original_object != object_curie else None,
                        )
                    )
                else:
                    edge_writer.writerow(
                        self._make_edge_row(
                            subject,
                            CLOSE_MATCH_PREDICATE,
                            object_curie,
                            CLOSE_MATCH_RELATION,
                            self.knowledge_source,
                            original_object=original_object if original_object != object_curie else None,
                        )
                    )
                self._stats["crosswalk_edges"] += 1

    # ------------------------------------------------------------------
    # Metabolism edges (Bergey / VPI / Literature / FAPROTAX)
    # ------------------------------------------------------------------
    def _emit_metabolism_edges(
        self,
        subject: str,
        row: Dict[str, Any],
        node_writer: "csv._writer",
        edge_writer: "csv._writer",
    ) -> None:
        """Emit capable_of / produces / consumes edges per metabolism source."""
        reviewed_sugar = self._reviewed_sugar_record(row)
        # Review known source identity before splitting/skipping empty fields;
        # missing or changed evidence must not silently bypass this admission.
        reviewed_substrate = (
            self._record_chemical_curation.resolve(
                row, "bergey:substrates", row.get("Bergey_Substrates_for_end_products")
            )
            if self._record_chemical_curation
            else None
        )
        for group_label, fields in iter_metabolism_columns(row):
            provenance = _GROUP_TO_KS[group_label]
            citation_curie = format_citation(fields.get("citation"))
            citation_text = fields.get("citation")
            source_columns = next(
                group["columns"] for group in METABOLISM_GROUPS if group["group_label"] == group_label
            )

            # Normalize reviewed source-specific process assertions to METPO/GO;
            # keep local pathway objects for labels lacking equivalent evidence.
            type_of_metabolism = fields.get("type_of_metabolism")
            if not is_empty_cell(type_of_metabolism):
                for label in split_multivalue(type_of_metabolism):
                    column = source_columns["type_of_metabolism"]
                    if group_label == "bergey" and label == "Other":
                        self._retain_observation(
                            self._make_edge_row(
                                subject,
                                HAS_ATTRIBUTE_PREDICATE,
                                observation_audit.source_attribute_curie(column, label),
                                HAS_ATTRIBUTE_RELATION,
                                provenance,
                                publications=citation_curie,
                                source_citation=citation_text,
                                source_column=column,
                                value=label,
                            ),
                            row,
                            observation_audit.PLACEHOLDER_AUDIT_ONLY,
                        )
                        continue
                    mapping = self._phenotype_curation.resolve(column, label) if self._phenotype_curation else None
                    disposition = self._faprotax_curation.resolve(column, label) if self._faprotax_curation else None
                    if disposition is not None:
                        values = self._make_edge_row(
                            subject,
                            HAS_ATTRIBUTE_PREDICATE,
                            observation_audit.source_attribute_curie(column, label),
                            HAS_ATTRIBUTE_RELATION,
                            provenance,
                            publications=citation_curie,
                            source_citation=citation_text,
                            source_column=column,
                            value=label,
                            knowledge_level=PREDICTION,
                            agent_type=COMPUTATIONAL_MODEL,
                        )
                        original = dict(zip(self.edge_header, (value or "" for value in values), strict=True))
                        emitted = faprotax_dispositions.projected_claim(original, disposition)
                        self._observation_report_writer.writerow(
                            faprotax_dispositions.observation(original, row, disposition)
                        )
                        if emitted is not None:
                            self._resolve_source_attribute_curie(label, column, node_writer)
                            edge_writer.writerow([emitted[field] for field in self.edge_header])
                            self._stats["metabolism_edges"] += 1
                        else:
                            self._stats["audit_only_observations"] += 1
                        if mapping is not None:
                            self._write_phenotype_normalization(
                                subject, column, label, mapping, provenance, PREDICTION, COMPUTATIONAL_MODEL
                            )
                        continue
                    annotation = is_reported_metabolism_annotation(column, label) or mapping is not None
                    obj = (
                        self._resolve_source_attribute_curie(label, column, node_writer)
                        if annotation
                        else self._resolve_metabolism_curie(
                            label, node_writer, source_column=f"{group_label}:type_of_metabolism"
                        )
                    )
                    edge_writer.writerow(
                        self._make_edge_row(
                            subject,
                            HAS_ATTRIBUTE_PREDICATE if annotation else CAPABLE_OF_PREDICATE,
                            obj,
                            HAS_ATTRIBUTE_RELATION if annotation else CAPABLE_OF,
                            provenance,
                            publications=citation_curie,
                            source_citation=citation_text,
                            source_column=column,
                            value=label,
                            original_object=(
                                f"{PATHWAY_PREFIX}{slugify_label(label)}"
                                if not annotation
                                and self._process_scopes
                                and self._process_scopes.resolve(column, label)
                                else None
                            ),
                            # FAPROTAX extrapolates curated taxon-function rules;
                            # its per-organism assignments are predictions (#1209).
                            knowledge_level=PREDICTION if group_label == "faprotax" else KNOWLEDGE_ASSERTION,
                            agent_type=COMPUTATIONAL_MODEL if group_label == "faprotax" else MANUAL_AGENT,
                        )
                    )
                    self._stats["metabolism_edges"] += 1
                    if mapping is not None:
                        self._write_phenotype_normalization(
                            subject,
                            column,
                            label,
                            mapping,
                            provenance,
                            PREDICTION if group_label == "faprotax" else KNOWLEDGE_ASSERTION,
                            COMPUTATIONAL_MODEL if group_label == "faprotax" else MANUAL_AGENT,
                        )

            # End-product rows → biolink:produces + relation has_output.
            # `qualifier` (major / minor) is carried in the edge description
            # so downstream queries can filter without a schema change.
            for role, qualifier in (
                ("major_end_products", "major"),
                ("minor_end_products", "minor"),
            ):
                for label in split_multivalue(fields.get(role)):
                    obj = self._resolve_chemical_curie(label, node_writer, source_column=f"{group_label}:{role}")
                    edge_writer.writerow(
                        self._make_edge_row(
                            subject,
                            PRODUCES_PREDICATE,
                            obj,
                            HAS_OUTPUT_RELATION,
                            provenance,
                            description=qualifier,
                            publications=citation_curie,
                            source_citation=citation_text,
                            source_column=source_columns[role],
                            value=label,
                        )
                    )
                    self._stats["metabolism_edges"] += 1

            # Substrate rows → biolink:consumes + relation trophically_interacts_with.
            # Uses NCBI_TO_SUBSTRATE_EDGE (the standard constant every
            # organism→substrate emitter routes through, incl. madin_etal)
            # so merged-KG queries stay consistent.
            for label in split_multivalue(fields.get("substrates")):
                if group_label == "bergey" and label == "Not reported":
                    column = source_columns["substrates"]
                    self._retain_observation(
                        self._make_edge_row(
                            subject,
                            HAS_ATTRIBUTE_PREDICATE,
                            observation_audit.source_attribute_curie(column, label),
                            HAS_ATTRIBUTE_RELATION,
                            provenance,
                            publications=citation_curie,
                            source_citation=citation_text,
                            source_column=column,
                            value=label,
                        ),
                        row,
                        observation_audit.PLACEHOLDER_AUDIT_ONLY,
                    )
                    continue
                original_object = None
                if group_label == "bergey" and reviewed_substrate is not None:
                    obj = reviewed_substrate
                    original_object = f"{COMPOUND_PREFIX}{slugify_label(label)}"
                else:
                    obj = self._resolve_chemical_curie(label, node_writer, source_column=f"{group_label}:substrates")
                if group_label == "bergey" and reviewed_sugar:
                    original_object = obj
                    obj = self._resolve_reviewed_sugar(row, obj, node_writer)
                edge_writer.writerow(
                    self._make_edge_row(
                        subject,
                        NCBI_TO_SUBSTRATE_EDGE,
                        obj,
                        TROPHICALLY_INTERACTS_WITH,
                        provenance,
                        publications=citation_curie,
                        original_object=original_object,
                        source_citation=citation_text,
                        source_column=source_columns["substrates"],
                        value=label,
                    )
                )
                self._stats["metabolism_edges"] += 1

    # ------------------------------------------------------------------
    # BacDive_* snapshot replay (per user decision: keep the paper's exact
    # 2024-11-07 snapshot alongside the fresher `bacdive` transform)
    # ------------------------------------------------------------------
    def _emit_bacdive_snapshot_edges(
        self,
        subject: str,
        row: Dict[str, Any],
        node_writer: "csv._writer",
        edge_writer: "csv._writer",
    ) -> None:
        """
        Retain source observations, with reviewed attribute types on nodes only.

        Every edge carries ``primary_knowledge_source =
        infores:microbedecoder`` so the paper's exact snapshot stays
        distinguishable from the live bacdive transform's output at
        merge time.
        Units, incubation periods, isolation categories and undecoded source
        codes remain field values, not biological phenotype assertions.
        """
        record_node = (
            self._bacdive_join_guard.snapshot_node(self._source_record, row, subject)
            if self._bacdive_join_guard is not None
            else None
        )
        if record_node is not None:
            subject = record_node[ID_COLUMN]
            if self.include_bacdive_snapshot:
                node_writer.writerow([record_node.get(key, "") for key in self.node_header])
                self._seen_nodes.add(subject)
        for column in BACDIVE_SNAPSHOT_COLUMNS:
            raw = row.get(column)
            for label in split_snapshot_values(column, raw):
                obj = (
                    self._resolve_source_attribute_curie(label, column, node_writer)
                    if self.include_bacdive_snapshot
                    else observation_audit.source_attribute_curie(column, label)
                )
                claim = self._make_edge_row(
                    subject,
                    HAS_ATTRIBUTE_PREDICATE,
                    obj,
                    HAS_ATTRIBUTE_RELATION,
                    self.knowledge_source,
                    description=column.replace("BacDive_", "").replace("_", " "),
                    source_column=column,
                    value=label,
                )
                if self.include_bacdive_snapshot:
                    edge_writer.writerow(claim)
                    self._stats["bacdive_snapshot_edges"] += 1
                else:
                    self._retain_observation(claim, row, observation_audit.SNAPSHOT_AUDIT_ONLY)
                mapping = self._phenotype_curation.resolve(column, label) if self._phenotype_curation else None
                if mapping is not None:
                    self._write_phenotype_normalization(
                        subject, column, label, mapping, self.knowledge_source, KNOWLEDGE_ASSERTION, MANUAL_AGENT
                    )

    def _retain_observation(self, values, native, disposition):
        """Audit the original complete claim and unsplit cell without emitting graph assertions."""
        if self._observation_report_writer is None:
            raise RuntimeError("MicrobeDecoder observation audit is not open")
        claim = dict(zip(self.edge_header, (value or "" for value in values), strict=True))
        self._observation_report_writer.writerow(observation_audit.audit_row(claim, native, disposition))
        self._stats["audit_only_observations"] += 1

    def _write_phenotype_normalization(
        self,
        subject: str,
        column: str,
        label: str,
        mapping: PhenotypeMapping,
        provenance: str,
        knowledge_level: str,
        agent_type: str,
    ) -> None:
        """Report each source use without changing evidence tier or asserting a phenotype edge."""
        if self._phenotype_report_writer is None:
            raise RuntimeError("Phenotype normalization report is not open")
        self._phenotype_report_writer.writerow(
            {
                SUBJECT_COLUMN: subject,
                SOURCE_RECORD_COLUMN: self._source_record,
                SOURCE_COLUMN: column,
                VALUE_COLUMN: self._escape_literal(label),
                VALUE_ENCODING_COLUMN: "backslash",
                PRIMARY_KNOWLEDGE_SOURCE_COLUMN: provenance,
                KNOWLEDGE_LEVEL_COLUMN: knowledge_level,
                AGENT_TYPE_COLUMN: agent_type,
                "target_curie": mapping.target_curie,
                "target_label": mapping.target_label,
                "target_category": mapping.target_category,
                "evidence_uri": mapping.evidence_uri,
                "curation_rationale": mapping.curation_rationale,
                "disposition": "reviewed_literal_grounding_not_graph_assertion",
            }
        )
        self._stats["reviewed_phenotype_reports"] += 1

    # ------------------------------------------------------------------
    # CURIE resolution
    # ------------------------------------------------------------------
    @staticmethod
    def _reviewed_sugar_record(source_row: Dict[str, Any]) -> bool:
        """Admit exact finite record/field evidence before any group or token filtering."""
        source_id = str(source_row.get(LPSN_ID_COLUMN, "")).strip()
        citation = _UNRESOLVED_BERGEY_SUGAR.get(source_id)
        if citation is None:
            return False
        if (
            source_row.get(LPSN_ID_COLUMN) != source_id
            or source_row.get("Bergey_Substrates_for_end_products") != "sugar"
            or source_row.get("Bergey_Text_for_substrates") != "NA"
            or source_row.get("Bergey_Article_link") != citation
        ):
            raise ValueError(f"Reviewed unresolved Bergey sugar evidence changed for LPSN_ID {source_id}")
        return True

    def _resolve_reviewed_sugar(
        self,
        source_row: Dict[str, Any],
        historical_target: str,
        node_writer: "csv._writer",
    ) -> str:
        """Preserve two ungrounded Bergey observations without sharing material identity."""
        if not self._reviewed_sugar_record(source_row) or historical_target != "NCIT:C71939":
            raise ValueError("Reviewed unresolved Bergey sugar mapping evidence changed")
        column = "Bergey_Substrates_for_end_products"
        # Full literal record content scopes the material without tying its ID
        # to file order. Repeated identical records share a local material, but
        # their existing CSV digest/ordinal assertion locators remain distinct.
        identity = json.dumps(
            [MICROBEDECODER, source_row, column, "sugar"],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        digest = hashlib.sha256(identity.encode("utf-8", errors="surrogateescape")).hexdigest()
        curie = f"{COMPOUND_PREFIX}{MICROBEDECODER}_unresolved_{digest}"
        self._ensure_terminal_node(
            curie, CHEMICAL_CATEGORY, "sugar", node_writer, description=_UNRESOLVED_SUGAR_DESCRIPTION
        )
        self._stats["unmatched_labels"] += 1
        entry = self._unmapped.setdefault(
            (curie, CHEMICAL_CATEGORY),
            {"label": "sugar", "source_columns": {column}, "occurrences": 0},
        )
        entry["occurrences"] = int(entry["occurrences"]) + 1
        return curie

    def _resolve_chemical_curie(
        self,
        label: str,
        node_writer: "csv._writer",
        source_column: str,
    ) -> str:
        """
        Resolve an end-product / substrate label to a CHEBI CURIE or placeholder.

        Successful external ontology resolution → return the CURIE **without**
        emitting a node stub; its ontology owns the authoritative node. The
        unified loader also resolves local compound/ingredient identifiers:
        these require a named declaration here because no ontology supplies
        them (#1073). Preserve their mapped identity and category; do not infer
        an external chemical grounding from their label.
        Miss → mint a ``kgmicrobe.compound:<slug>`` placeholder and emit
        the terminal stub (nothing else will). ``source_column`` is
        recorded in the unmapped-labels report so curators know which
        source axis to prioritise.
        """
        curie: Optional[str] = None
        if self.chemical_loader is not None:
            curie = self.chemical_loader.find_chebi_by_name(label, fuzzy_stereochemistry=True)
        if curie:
            if curie.startswith((COMPOUND_PREFIX, INGREDIENT_PREFIX)):
                name = self.chemical_loader.get_canonical_name(curie) or label
                category = self.chemical_loader.get_category(curie) or SMALL_MOLECULE_CATEGORY
                self._ensure_terminal_node(curie, category, name, node_writer)
            return curie
        return self._mint_placeholder(
            label,
            node_writer,
            prefix=COMPOUND_PREFIX,
            category=SMALL_MOLECULE_CATEGORY,
            source_column=source_column,
        )

    def _resolve_metabolism_curie(
        self,
        label: str,
        node_writer: "csv._writer",
        source_column: str,
    ) -> str:
        """
        Resolve a type_of_metabolism label to a pathway CURIE or placeholder.

        Only exact reviewed source-column/literal pairs resolve to validated
        ontology-owned process classes. Other roles, case variants, negative
        assertions and narrower processes keep the existing local fallback.
        The asserting edge retains its source record, literal, citation and
        evidence tier; normalizing its object is not new experimental evidence.
        """
        if self._process_curation is not None:
            mapping = self._process_curation.resolve(source_column, label)
            if mapping is not None:
                return mapping.target_curie
        scope = (
            self._process_scopes.resolve(_PROCESS_SOURCE_COLUMNS.get(source_column, ""), label)
            if self._process_scopes
            else None
        )
        return self._mint_placeholder(
            label,
            node_writer,
            prefix=PATHWAY_PREFIX,
            category=METABOLISM_CATEGORY,
            source_column=source_column,
            process_scope=scope,
        )

    def _resolve_source_attribute_curie(
        self,
        label: str,
        source_column: str,
        node_writer: "csv._writer",
    ) -> str:
        """
        Preserve a reported source field and exact token, without interpreting codes.

        A source value of zero is not evidence for a named negative phenotype
        until its coding scheme is mapped. Column-scoped IDs keep motility,
        spores, temperature and inequalities distinct in the graph itself.
        The generic Attribute type also covers non-phenotypic snapshot fields
        such as isolation categories, incubation periods and salt units.
        """
        return self._mint_placeholder(
            label,
            node_writer,
            prefix=SOURCE_ATTRIBUTE_PREFIX,
            category=ATTRIBUTE_CATEGORY,
            source_column=source_column,
        )

    def _mint_placeholder(
        self,
        label: str,
        node_writer: "csv._writer",
        prefix: str,
        category: str,
        source_column: str,
        process_scope: Optional[ProcessScope] = None,
    ) -> str:
        """
        Return a stable ``<prefix><slug>`` CURIE and emit the terminal stub.

        Placeholder CURIEs land in the caller-supplied ``kgmicrobe.*``
        prefix (``pathway``, ``compound``, or ``source_attribute`` — each already
        registered as a section of ``custom_curies.yaml``). The stub node
        carries the raw source label so the merged KG surfaces something
        human-readable even before the label gets a proper METPO / CHEBI
        mapping. ``source_column`` is tallied into ``self._unmapped`` so
        the end-of-run ``unmapped_labels.tsv`` report knows which source
        column(s) contributed this placeholder.
        """
        curie = f"{prefix}{slugify_label(label)}"
        name = label
        description = None
        if process_scope is not None:
            curie = process_scope.curie
            description = process_scope.description
        attribute_mapping = None
        if prefix == SOURCE_ATTRIBUTE_PREFIX:
            curie = observation_audit.source_attribute_curie(source_column, label)
            dimension = source_column.removeprefix("BacDive_").replace("_", " ")
            name = f"reported {dimension}: {label} (source value)"
            description = (
                f"Reported MicrobeDecoder {source_column} field value; not a decoded phenotype "
                "or a claim that every member of the taxon has a trait. "
                "Source record, field and literal token are retained on the asserting edge."
            )
            attribute_mapping = (
                self._phenotype_curation.resolve(source_column, label) if self._phenotype_curation else None
            )
            if self._faprotax_curation is not None:
                reviewed_prediction = self._faprotax_curation.authority.resolve(source_column, label)
                if reviewed_prediction is not None:
                    attribute_mapping = reviewed_prediction
            if attribute_mapping is not None:
                description = (
                    f"Reported MicrobeDecoder {source_column} field value. "
                    "has_attribute_type is KG-Microbe's reviewed classification of this exact source value, "
                    "not an independently observed phenotype or a claim that every member of the taxon has a trait. "
                    "Source record, field, literal token and evidence tier remain on the original asserting edge."
                )
        self._ensure_terminal_node(
            curie, category, name, node_writer, description=description, attribute_mapping=attribute_mapping
        )
        self._stats["unmatched_labels"] += 1
        # Aggregate per placeholder CURIE. Same CURIE from multiple
        # columns keeps them all in the ``source_columns`` set so the
        # curation report shows the union.
        key = (curie, category)
        entry = self._unmapped.setdefault(
            key,
            {"label": label, "source_columns": set(), "occurrences": 0},
        )
        entry["source_columns"].add(source_column)  # type: ignore[union-attr]
        entry["occurrences"] = int(entry["occurrences"]) + 1
        return curie

    def _write_unmapped_report(self) -> None:
        """
        Emit a per-label curation queue as ``unmapped_labels.tsv``.

        Sorted by occurrence count descending so the top rows are the
        highest-leverage curation targets. Feeds the "which MicrobeDecoder
        labels most need a canonical mapping" question the paper's
        readers and downstream curators care about (issue #650).

        Columns:

        - ``placeholder_curie`` — the ``kgmicrobe.{pathway,compound,source_attribute}:<slug>``
          CURIE this run minted for the label
        - ``category`` — the placeholder's biolink category
        - ``label`` — the raw source label
        - ``source_columns`` — pipe-delimited set of source columns this
          label appeared under (``bergey:type_of_metabolism`` /
          ``vpi:major_end_products`` / ``BacDive_Oxygen_tolerance`` / …)
        - ``occurrences`` — how many edges this placeholder anchors this run

        An empty report is still written so a later run with no placeholders
        cannot inherit a stale curation queue from an earlier run.
        """
        target = self.output_dir / _UNMAPPED_REPORT_FILENAME
        rows = [
            {
                "placeholder_curie": curie,
                "category": category,
                "label": self._escape_literal(entry["label"]),
                "source_columns": "|".join(sorted(entry["source_columns"])),  # type: ignore[arg-type]
                "occurrences": entry["occurrences"],
            }
            for (curie, category), entry in self._unmapped.items()
        ]
        # Sort by count desc, then CURIE asc for stable output.
        rows.sort(key=lambda r: (-int(r["occurrences"]), r["placeholder_curie"]))
        with open(target, "w", newline="") as fh:
            writer = tsv_dict_writer(
                fh,
                fieldnames=["placeholder_curie", "category", "label", "source_columns", "occurrences"],
            )
            writer.writeheader()
            writer.writerows(rows)

    def _ensure_terminal_node(
        self,
        curie: str,
        category: str,
        name: str,
        node_writer: "csv._writer",
        description: Optional[str] = None,
        attribute_mapping: Optional[PhenotypeMapping] = None,
    ) -> None:
        """
        Emit a placeholder terminal node once per run (dedup via _seen_nodes).

        Called for locally owned placeholder or mapped compound/ingredient
        CURIEs — never for an external cross-reference target (NCBITaxon, GTDB, CHEBI,
        bacdive, GOLD) whose authoritative node is provided by
        another transform. IMG genome endpoints are declared here because no
        upstream IMG transform owns their declarations. See the add-transform skill's Phase 6
        "anti-patterns" for the reasoning.
        """
        if curie in self._seen_nodes:
            return
        self._seen_nodes.add(curie)
        node_writer.writerow(
            self._make_node_row(curie, category, name, description=description, attribute_mapping=attribute_mapping)
        )

    # ------------------------------------------------------------------
    # Row builders
    # ------------------------------------------------------------------
    def _make_node_row(
        self,
        node_id: str,
        category: str,
        name: str,
        description: Optional[str] = None,
        attribute_mapping: Optional[PhenotypeMapping] = None,
    ) -> List:
        """Build a node row in canonical Transform.node_header order."""
        row = [None] * len(self.node_header)
        row[self.node_header.index(ID_COLUMN)] = node_id
        row[self.node_header.index(CATEGORY_COLUMN)] = category
        row[self.node_header.index(NAME_COLUMN)] = self._escape_literal(name)
        row[self.node_header.index(DESCRIPTION_COLUMN)] = self._escape_literal(description)
        row[self.node_header.index(PROVIDED_BY_COLUMN)] = self.knowledge_source
        if attribute_mapping is not None:
            if category != ATTRIBUTE_CATEGORY or not node_id.startswith(SOURCE_ATTRIBUTE_PREFIX):
                raise ValueError("Reviewed attribute types belong only on source Attribute nodes")
            row[self.node_header.index(HAS_ATTRIBUTE_TYPE_COLUMN)] = attribute_mapping.target_curie
            row[self.node_header.index(ATTRIBUTE_TYPE_SOURCE_COLUMN)] = ATTRIBUTE_TYPE_CURATION_SOURCE
            row[self.node_header.index(ATTRIBUTE_TYPE_EVIDENCE_COLUMN)] = attribute_mapping.evidence_uri
            row[self.node_header.index(ATTRIBUTE_TYPE_RATIONALE_COLUMN)] = self._escape_literal(
                attribute_mapping.curation_rationale
            )
        return row

    def _make_edge_row(
        self,
        subject: str,
        predicate: str,
        obj: str,
        relation: str,
        primary_knowledge_source: str,
        description: Optional[str] = None,
        publications: Optional[str] = None,
        original_object: Optional[str] = None,
        source_column: Optional[str] = None,
        value: Optional[str] = None,
        source_citation: Optional[str] = None,
        *,
        knowledge_level: str = KNOWLEDGE_ASSERTION,
        agent_type: str = MANUAL_AGENT,
    ) -> List:
        """
        Build an edge row in canonical Transform.edge_header order.

        Context is part of assertion identity, not merely a curation report.
        ``value`` uses reversible backslash escaping for TSV control characters
        and literal backslashes, explicitly declared by ``value_encoding``.
        Numeric operators and source codes remain unchanged.
        """
        row = [None] * len(self.edge_header)
        row[self.edge_header.index(SUBJECT_COLUMN)] = subject
        row[self.edge_header.index(PREDICATE_COLUMN)] = predicate
        row[self.edge_header.index(OBJECT_COLUMN)] = obj
        row[self.edge_header.index(RELATION_COLUMN)] = relation
        row[self.edge_header.index(PRIMARY_KNOWLEDGE_SOURCE_COLUMN)] = primary_knowledge_source
        row[self.edge_header.index(KNOWLEDGE_LEVEL_COLUMN)] = knowledge_level
        row[self.edge_header.index(AGENT_TYPE_COLUMN)] = agent_type
        row[self.edge_header.index(ORIGINAL_OBJECT_COLUMN)] = original_object
        row[self.edge_header.index(DESCRIPTION_COLUMN)] = self._escape_literal(description)
        row[self.edge_header.index(PUBLICATIONS_COLUMN)] = publications
        row[self.edge_header.index(SOURCE_COLUMN)] = source_column
        row[self.edge_header.index(SOURCE_RECORD_COLUMN)] = self._source_record
        row[self.edge_header.index(VALUE_COLUMN)] = self._escape_literal(value)
        row[self.edge_header.index(SOURCE_CITATION_COLUMN)] = self._escape_literal(source_citation)
        row[self.edge_header.index(SOURCE_CITATION_BYTES_COLUMN)] = (
            base64.b64encode(source_citation.encode("utf-8", errors="surrogateescape")).decode("ascii")
            if source_citation is not None
            else None
        )
        row[self.edge_header.index(VALUE_ENCODING_COLUMN)] = "backslash" if value is not None else None
        return row

    @staticmethod
    def _escape_literal(value: Optional[str]) -> Optional[str]:
        """Encode backslashes and TSV control characters without CSV quoting."""
        if value is None:
            return None
        # Display the upstream CSV's rare non-UTF8 citation bytes with the
        # historical replacement policy; source_citation_base64 keeps exact bytes.
        value = value.encode("utf-8", errors="surrogateescape").decode("utf-8", errors="replace")
        return value.replace("\\", "\\\\").replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n")

    # ------------------------------------------------------------------
    # Input resolution + summary
    # ------------------------------------------------------------------
    def _resolve_input(self, data_file: Union[Optional[Path], Optional[str]]) -> Path:
        """Return a Path to the CSV, unzipping first if only the zip is present."""
        # Explicit override wins.
        if data_file is not None:
            candidate = Path(data_file)
            if not candidate.is_absolute():
                candidate = self.input_base_dir / candidate
            if candidate.suffix.lower() == ".zip":
                return self._unzip(candidate)
            return candidate

        # Search order: extracted CSV under the transform's raw dir → zip
        # under the raw dir → CSV under the caller's input_base_dir → zip
        # under input_base_dir. The first three cover regular downloads;
        # the last is the developer/test convenience path.
        for candidate in (
            MICROBEDECODER_RAW_DIR / _CSV_INSIDE_ZIP,
            MICROBEDECODER_RAW_DIR / _DEFAULT_ZIP_NAME,
            self.input_base_dir / _CSV_INSIDE_ZIP,
            self.input_base_dir / _DEFAULT_ZIP_NAME,
        ):
            if not candidate.is_file():
                continue
            return self._unzip(candidate) if candidate.suffix.lower() == ".zip" else candidate
        # Fall through — return the first-choice path so run()'s
        # FileNotFoundError message points at a canonical location.
        return MICROBEDECODER_RAW_DIR / _CSV_INSIDE_ZIP

    def _unzip(self, zip_path: Path) -> Path:
        """
        Extract ``database.csv`` beside the zip, again whenever it is not the zip's copy.

        The zip is the pinned download (#1420) and the CSV is derived from it. An
        existing CSV is reused only when its size and CRC-32 match the zip member's,
        so re-fetching the zip refreshes a stale extraction. The CSV is written
        atomically: an interrupted extraction never leaves a partial file behind.
        """
        csv_target = zip_path.parent / _CSV_INSIDE_ZIP
        with zipfile.ZipFile(zip_path) as zf:
            # Robust: the archive nests the CSV under a directory when
            # GitHub delivers it as a source download. Find the first entry
            # matching the target filename, regardless of nesting.
            members = [n for n in zf.namelist() if Path(n).name == _CSV_INSIDE_ZIP]
            if not members:
                raise FileNotFoundError(
                    f"{zip_path} does not contain {_CSV_INSIDE_ZIP}; members were {zf.namelist()!r}"
                )
            member = zf.getinfo(members[0])
            if (
                csv_target.is_file()
                and csv_target.stat().st_size == member.file_size
                and _crc32(csv_target) == member.CRC
            ):
                return csv_target
            if csv_target.exists():
                logger.info("[microbedecoder] %s is not the copy in %s; extracting it again", csv_target, zip_path)
            with zf.open(member) as src, atomic_write(csv_target, "wb") as dst:
                shutil.copyfileobj(src, dst)
        return csv_target

    def _log_summary(self) -> None:
        """Print a one-line summary of what got emitted."""
        s = self._stats
        logger.info(
            "[microbedecoder] rows=%d, crosswalk_edges=%d, metabolism_edges=%d, "
            "bacdive_snapshot_edges=%d, unmatched_labels=%d, crosswalk_quarantined=%d",
            s["rows_processed"],
            s["crosswalk_edges"],
            s["metabolism_edges"],
            s["bacdive_snapshot_edges"],
            s["unmatched_labels"],
            s["crosswalk_quarantined"],
        )
        print(
            f"[microbedecoder] rows={s['rows_processed']}, "
            f"crosswalk_edges={s['crosswalk_edges']}, "
            f"metabolism_edges={s['metabolism_edges']}, "
            f"bacdive_snapshot_edges={s['bacdive_snapshot_edges']}, "
            f"reviewed_phenotype_reports={s['reviewed_phenotype_reports']}, "
            f"crosswalk_quarantined={s['crosswalk_quarantined']}, "
            f"unmatched_labels={s['unmatched_labels']}"
        )
