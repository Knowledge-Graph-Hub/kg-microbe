"""
Metatraits transform class.

Reads metatraits summary JSONL files from data/raw, resolves taxon names to NCBITaxon IDs,
maps trait names to METPO/ontology terms, and outputs KGX nodes.tsv and edges.tsv.
"""

import csv
import hashlib
import json
import math
import multiprocessing
import os
import re
import shutil
import warnings
from contextlib import nullcontext

# Suppress pkg_resources deprecation warning from eutils (via oaklib)
# eutils is unmaintained but required by oaklib; warning doesn't affect functionality
warnings.filterwarnings("ignore", message=".*pkg_resources is deprecated.*", category=UserWarning)
from pathlib import Path  # noqa: E402
from typing import Any, Dict, List, Optional, Set, TextIO, Tuple, Union  # noqa: E402

import pandas as pd  # noqa: E402
import yaml  # noqa: E402
from oaklib import get_adapter  # noqa: E402
from tqdm import tqdm  # noqa: E402

from kg_microbe.transform_utils.constants import (  # noqa: E402
    AUTOMATED_AGENT,
    CAPABLE_OF_PREDICATE,
    CURIE_COLUMN,
    CUSTOM_CURIES_YAML_FILE,
    HAS_ATTRIBUTE_PREDICATE,
    HAS_PHENOTYPE,
    HAS_PHENOTYPE_PREDICATE,
    ID_COLUMN,
    INFERRED_SUBCLASS_RELATION,
    METATRAITS,
    NCBI_CATEGORY,
    NCBITAXON_NODES_FILE,
    NCBITAXON_SOURCE,
    OBSERVATION,
    PREDICTION,
    PROVISIONAL_SPECIES_PREFIX,
    RAW_DATA_DIR,
    STRAIN_PREFIX,
    SUBCLASS_PREDICATE,
)
from kg_microbe.transform_utils.metatraits.io import (  # noqa: E402
    StreamingRowWriter as _StreamingRowWriter,
)
from kg_microbe.transform_utils.metatraits.io import open_jsonl as _open_jsonl  # noqa: E402
from kg_microbe.transform_utils.metatraits.io import open_maybe_gzipped as _open_maybe_gzipped  # noqa: E402
from kg_microbe.transform_utils.transform import Transform  # noqa: E402
from kg_microbe.utils.chemical_mapping_utils import ChemicalMappingLoader  # noqa: E402
from kg_microbe.utils.ingredient_identity import ingredient_mapping_allowed  # noqa: E402
from kg_microbe.utils.mapping_file_utils import load_metpo_mappings, uri_to_curie  # noqa: E402
from kg_microbe.utils.metpo_predicates import (  # noqa: E402
    PREDICATE_TO_RELATION,
    to_biolink_predicate,
)
from kg_microbe.utils.microbial_trait_mappings import load_microbial_trait_mappings  # noqa: E402
from kg_microbe.utils.oak_utils import search_by_label  # noqa: E402

# _NCBITAXON_DB_MIN_SIZE is single-sourced in ontology_utils, beside the
# builder that enforces it (_ensure_ncbitaxon_db).
from kg_microbe.utils.ontology_utils import (  # noqa: E402
    _NCBITAXON_DB_MIN_SIZE,
    _db_is_for_ontology,
)
from kg_microbe.utils.pandas_utils import drop_duplicates  # noqa: E402
from kg_microbe.utils.tsv_io import tsv_writer  # noqa: E402

# Input file names (transform accepts either ncbi_* or metatraits_* convention)
# NOTE: Only process species-level files, not genus or family summaries
METATRAITS_INPUT_FILES = [
    "ncbi_species_summary.jsonl.gz",
    "metatraits_species_summary.jsonl.gz",
]


def _metpo_json_path(input_dir: Optional[Path] = None) -> Path:
    """Return the configured METPO JSON path without mutating repository data."""
    if input_dir is not None and Path(input_dir).resolve() != RAW_DATA_DIR.resolve():
        candidate = Path(input_dir) / "metpo.json"
        if candidate.exists():
            return candidate
    env_path = os.environ.get("KG_MICROBE_METPO_JSON")
    if env_path:
        return Path(env_path)
    if input_dir is not None:
        candidate = Path(input_dir) / "metpo.json"
        if candidate.exists():
            return candidate
    return RAW_DATA_DIR / "metpo.json"


def _ncbitaxon_db_paths() -> Tuple[Path, Path]:
    """Return (local_db, oak_cache) paths for the NCBITaxon OAK DB."""
    return (
        NCBITAXON_SOURCE.parent / "ncbitaxon.db",
        Path.home() / ".data" / "oaklib" / "ncbitaxon.db",
    )


def _validate_ncbitaxon_db(db_path: Path) -> Tuple[bool, str]:
    """
    Validate that db_path is a healthy NCBITaxon SQLite DB.

    Checks file size (guards against truncated extractions), then issues a
    single label lookup via OAK. Returns (ok, reason); reason is empty on success.
    """
    try:
        resolved = db_path.resolve()
    except OSError as e:
        return False, f"cannot resolve path: {e}"
    if not resolved.exists():
        return False, f"missing: {resolved}"
    size = resolved.stat().st_size
    if size < _NCBITAXON_DB_MIN_SIZE:
        return False, f"too small ({size / 1e6:.1f} MB < {_NCBITAXON_DB_MIN_SIZE / 1e9:.0f} GB)"
    # Identity first: every SemSQL database has the same shape, so a queryable
    # one proves nothing about which ontology it holds. The real chebi.db passed
    # every check here while taxon lookups returned nothing, and the transform
    # then accumulated unresolved taxa silently.
    if _db_is_for_ontology(str(resolved), "ncbitaxon") is False:
        return False, f"does not contain NCBITaxon: {resolved}"
    try:
        adapter = get_adapter(f"sqlite:{db_path}")
        hits = list(adapter.basic_search("Bacteria"))
    except Exception as e:  # noqa: BLE001
        return False, f"{e.__class__.__name__}: {e}"
    # The search result was discarded, so a database that answered with nothing
    # counted as valid.
    if not hits:
        return False, f"no match for 'Bacteria' in {resolved}"
    return True, ""


def _ensure_ncbitaxon_db_ready() -> None:
    """
    Pre-flight check the NCBITaxon OAK DB (parent-only, before workers fork).

    Guarantees that when workers call :func:`_get_ncbitaxon_adapter` they find a
    valid DB via the ``data/raw/ncbitaxon.db`` symlink and never need to heal the
    cache themselves. Healing concurrently across workers is what corrupted the
    cache in the first place (multiple overlapping downloads to the same path).

    Raises RuntimeError with remediation steps if no valid DB can be found.
    """
    from kg_microbe.utils.ontology_utils import _ensure_ncbitaxon_db

    local_db, oak_cache = _ncbitaxon_db_paths()

    # Build/realign FIRST, before validating. Validation only asks "is this DB
    # readable" — a healthy 13 GB DB at the wrong release passes it — so gating
    # the builder behind it made the drift rebuild unreachable in practice and
    # left the single-source rule advisory for NCBITaxon (F3). The cost is one
    # release-stamp read of the OWL head plus one sqlite query per run.
    #
    # Called from `run()` regardless of MP mode. Sequential runs used to
    # bypass this entirely and rely on OAK's lazy download/refresh, which
    # never realigned drift; the caller now invokes this unconditionally so
    # #614 is closed on the sequential path too.
    ensured = _ensure_ncbitaxon_db(str(local_db))

    ok, reason = _validate_ncbitaxon_db(local_db)
    if ok:
        if ensured.built:
            print(f"  NCBITaxon DB built from OWL: {local_db}")
        else:
            print(f"  NCBITaxon DB validated: {local_db} -> {local_db.resolve()}")
        return

    print(f"  NCBITaxon DB at {local_db} invalid ({reason})")
    # Never replace a real local DB with the OAK symlink. Keying this on
    # `ensured.built` protected it for exactly one run: the next run reuses the
    # same DB, reports built=False, and the fallback below would unlink hours of
    # work — which the old message's "re-run" advice walked users straight into
    # (#635). Deleting it has to be the user's explicit act.
    if local_db.exists() and not local_db.is_symlink():
        built_note = " just built from the OWL" if ensured.built else ""
        raise RuntimeError(
            f"The NCBITaxon DB at {local_db}{built_note} failed validation ({reason}).\n"
            "Not replacing it with OAK's prebuilt cache, since that would discard a "
            "build that takes hours and reintroduce the release drift this pipeline "
            "avoids.\n"
            f"If it is genuinely corrupt, delete it (rm {local_db}) and re-run — the "
            "next run rebuilds from ncbitaxon.owl, or falls back to the cache if "
            "`semsql` is unavailable."
        )

    # Fallback: adopt OAK's prebuilt cache. Its release is whatever the upstream
    # CDN last published and may lag ncbitaxon.owl; assert_ncbitaxon_version_alignment
    # surfaces that gap.
    if oak_cache.exists():
        cache_ok, cache_reason = _validate_ncbitaxon_db(oak_cache)
        if cache_ok:
            # Only an absent path or a stale symlink reaches here — a real file
            # raises above — so this can never delete a local build.
            if local_db.is_symlink():
                local_db.unlink()
            local_db.symlink_to(oak_cache)
            print(f"  Repaired symlink: {local_db} -> {oak_cache}")
            return
        print(f"  OAK cache also invalid ({cache_reason})")

    # No valid DB anywhere. Fail fast with remediation rather than triggering
    # concurrent downloads across workers.
    raise RuntimeError(
        "NCBITaxon OAK database is missing or corrupt.\n"
        f"  local: {local_db} ({reason})\n"
        f"  cache: {oak_cache} ({'missing' if not oak_cache.exists() else 'invalid'})\n"
        "Remediation:\n"
        "  1. Remove the local DB (a symlink here is safe to delete):\n"
        "     rm data/raw/ncbitaxon.db\n"
        "  2. Re-run the transform; it rebuilds from ncbitaxon.owl via `semsql make`.\n"
        "     Refreshing OAK's prebuilt cache instead does NOT realign the release,\n"
        "     and deleting ~/.data/oaklib/ncbitaxon.db while data/raw/ncbitaxon.db\n"
        "     symlinks to it leaves a dangling link."
    )


def _get_ncbitaxon_adapter():
    """
    Get OAK adapter for NCBITaxon. Assumes the DB was validated in the parent.

    Workers MUST NOT attempt cache repair or remote downloads — concurrent heals
    corrupt the shared cache. If the symlink resolves to a bad DB here, it means
    parent validation was skipped; raise with a clear message.
    """
    local_db, _ = _ncbitaxon_db_paths()
    if not local_db.exists():
        raise RuntimeError(
            f"NCBITaxon DB missing at {local_db}. "
            "Parent process must call _ensure_ncbitaxon_db_ready() before spawning workers."
        )
    return get_adapter(f"sqlite:{local_db}")


def _process_file_worker(args: Tuple[Path, Path, Dict[str, Any], bool]) -> Dict[str, Any]:
    """
    Worker function for parallel file processing.

    Must be module-level for multiprocessing pickle support.

    :param args: Tuple of (input_file, temp_dir, shared_init_data, show_status)
    :return: Dictionary with processing results
    """
    input_file, temp_dir, shared_init, show_status = args

    # Reconstruct transform instance in worker process using correct class
    transform_class = shared_init.get("transform_class", MetaTraitsTransform)
    transform = transform_class.__new__(transform_class)
    transform._init_from_shared_data(shared_init)

    try:
        # Process file
        result = transform._process_single_file(input_file, temp_dir, show_status)
        return result
    finally:
        # Clean up OAK adapter resources to prevent semaphore leaks
        try:
            if hasattr(transform, "_ncbi_adapter") and transform._ncbi_adapter is not None:
                if hasattr(transform._ncbi_adapter, "engine") and transform._ncbi_adapter.engine is not None:
                    transform._ncbi_adapter.engine.dispose()
            transform._ncbi_adapter = None
        except Exception:  # noqa: S110
            pass  # Ignore cleanup errors


class MetaTraitsTransform(Transform):
    """Transform metatraits summary JSONL files into KGX nodes and edges."""

    #: Reads ``ontologies/ncbitaxon_nodes.tsv`` via NCBITAXON_NODES_FILE in
    #: _load_ncbitaxon_labels. metatraits_gtdb inherits this. Undeclared until
    #: #1035, because the path lives in constants.py rather than here.
    TRANSFORM_INPUTS = ("ontologies",)

    DATA_INPUTS = ("mappings/kgmicrobe_unified_entity_mappings.sssom.tsv.gz",)
    OPTIONAL_CONSUMED_INPUTS = (("ec_to_go", "data/raw/ec2go.txt"),)
    COMPOUND_QUESTION_REPORT = "compound_oxygen_questions.jsonl"
    COMPOUND_QUESTIONS = frozenset({"aerobic growth: chemoheterotrophy", "aerobic growth: anoxygenic phototrophy"})

    @classmethod
    def discovered_data_inputs(cls, repo_root: Path) -> tuple[str, ...]:
        """Bind exactly the positive canonical TSVs accepted by the mapping reader."""
        from kg_microbe.utils.microbial_trait_mappings import canonical_mapping_paths

        return tuple(
            path.relative_to(repo_root).as_posix() for path in canonical_mapping_paths(repo_root / "mappings/canonical")
        )

    # Measurement traits that should be excluded from unmapped_traits.tsv
    # These represent quantitative measurements, not ontology classes
    MEASUREMENT_TRAITS = {
        "temperature growth",
        "temperature minimum",
        "temperature maximum",
        "ph minimum",
        "ph maximum",
        "ph growth",
        "salinity growth",
        "salinity minimum",
        "salinity maximum",
        "genome size",
        "gene count",
        "estimated genome size",
        "estimated gene count",
        "coding density",
        "cell length minimum",
        "cell length maximum",
        "cell width minimum",
        "cell width maximum",
    }

    def __init__(
        self,
        input_dir: Optional[Union[str, Path]] = None,
        output_dir: Optional[Union[str, Path]] = None,
        use_multiprocessing: bool = True,
        num_workers: Optional[int] = None,
    ):
        """
        Initialize MetaTraitsTransform.

        :param input_dir: Input directory (default: data/raw)
        :param output_dir: Output directory (default: data/transformed)
        :param use_multiprocessing: Enable parallel processing (default: True)
        :param num_workers: Number of workers (default: auto-detect from resources)
        """
        super().__init__(METATRAITS, input_dir, output_dir)
        self.edge_header = self.edge_header + ["has_percentage", "value", "unit"]
        self.knowledge_source = "infores:metatraits"
        self.microbial_mappings = load_microbial_trait_mappings()
        self.metpo_mappings = load_metpo_mappings("metatraits synonym")

        # Initialize unified chemical mapping loader for ChEBI lookups
        try:
            self.chemical_loader = ChemicalMappingLoader()
        except (FileNotFoundError, ImportError) as e:
            print(f"  Warning: Could not load unified chemical mappings: {e}")
            self.chemical_loader = None

        # Load special chemical mappings for high-frequency unmapped traits
        self.special_chemical_mappings = self._load_special_chemical_mappings()

        # Chemical name synonyms migrated to unified_chemical_mappings.tsv.gz (Phase 2, 2026-04-07)
        # Lookups now handled by self.chemical_loader.find_chebi_by_name()

        # Load EC to GO mappings (primary source for enzyme activities with EC numbers)
        self.ec_to_go = self._load_ec_to_go()

        # Load enzyme name to GO mappings (fallback for enzymes without EC numbers)
        self.enzyme_name_to_go = self._load_enzyme_name_to_go()

        # Load NCBI to GTDB taxon mappings for unresolved taxa fallback
        self.ncbi_to_gtdb_mappings = self._load_ncbi_gtdb_mappings()

        # Load METPO binned range classes for data-driven classification
        self.metpo_binned_ranges = self._load_metpo_binned_ranges()

        # Load comprehensive METPO class/predicate lookups from ontology
        self.metpo_label_to_class = {}  # label → {curie, category, name, predicate}
        self.metpo_synonym_to_class = {}  # synonym → {curie, category, name, predicate}
        self.metpo_pattern_to_predicate = {}  # pattern keyword → {positive_id, negative_id}
        self._load_metpo_lookups()

        # Defer adapter creation until first cache miss (avoids ~2GB download when
        # ncbitaxon_nodes.tsv has full coverage)
        self._ncbi_adapter = None

        # Taxon name -> NCBITaxon ID cache
        self.ncbitaxon_name_to_id: Dict[str, str] = {}
        self._load_ncbitaxon_labels()

        # Trait name -> (curie, category, predicate) from METPO + custom_curies (fallback)
        self.trait_mapping: Dict[str, dict] = {}
        self._build_trait_mapping()

        self.unmapped_traits_file = self.output_dir / "unmapped_traits.tsv"
        self.unresolved_taxa_file = self.output_dir / "unresolved_taxa.tsv"
        self.measurement_traits_file = self.output_dir / "measurement_traits.tsv"

        # Multiprocessing configuration
        self.use_multiprocessing = use_multiprocessing
        self.num_workers = num_workers

    def _get_input_file_names(self) -> List[str]:
        """
        Get list of expected input file names.

        Subclasses can override this to use different input files
        without mutating module-level globals.

        :return: List of input file names to search for
        """
        return METATRAITS_INPUT_FILES

    def _load_metpo_binned_ranges(self) -> Dict[str, List[dict]]:
        """
        Load METPO binned range classes from metpo.json.

        Extracts binned classes (those with range_min/range_max properties)
        organized by parameter type for data-driven classification.

        :return: Dict mapping parameter type to list of binned class dicts
        """
        metpo_json_path = _metpo_json_path(self.input_base_dir)
        if not metpo_json_path.exists():
            print(f"  Warning: METPO JSON not found at {metpo_json_path}, using empty ranges")
            return {}

        try:
            with open(metpo_json_path) as f:
                data = json.load(f)

            nodes = data.get("graphs", [{}])[0].get("nodes", [])
            binned_classes = {}

            for node in nodes:
                node_id = node.get("id", "")
                label = node.get("lbl", "")

                # Extract range properties
                props = {p["pred"]: p["val"] for p in node.get("meta", {}).get("basicPropertyValues", [])}

                range_min = props.get("https://w3id.org/metpo/range_min")
                range_max = props.get("https://w3id.org/metpo/range_max")

                # Only include binned classes with 'optimum' in label and range data
                if "optimum" in label.lower() and (range_min or range_max):
                    curie = node_id.replace("https://w3id.org/metpo/", "METPO:")
                    unit = props.get("http://qudt.org/schema/qudt/ucumCode", "")

                    # Extract synonyms
                    synonyms = [s["val"] for s in node.get("meta", {}).get("synonyms", [])]

                    # Determine parameter type
                    param_type = None
                    if "temperature" in label.lower():
                        param_type = "temperature"
                    elif "ph" in label.lower():
                        param_type = "pH"
                    elif "nacl" in label.lower():
                        param_type = "NaCl"

                    if param_type:
                        if param_type not in binned_classes:
                            binned_classes[param_type] = []

                        binned_classes[param_type].append(
                            {
                                "curie": curie,
                                "label": label,
                                "range_min": (float(range_min) if range_min is not None else None),
                                "range_max": (float(range_max) if range_max is not None else None),
                                "unit": unit,
                                "synonyms": synonyms,
                            }
                        )

            # Sort by range_min for each parameter (None values last)
            for param_type in binned_classes:
                binned_classes[param_type].sort(key=lambda x: x["range_min"] if x["range_min"] is not None else -999)

            print(
                f"  Loaded METPO binned ranges: "
                f"temperature={len(binned_classes.get('temperature', []))}, "
                f"pH={len(binned_classes.get('pH', []))}, "
                f"NaCl={len(binned_classes.get('NaCl', []))}"
            )
            return binned_classes

        except Exception as e:
            print(f"  Error loading METPO binned ranges: {e}")
            return {}

    def _load_metpo_lookups(self) -> None:
        """
        Load METPO classes and predicates with labels/synonyms for pattern matching.

        Creates reverse lookup dictionaries:
        - label → class data (for direct label matching)
        - synonym → class data (for synonym matching)
        - pattern keyword → predicate ID (for trait pattern resolution)
        """
        metpo_json_path = _metpo_json_path(self.input_base_dir)
        if not metpo_json_path.exists():
            print(f"  Warning: METPO JSON not found at {metpo_json_path}")
            return

        try:
            with open(metpo_json_path) as f:
                data = json.load(f)

            nodes = data.get("graphs", [{}])[0].get("nodes", [])

            for node in nodes:
                node_id = node.get("id", "")
                label = node.get("lbl", "")
                node_type = node.get("type", "")

                if not label:
                    continue

                curie = node_id.replace("https://w3id.org/metpo/", "METPO:")

                # Extract synonyms
                synonyms = [s["val"] for s in node.get("meta", {}).get("synonyms", [])]

                # Determine category and predicate based on node type
                if node_type == "CLASS":
                    category = "biolink:PhenotypicQuality"
                    predicate = "biolink:has_phenotype"
                elif node_type == "PROPERTY":
                    # Properties are predicates, not traits
                    # Store pattern keyword → {positive: ID, negative: ID} mapping
                    is_negative = label.lower().startswith("does not ")

                    for synonym in synonyms + [label]:
                        pattern_key = synonym.lower().strip()

                        # Initialize dict if not exists
                        if pattern_key not in self.metpo_pattern_to_predicate:
                            self.metpo_pattern_to_predicate[pattern_key] = {"positive": None, "negative": None}

                        # Store as positive or negative
                        if is_negative:
                            self.metpo_pattern_to_predicate[pattern_key]["negative"] = curie
                        else:
                            self.metpo_pattern_to_predicate[pattern_key]["positive"] = curie
                    continue
                else:
                    continue

                # Create class data
                class_data = {
                    "curie": curie,
                    "category": category,
                    "name": label,
                    "predicate": predicate,
                }

                # Add to label lookup
                self.metpo_label_to_class[label.lower()] = class_data

                # Add to synonym lookups
                for synonym in synonyms:
                    self.metpo_synonym_to_class[synonym.lower()] = class_data

            print(
                f"  Loaded METPO lookups: "
                f"{len(self.metpo_label_to_class)} labels, "
                f"{len(self.metpo_synonym_to_class)} synonyms, "
                f"{len(self.metpo_pattern_to_predicate)} pattern predicates"
            )

        except Exception as e:
            print(f"  Error loading METPO lookups: {e}")

    def _load_ncbitaxon_labels(self) -> None:
        """Load NCBITaxon labels from input_dir, ontologies output, data/raw, or OAK fallback."""
        candidate_paths = []
        ordered_candidates = (
            [
                self.input_base_dir / "ncbitaxon_nodes.tsv",
                NCBITAXON_NODES_FILE,
                RAW_DATA_DIR / "ncbitaxon_nodes.tsv",
            ]
            if self.input_base_dir.resolve() != RAW_DATA_DIR.resolve()
            else [
                NCBITAXON_NODES_FILE,
                self.input_base_dir / "ncbitaxon_nodes.tsv",
                RAW_DATA_DIR / "ncbitaxon_nodes.tsv",
            ]
        )
        for candidate in ordered_candidates:
            if candidate not in candidate_paths:
                candidate_paths.append(candidate)
        for path in candidate_paths:
            if path.exists():
                try:
                    with open(path) as f:
                        f.readline()  # skip header
                        for line in f:
                            parts = line.strip().split("\t")
                            if len(parts) >= 3:
                                node_id = parts[0]
                                name = parts[2]
                                if node_id.startswith("NCBITaxon:") and name:
                                    self.ncbitaxon_name_to_id[name.lower()] = node_id
                    print(f"  Loaded {len(self.ncbitaxon_name_to_id)} NCBITaxon labels from {path.name}")
                    return
                except Exception as e:
                    print(f"Warning: Could not load NCBITaxon labels from {path}: {e}")

    def _load_special_chemical_mappings(self) -> Dict[str, dict]:
        """
        Load special chemical mappings for high-frequency unmapped traits.

        File schema is the canonical 12-column SSSOM-shape header plus two
        bespoke extension columns (``emit_predicate``, ``emit_category``)
        that carry the per-row METPO predicate and biolink category for
        the emitted edge. Maps trait patterns like
        "electron acceptor: sulfur compounds" to parent ontology terms.

        :return: Dictionary mapping trait_pattern (lowercase) -> {curie, category, name, predicate}
        """
        mappings_file = Path(__file__).resolve().parents[3] / "mappings" / "canonical" / "special_chemical_mappings.tsv"
        special_mappings = {}

        if not mappings_file.exists():
            print(f"  Warning: Special chemical mappings file not found: {mappings_file}")
            return special_mappings

        try:
            with open(mappings_file, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f, delimiter="\t")
                for row in reader:
                    trait_pattern = (
                        (row.get("subject_label_normalized") or row.get("subject_label", "")).strip().lower()
                    )
                    special_mappings[trait_pattern] = {
                        "curie": (row.get("object_id") or "").strip(),
                        "category": (row.get("emit_category") or "").strip(),
                        "name": (row.get("object_label") or "").strip(),
                        "predicate": (row.get("emit_predicate") or "").strip(),
                    }
            print(f"  Loaded {len(special_mappings)} special chemical mappings")
        except Exception as e:
            print(f"  Warning: Could not load special chemical mappings: {e}")

        return special_mappings

    def _reviewed_special_chemical(self, trait_key: str) -> Optional[dict]:
        """Return a curated override only when its ingredient identity is allowed."""
        special = self.special_chemical_mappings.get(trait_key)
        if (
            special
            and ingredient_mapping_allowed(trait_key, special["curie"])
            and ingredient_mapping_allowed(special.get("name", ""), special["curie"])
        ):
            return special.copy()
        return None

    def _reviewed_manual_mapping(self, trait_name: str) -> Optional[dict]:
        """Apply ingredient identity admission to manual Tier 2 as well as fallback routes."""
        mapping = self.microbial_mappings.get(trait_name) or self.microbial_mappings.get(trait_name.lower())
        if (
            mapping
            and ingredient_mapping_allowed(trait_name, mapping["object_id"])
            and ingredient_mapping_allowed(mapping.get("object_label", ""), mapping["object_id"])
        ):
            return mapping.copy()
        return None

    # DEPRECATED: _load_chemical_name_synonyms() removed in Phase 2 migration (2026-04-07)
    # Chemical synonyms are now loaded from unified_chemical_mappings.tsv.gz
    # via ChemicalMappingLoader.find_chebi_by_name() which includes synonym search

    def _load_ec_to_go(self) -> Dict[str, dict]:
        """
        Load EC to GO mappings from ec2go.txt.

        Maps EC numbers to GO molecular function terms.
        Format: EC:1.1.1.1 > GO:alcohol dehydrogenase (NAD+) activity ; GO:0004022

        :return: Dictionary mapping ec_number (e.g., "1.1.1.1") -> {go_id, go_label}
        """
        from kg_microbe.utils.optional_consumed_inputs import optional_input_paths

        ec2go_file = optional_input_paths(type(self))["ec_to_go"]
        ec_mappings = {}

        import re

        with self.consume_optional_input("ec_to_go") as f:
            if f is None:
                print(f"  Warning: EC to GO mappings file not found: {ec2go_file}")
                return ec_mappings
            else:
                for line in f:
                    line = line.strip()
                    # Skip comments and empty lines
                    if line.startswith("!") or not line:
                        continue

                    # Parse format: EC:1.1.1.1 > GO:label ; GO:0004022
                    match = re.match(r"^EC:([\d.-]+)\s*>\s*GO:(.+?)\s*;\s*(GO:\d+)\s*$", line)
                    if match:
                        ec_number = match.group(1).strip()
                        go_label = match.group(2).strip()
                        go_id = match.group(3).strip()

                        ec_mappings[ec_number] = {"go_id": go_id, "go_label": go_label}

        print(f"  Loaded {len(ec_mappings)} EC to GO mappings")

        return ec_mappings

    def _load_enzyme_name_to_go(self) -> Dict[str, dict]:
        """
        Load enzyme name → GO term mappings for enzymes without EC numbers.

        File schema is the canonical 12-column SSSOM-shape header plus an
        ``ec_number`` extension column. Maps enzyme names like
        "glycyl tryptophan arylamidase" to GO molecular function terms
        used for enzymes that lack EC numbers in MetaTraits data.

        :return: Dictionary mapping enzyme_name (lowercase) -> {go_id, go_label, ec_number, notes}
        """
        mappings_file = Path(__file__).resolve().parents[3] / "mappings" / "canonical" / "enzyme_name_to_go.tsv"
        enzyme_mappings = {}

        if not mappings_file.exists():
            print(f"  Warning: Enzyme name to GO mappings file not found: {mappings_file}")
            return enzyme_mappings

        try:
            with open(mappings_file, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f, delimiter="\t")
                for row in reader:
                    enzyme_name = (row.get("subject_label_normalized") or row.get("subject_label", "")).strip().lower()
                    enzyme_mappings[enzyme_name] = {
                        "go_id": (row.get("object_id") or "").strip(),
                        "go_label": (row.get("object_label") or "").strip(),
                        "ec_number": (row.get("ec_number") or "").strip(),
                        "notes": (row.get("notes") or "").strip(),
                    }
            print(f"  Loaded {len(enzyme_mappings)} enzyme name to GO mappings")
        except Exception as e:
            print(f"  Warning: Could not load enzyme name to GO mappings: {e}")

        return enzyme_mappings

    def _load_ncbi_gtdb_mappings(self) -> Dict[str, dict]:
        """
        Load NCBI to GTDB taxon mappings for unresolved taxa fallback.

        Loads from the downloaded NCBI2GTDB.tsv.gz file (metatraits.embl.de).
        Maps NCBI species names to GTDB equivalents for taxa that fail NCBITaxon lookup.

        :return: Dictionary mapping ncbi_name (lowercase) -> {gtdb_genus, gtdb_species, mapping_type, confidence}
        """
        input_candidate = self.input_base_dir / "NCBI2GTDB.tsv.gz"
        mappings_file = input_candidate if input_candidate.exists() else RAW_DATA_DIR / "NCBI2GTDB.tsv.gz"
        gtdb_mappings = {}

        if not mappings_file.exists():
            print(f"  Warning: NCBI to GTDB mappings file not found: {mappings_file}")
            return gtdb_mappings

        try:
            # Not gzip.open: this file is Drive-hosted and can arrive
            # decompressed. The except below would swallow BadGzipFile and
            # leave the mappings silently empty.
            with _open_maybe_gzipped(mappings_file) as f:
                reader = csv.DictReader(f, delimiter="\t")
                for row in reader:
                    ncbi_species = row.get("species (NCBI)", "").strip()
                    if not ncbi_species:
                        continue
                    gtdb_genus = row.get("genus (GTDB)", "").strip()
                    gtdb_species = row.get("species (GTDB)", "").strip()
                    if not gtdb_genus:
                        continue
                    ncbi_name = ncbi_species.lower()
                    # Only store first mapping encountered (highest genome count rows come first)
                    if ncbi_name not in gtdb_mappings:
                        mapping_type = "exact_species" if gtdb_species else "genus_level"
                        gtdb_mappings[ncbi_name] = {
                            "gtdb_genus": gtdb_genus,
                            "gtdb_species": gtdb_species,
                            "mapping_type": mapping_type,
                            "confidence": "high",
                        }
            if not gtdb_mappings:
                # _open_maybe_gzipped tolerates a non-gzip payload, which is right
                # for the Drive-hosted inputs that arrive decompressed — but it also
                # means an HTML quota interstitial or a 0-byte file reads as an empty
                # table and would otherwise print the success line above. Master's
                # bare gzip.open at least raised BadGzipFile here.
                print(
                    f"  Warning: {mappings_file} yielded no NCBI to GTDB mappings. "
                    "The file is present but has no usable rows — check it is the "
                    "real crosswalk and not an error page or a truncated download."
                )
            else:
                print(f"  Loaded {len(gtdb_mappings)} NCBI to GTDB taxon mappings")
        except Exception as e:
            # A partially-read file keeps whatever rows were parsed; say so, because
            # a half-loaded crosswalk is indistinguishable from a smaller one.
            print(
                f"  Warning: Could not fully load NCBI to GTDB mappings: {e} "
                f"({len(gtdb_mappings)} mappings loaded before the error)"
            )

        return gtdb_mappings

    def _get_ncbitaxon_impl(self):
        """Return OAK adapter for NCBITaxon, creating it on first use."""
        if self._ncbi_adapter is None:
            self._ncbi_adapter = _get_ncbitaxon_adapter()
        return self._ncbi_adapter

    def _search_ncbitaxon_label(self, label: str) -> List[str]:
        """
        Memoize ordinary exact-query misses for this worker's immutable ontology.

        Keep the original spelling: OAK's case-sensitive search is distinct
        from the existing lowercase positive-label index. Reset on adapter
        replacement, and never convert an ontology/search failure to a miss.
        This state is deliberately absent from shared worker initialization.
        """
        adapter = self._get_ncbitaxon_impl()
        cached = getattr(self, "_ncbi_label_miss_cache", None)
        if cached is None or cached[0] is not adapter:
            cached = self._ncbi_label_miss_cache = (adapter, set())
        misses = cached[1]
        if label in misses:
            return []
        results = search_by_label(adapter, label, limit=1)
        if not results:
            misses.add(label)
        return results

    def _search_ncbitaxon_by_label(self, search_name: str) -> Optional[str]:
        """
        Resolve taxon name to NCBITaxon ID with GTDB fallback.

        Resolution strategy:
        1. Check NCBI taxonomy (via ncbitaxon_nodes.tsv cache or OAK)
        2. If not found, check NCBI→GTDB mapping file
        3. If GTDB mapping exists, search for GTDB genus/species in NCBI

        :param search_name: Taxon name to resolve
        :return: NCBITaxon ID or None
        """
        key = search_name.lower()

        # Try NCBI cache first
        ncbitaxon_id = self.ncbitaxon_name_to_id.get(key)
        if ncbitaxon_id:
            return ncbitaxon_id

        # Try NCBI OAK lookup
        results = self._search_ncbitaxon_label(search_name)
        if results:
            ncbitaxon_id = results[0]
            self.ncbitaxon_name_to_id[key] = ncbitaxon_id
            return ncbitaxon_id

        # NCBI lookup failed - try GTDB mapping fallback
        gtdb_mapping = self.ncbi_to_gtdb_mappings.get(key)
        if gtdb_mapping:
            gtdb_genus = gtdb_mapping["gtdb_genus"]
            gtdb_species = gtdb_mapping["gtdb_species"]
            mapping_type = gtdb_mapping["mapping_type"]

            # Try exact species match first (for high-confidence exact_species mappings)
            if gtdb_species and gtdb_species != "NA" and mapping_type == "exact_species":
                # Search for "Genus species" in NCBI
                species_name = f"{gtdb_genus} {gtdb_species.replace('_', ' ')}"
                species_results = self._search_ncbitaxon_label(species_name)
                if species_results:
                    ncbitaxon_id = species_results[0]
                    self.ncbitaxon_name_to_id[key] = ncbitaxon_id
                    return ncbitaxon_id

            # Fallback to genus level (for genus_level/family_level mappings)
            genus_results = self._search_ncbitaxon_label(gtdb_genus)
            if genus_results:
                ncbitaxon_id = genus_results[0]
                # Cache with original name for future lookups
                self.ncbitaxon_name_to_id[key] = ncbitaxon_id
                return ncbitaxon_id

        return None

    def _parse_taxonomic_components(self, tax_name: str) -> dict:
        """
        Parse taxonomic components from strain-level names.

        Handles patterns:
        - "Genus sp. STRAIN_ID" → genus only
        - "Genus species STRAIN_ID" → genus + species
        - "Family bacterium STRAIN_ID" → family only
        - "Candidatus Genus species" → genus + species
        - "uncultured Genus sp." → genus only

        :param tax_name: Taxon name to parse
        :return: dict with 'genus', 'species', 'strain_id', 'type' keys
        """
        import re

        # Remove prefixes
        cleaned = re.sub(r"^(uncultured|Candidatus)\s+", "", tax_name, flags=re.IGNORECASE)

        # Pattern 1: "Genus sp. STRAIN_ID"
        match = re.match(r"^([A-Z][a-z]+)\s+sp\.\s+(.+)$", cleaned)
        if match:
            return {
                "genus": match.group(1),
                "species": None,
                "strain_id": match.group(2),
                "type": "strain",
            }

        # Pattern 2: "Family/Genus bacterium STRAIN_ID"
        match = re.match(r"^([A-Z][a-z]+)\s+bacterium\s+(.+)$", cleaned)
        if match:
            return {
                "genus": match.group(1),  # Could be family
                "species": None,
                "strain_id": match.group(2),
                "type": "bacterium",
            }

        # Pattern 3: "Genus species" (valid binomial)
        match = re.match(r"^([A-Z][a-z]+)\s+([a-z]+)$", cleaned)
        if match:
            return {
                "genus": match.group(1),
                "species": match.group(2),
                "strain_id": None,
                "type": "species",
            }

        # Pattern 4: "Genus species STRAIN_ID" (three words)
        match = re.match(r"^([A-Z][a-z]+)\s+([a-z]+)\s+(.+)$", cleaned)
        if match:
            return {
                "genus": match.group(1),
                "species": match.group(2),
                "strain_id": match.group(3),
                "type": "strain",
            }

        return {"genus": None, "species": None, "strain_id": None, "type": "unknown"}

    def _create_provisional_strain_node(
        self, tax_name: str, genus: str, species: Optional[str], strain_id: str, node_writer
    ) -> str:
        """
        Create provisional strain node.

        :param tax_name: Original taxon name
        :param genus: Genus name
        :param species: Species epithet (optional)
        :param strain_id: Strain identifier
        :param node_writer: Streaming node writer
        :return: Strain node CURIE (e.g., "kgmicrobe.strain:Genus_sp_STRAIN")
        """
        # Create strain ID from components
        if species:
            strain_curie = f"{STRAIN_PREFIX}{genus}_{species}_{strain_id}".replace(" ", "_")
        else:
            strain_curie = f"{STRAIN_PREFIX}{genus}_sp_{strain_id}".replace(" ", "_")

        # Create node
        node_writer.write_row(
            self._create_node_row(
                strain_curie,
                NCBI_CATEGORY,
                tax_name,  # Use original name as label
                description=f"Provisional strain node for {tax_name}",
            )
        )

        return strain_curie

    def _create_provisional_species_node(self, genus: str, species: str, node_writer) -> str:
        """
        Create provisional species node (reuses BacDive pattern).

        :param genus: Genus name
        :param species: Species epithet
        :param node_writer: Streaming node writer
        :return: Species node CURIE (e.g., "kgmicrobe.species:Genus_species")
        """
        species_curie = f"{PROVISIONAL_SPECIES_PREFIX}{genus}_{species}"
        species_name = f"{genus} {species}"

        node_writer.write_row(
            self._create_node_row(
                species_curie,
                NCBI_CATEGORY,
                species_name,
                description=f"Provisional species node for {species_name}",
            )
        )

        return species_curie

    def _search_higher_ranks_in_ncbitaxon(self, genus: str) -> Optional[tuple]:
        """
        Search for genus or higher ranks (family, order, class) in NCBITaxon.

        Follows BacDive strategy: try genus → family → order → class → phylum.

        :param genus: Genus name to search
        :return: (ncbitaxon_id, rank_name) or None
        """
        # Try genus first
        genus_id = self._search_ncbitaxon_by_label(genus)
        if genus_id:
            return (genus_id, "genus")

        # Try adding common suffixes for higher ranks
        rank_suffixes = {
            "aceae": "family",  # Pseudomonadaceae
            "ales": "order",  # Pseudomonadales
            "ia": "class",  # Gammaproteobacteria
            "ota": "phylum",  # Pseudomonadota
        }

        for suffix, rank in rank_suffixes.items():
            test_name = genus + suffix
            taxon_id = self._search_ncbitaxon_by_label(test_name)
            if taxon_id:
                return (taxon_id, rank)

        return None

    def _build_trait_mapping(self) -> None:
        """Build trait name -> (curie, category, predicate) from METPO and custom_curies."""
        for synonym, metpo_data in self.metpo_mappings.items():
            category_url = metpo_data.get("inferred_category", "")
            category = uri_to_curie(category_url) if category_url else "biolink:PhenotypicQuality"
            predicate_biolink = metpo_data.get("predicate_biolink_equivalent", "")
            predicate = uri_to_curie(predicate_biolink) if predicate_biolink else "biolink:has_phenotype"
            self.trait_mapping[synonym] = {
                "curie": metpo_data["curie"],
                "category": category,
                "name": metpo_data["label"],
                "predicate": predicate,
            }
            self.trait_mapping[synonym.lower()] = self.trait_mapping[synonym]

        if CUSTOM_CURIES_YAML_FILE.exists():
            with open(CUSTOM_CURIES_YAML_FILE) as f:
                custom_data = yaml.safe_load(f)
            custom_map = {
                k: v for first in (custom_data or {}).values() if isinstance(first, dict) for k, v in first.items()
            }
            for key, value in custom_map.items():
                if not isinstance(value, dict):
                    continue
                if key not in self.trait_mapping and key.lower() not in self.trait_mapping:
                    curie = value.get("curie") or value.get(CURIE_COLUMN)
                    if curie:
                        self.trait_mapping[key] = {
                            "curie": curie,
                            "category": value.get("category", "biolink:PhenotypicQuality"),
                            "name": value.get("name", key),
                            "predicate": value.get("predicate", "biolink:has_phenotype"),
                        }
                        self.trait_mapping[key.lower()] = self.trait_mapping[key]

    def _resolve_chemical_trait(self, trait_name: str) -> Optional[dict]:
        """
        Resolve chemical-related trait names to ChEBI IDs using unified mappings.

        Handles patterns like:
        - "carbon source: glucose" -> CHEBI:17234
        - "produces: ethanol" -> CHEBI:16236
        - "ferments: lactose" -> CHEBI:17716

        :param trait_name: The trait name to resolve
        :return: dict with curie, category, name, predicate or None if no match
        """
        # Check special mappings first (parent classes, materials, etc.)
        trait_key = trait_name.strip().lower()
        special = self._reviewed_special_chemical(trait_key)
        if special:
            return special

        if not self.chemical_loader:
            return None

        import re

        # Extract chemical name and predicate from patterns using METPO lookups
        # Try common pattern keywords loaded from METPO
        pattern_keywords = [
            "carbon source",
            "assimilation",
            "produces",
            "ferments",
            "hydrolyzes",
            "oxidizes",
            "reduces",
            "degrades",
            "utilizes",
        ]

        for keyword in pattern_keywords:
            # Create pattern: "keyword: [chemical]"
            pattern = rf"^{re.escape(keyword)}:\s*(.+)$"
            match = re.match(pattern, trait_name.lower())
            if match:
                chemical_name = match.group(1).strip()

                # Strip concentration prefixes (e.g., "1 %", "0.01 %", "10 mM")
                # This allows "1 % sodium lactate" to match "sodium lactate" in unified file
                chemical_name = re.sub(r"^\d+(\.\d+)?\s*(%|mM|µM|μM|mg/ml|g/l|M)\s+", "", chemical_name)

                # Strip concentration suffixes (e.g., "glycine 1%" → "glycine")
                chemical_name = re.sub(r"\s+\d+(\.\d+)?\s*(%|mM|µM|μM|mg/ml|g/l|M)$", "", chemical_name)

                # Remove parenthetical concentrations (e.g., "yeast extract (0.01 %, w/v)")
                chemical_name = re.sub(r"\s*\([^)]*(%|w/v|v/v)[^)]*\)\s*", " ", chemical_name).strip()

                # Lookup predicate from METPO (use positive predicate)
                predicate_data = self.metpo_pattern_to_predicate.get(keyword.lower())
                if not predicate_data or not predicate_data.get("positive"):
                    continue

                metpo_predicate = predicate_data["positive"]

                # Lookup chemical via unified mappings (includes synonyms)
                # Enable fuzzy stereochemistry matching to handle variants like "(-)-D-glucose"
                chebi_id = self.chemical_loader.find_chebi_by_name(chemical_name, fuzzy_stereochemistry=True)

                if chebi_id:
                    canonical_name = self.chemical_loader.get_canonical_name(chebi_id)
                    return {
                        "curie": chebi_id,
                        "category": "biolink:ChemicalEntity",
                        "name": canonical_name or chemical_name,
                        "predicate": metpo_predicate,
                    }

        return None

    def _resolve_metabolic_trait(self, trait_name: str) -> Optional[dict]:
        """
        Resolve metabolic process trait names (electron acceptors, respiration, reduction, oxidation, etc.).

        Handles patterns like:
        - "electron acceptor: sulfate" -> CHEBI:16189
        - "respiration: nitrate" -> CHEBI:17632
        - "reduction: elemental sulfur" -> CHEBI:26833
        - "oxidation: methanol" -> CHEBI:17790
        - "denitrification: nitrate" -> CHEBI:17632
        - "degradation: cellulose" -> CHEBI:18246
        - "hydrolysis: urea" -> CHEBI:16199

        :param trait_name: The trait name to resolve
        :return: dict with curie, category, name, predicate or None if no match
        """
        # Check special mappings first (parent classes, materials, etc.)
        trait_key = trait_name.strip().lower()
        special = self._reviewed_special_chemical(trait_key)
        if special:
            return special

        if not self.chemical_loader:
            return None

        import re

        # Pattern keywords and their lookup types (chemical vs material)
        # lookup_type: "chemical" = ChEBI only, "material" = ChEBI or fallback to hardcoded
        pattern_configs = [
            ("electron acceptor", "chemical"),
            ("electron donor", "chemical"),
            ("respiration", "chemical"),
            ("reduction", "chemical"),
            ("oxidation", "chemical"),
            ("oxidation in darkness", "chemical"),
            ("denitrification", "chemical"),
            ("ammonification", "chemical"),
            ("aerobic catabolization", "chemical"),
            ("anaerobic catabolization", "chemical"),
            ("degradation", "material"),
            ("hydrolysis", "material"),
        ]

        for keyword, _lookup_type in pattern_configs:
            # Create pattern: "keyword: [substance]"
            pattern = rf"^{re.escape(keyword)}:\s*(.+)$"
            match = re.match(pattern, trait_name.lower())
            if match:
                substance_name = match.group(1).strip()

                # Strip concentration prefixes (e.g., "1 %", "0.01 %", "10 mM")
                # This allows "1 % sodium lactate" to match "sodium lactate" in unified file
                substance_name = re.sub(r"^\d+(\.\d+)?\s*(%|mM|µM|μM|mg/ml|g/l|M)\s+", "", substance_name)

                # Strip concentration suffixes (e.g., "glycine 1%" → "glycine")
                substance_name = re.sub(r"\s+\d+(\.\d+)?\s*(%|mM|µM|μM|mg/ml|g/l|M)$", "", substance_name)

                # Remove parenthetical concentrations (e.g., "yeast extract (0.01 %, w/v)")
                substance_name = re.sub(r"\s*\([^)]*(%|w/v|v/v)[^)]*\)\s*", " ", substance_name).strip()

                # Lookup predicate from METPO (use positive predicate)
                predicate_data = self.metpo_pattern_to_predicate.get(keyword.lower())
                if not predicate_data or not predicate_data.get("positive"):
                    continue

                metpo_predicate = predicate_data["positive"]

                # Try ChEBI lookup first (with fuzzy stereochemistry matching)
                chebi_id = self.chemical_loader.find_chebi_by_name(substance_name, fuzzy_stereochemistry=True)
                # Synonyms now handled by find_chebi_by_name() via unified chemical mappings

                if chebi_id:
                    canonical_name = self.chemical_loader.get_canonical_name(chebi_id)
                    return {
                        "curie": chebi_id,
                        "category": "biolink:ChemicalEntity",
                        "name": canonical_name or substance_name,
                        "predicate": metpo_predicate,
                    }

                # Material fallbacks are now in special_chemical_mappings.tsv
                # (urea, gelatin, esculin, starch, casein)
                # No need for hardcoded fallbacks here

        return None

    def _resolve_growth_substrate(self, trait_name: str) -> Optional[dict]:
        """
        Resolve growth substrate patterns (growth, fermentation, acid/gas/base production).

        Handles patterns like:
        - "growth: cellobiose" -> CHEBI:17057
        - "fermentation: lactose" -> CHEBI:17716 (already handled by chemical resolver)
        - "builds acid from: glucose" -> CHEBI:17234
        - "builds gas from: glucose" -> CHEBI:17234
        - "builds base from: acetate" -> CHEBI:30089

        :param trait_name: The trait name to resolve
        :return: dict with curie, category, name, predicate or None if no match
        """
        # Check special mappings first (parent classes, materials, etc.)
        trait_key = trait_name.strip().lower()
        special = self._reviewed_special_chemical(trait_key)
        if special:
            return special

        if not self.chemical_loader:
            return None

        import re

        # Use METPO pattern predicates instead of hardcoded IDs
        pattern_configs = [
            (r"^growth:\s*(.+)$", "growth"),
            (r"^builds acid from:\s*(.+)$", "builds acid from"),
            (r"^builds gas from:\s*(.+)$", "builds gas from"),
            (r"^builds base from:\s*(.+)$", "builds base from"),
        ]

        for pattern, keyword in pattern_configs:
            match = re.match(pattern, trait_name.lower())
            if match:
                substrate_name = match.group(1).strip()

                # Strip concentration prefixes (e.g., "1 %", "0.01 %", "10 mM")
                # This allows "1 % sodium lactate" to match "sodium lactate" in unified file
                substrate_name = re.sub(r"^\d+(\.\d+)?\s*(%|mM|µM|μM|mg/ml|g/l|M)\s+", "", substrate_name)

                # Strip concentration suffixes (e.g., "glycine 1%" → "glycine")
                substrate_name = re.sub(r"\s+\d+(\.\d+)?\s*(%|mM|µM|μM|mg/ml|g/l|M)$", "", substrate_name)

                # Remove parenthetical concentrations (e.g., "yeast extract (0.01 %, w/v)")
                substrate_name = re.sub(r"\s*\([^)]*(%|w/v|v/v)[^)]*\)\s*", " ", substrate_name).strip()

                # Skip non-chemical growth patterns (trophic modes)
                non_chemical_patterns = [
                    "phototrophy",
                    "chemoheterotrophy",
                    "photoautotrophy",
                    "photoheterotrophy",
                    "anoxygenic photoautotrophy",
                    "anoxygenic phototrophy",
                ]
                if substrate_name in non_chemical_patterns:
                    return None

                # Get predicate from METPO lookups
                predicate_data = self.metpo_pattern_to_predicate.get(keyword)
                if not predicate_data or not predicate_data.get("positive"):
                    continue
                metpo_predicate = predicate_data["positive"]

                # Try ChEBI lookup (with fuzzy stereochemistry matching)
                chebi_id = self.chemical_loader.find_chebi_by_name(substrate_name, fuzzy_stereochemistry=True)
                # Synonyms now handled by find_chebi_by_name() via unified chemical mappings

                if chebi_id:
                    canonical_name = self.chemical_loader.get_canonical_name(chebi_id)
                    return {
                        "curie": chebi_id,
                        "category": "biolink:ChemicalEntity",
                        "name": canonical_name or substrate_name,
                        "predicate": metpo_predicate,
                    }

        return None

    def _resolve_trophic_mode(self, trait_name: str) -> Optional[dict]:
        """
        Resolve trophic mode and growth type patterns using METPO lookups.

        Handles patterns like:
        - "growth: phototrophy" -> METPO:1000660 (phototrophic)
        - "growth: chemoheterotrophy" -> METPO:1000636 (chemoheterotrophic)
        - "aerobic growth" -> METPO:1000602 (aerobic)
        - "anaerobic growth" -> METPO:1000603 (anaerobic)

        :param trait_name: The trait name to resolve
        :return: dict with curie, category, name, predicate or None if no match
        """
        import re

        # Pattern: growth: [trophic_mode]
        # Use METPO lookups for trophic modes instead of hardcoded mappings
        match = re.match(r"^growth:\s*(.+)$", trait_name.lower())
        if match:
            mode = match.group(1).strip()

            # Try direct label lookup first
            metpo_class = self.metpo_label_to_class.get(mode)
            if not metpo_class:
                # Try synonym lookup
                metpo_class = self.metpo_synonym_to_class.get(mode)

            # If not found, try space-to-underscore conversion for compound terms
            if not metpo_class and " " in mode:
                mode_underscore = mode.replace(" ", "_")
                metpo_class = self.metpo_label_to_class.get(mode_underscore)
                if not metpo_class:
                    metpo_class = self.metpo_synonym_to_class.get(mode_underscore)

            # If not found, try converting "-trophy"/"-otrophy" suffix to "-troph"/"-otroph" or "-trophic"/"-otrophic"
            if not metpo_class and ("trophy" in mode or "otrophy" in mode):
                variants = []

                if mode.endswith("trophy"):
                    # "phototrophy" → "phototroph", "phototrophic"
                    variants.append(mode[:-1])  # Remove 'y'
                    variants.append(mode[:-1] + "ic")  # Add 'ic'
                elif mode.endswith("otrophy"):
                    # "anoxygenic phototrophy" → "anoxygenic phototroph", "anoxygenic phototrophic"
                    variants.append(mode[:-1])  # Remove 'y'
                    variants.append(mode[:-1] + "ic")  # Add 'ic'

                # Also try with underscore for compound terms
                if " " in mode:
                    for variant in variants[:]:  # Copy list to avoid modifying during iteration
                        variants.append(variant.replace(" ", "_"))

                # Special case: "anoxygenic phototrophy" → try "aerobic_anoxygenic_phototrophy"
                if "anoxygenic" in mode and "phototrophy" in mode:
                    variants.append("aerobic_anoxygenic_phototrophy")

                # Try all variants
                for variant in variants:
                    metpo_class = self.metpo_label_to_class.get(variant)
                    if not metpo_class:
                        metpo_class = self.metpo_synonym_to_class.get(variant)
                    if metpo_class:
                        break

            if metpo_class:
                # Get predicate from METPO lookups
                predicate_data = self.metpo_pattern_to_predicate.get("has phenotype")
                predicate = predicate_data["positive"] if predicate_data else "biolink:has_phenotype"

                return {
                    "curie": metpo_class["curie"],
                    "category": metpo_class["category"],
                    "name": metpo_class["name"],
                    "predicate": predicate,
                }

        # Pattern: aerobic growth / anaerobic growth
        # Use METPO lookups instead of hardcoded IDs
        predicate_data = self.metpo_pattern_to_predicate.get("has phenotype")
        predicate = predicate_data["positive"] if predicate_data else "biolink:has_phenotype"

        if trait_name.lower().startswith("aerobic growth"):
            metpo_class = self.metpo_synonym_to_class.get("aerobe")
            if metpo_class:
                return {
                    "curie": metpo_class["curie"],
                    "category": metpo_class["category"],
                    "name": metpo_class["name"],
                    "predicate": predicate,
                }
        elif trait_name.lower().startswith("anaerobic growth"):
            metpo_class = self.metpo_synonym_to_class.get("anaerobe")
            if metpo_class:
                return {
                    "curie": metpo_class["curie"],
                    "category": metpo_class["category"],
                    "name": metpo_class["name"],
                    "predicate": predicate,
                }

        return None

    def _resolve_enzyme_activity(self, trait_name: str) -> Optional[dict]:
        """
        Resolve enzyme activity patterns with or without EC numbers.

        Resolution strategy:
        1. Extract EC number and lookup in ec2go (primary source)
        2. If no EC or lookup fails, try enzyme_name_to_go (curated fallback)
        3. If both fail, return None (allows trait_mapping fallback)

        Handles patterns like:
        - "enzyme activity: alkaline phosphatase (EC3.1.3.1)" -> GO via ec2go
        - "enzyme activity: glycyl tryptophan arylamidase" -> GO via enzyme_name_to_go
        - "enzyme activity: DNase" -> None (trait_mapping handles it)

        :param trait_name: The trait name to resolve
        :return: dict with curie, category, name, predicate or None if no match
        """
        import re

        # Get predicate from METPO lookups (used for all enzyme mappings)
        predicate_data = self.metpo_pattern_to_predicate.get("shows activity of")
        predicate = predicate_data["positive"] if predicate_data else "biolink:capable_of"

        # Pattern: enzyme activity: [name] (EC[number])
        ec_match = re.match(r"^enzyme activity:\s*(.+?)\s*\(EC\s*([\d.BbXx-]+)\)\s*$", trait_name, re.IGNORECASE)
        if ec_match:
            enzyme_name = ec_match.group(1).strip()
            ec_number = ec_match.group(2).strip().upper()

            # Try EC to GO lookup (primary)
            # Normalize EC number (remove "EC" prefix if present, handle malformed like B15)
            ec_normalized = ec_number.replace("EC", "").strip()

            if ec_normalized in self.ec_to_go:
                go_mapping = self.ec_to_go[ec_normalized]
                return {
                    "curie": go_mapping["go_id"],
                    "category": "biolink:MolecularActivity",
                    "name": go_mapping["go_label"],
                    "predicate": predicate,
                }

            # EC lookup failed, fall back to using EC number directly
            # (for cases where EC is valid but not in ec2go mapping)
            # Only use if EC number looks valid (digits and dots/dashes)
            if re.match(r"^[\d.-]+$", ec_normalized):
                return {
                    "curie": f"EC:{ec_normalized}",
                    "category": "biolink:MolecularActivity",
                    "name": enzyme_name,
                    "predicate": predicate,
                }

        # Pattern: enzyme activity: [name] (without EC number)
        # Try curated enzyme_name_to_go mapping
        no_ec_match = re.match(r"^enzyme activity:\s*(.+)$", trait_name, re.IGNORECASE)
        if no_ec_match:
            enzyme_name = no_ec_match.group(1).strip().lower()

            # Check curated enzyme_name_to_go mapping
            if enzyme_name in self.enzyme_name_to_go:
                go_mapping = self.enzyme_name_to_go[enzyme_name]

                return {
                    "curie": go_mapping["go_id"],
                    "category": "biolink:MolecularActivity",
                    "name": go_mapping["go_label"],
                    "predicate": predicate,
                }

        # Let this fall through to trait_mapping or return None
        # This allows METPO mappings to handle other non-EC enzyme activities
        return None

    def _resolve_required_for_growth(self, trait_name: str) -> Optional[dict]:
        """
        Resolve 'required for growth: [substance]' patterns.

        Handles patterns like:
        - "required for growth: biotin" -> CHEBI:15956
        - "required for growth: sodium chloride" -> CHEBI:26710
        - "required for growth: yeast extract" -> FOODON:03316079

        :param trait_name: The trait name to resolve
        :return: dict with curie, category, name, predicate or None if no match
        """
        if not self.chemical_loader:
            return None

        import re

        match = re.match(r"^required for growth:\s*(.+)$", trait_name.lower())
        if match:
            substance = match.group(1).strip()

            # Try ChEBI lookup first (with fuzzy stereochemistry matching)
            chebi_id = self.chemical_loader.find_chebi_by_name(substance, fuzzy_stereochemistry=True)
            canonical_name = None
            # Chemical synonyms now handled by self.chemical_loader.find_chebi_by_name()

            # Fallback to special chemical mappings
            special_mapping = self._reviewed_special_chemical(substance)
            if not chebi_id and special_mapping:
                chebi_id = special_mapping["curie"]
                canonical_name = special_mapping["name"]

            if chebi_id:
                # Get predicate from METPO lookups
                predicate_data = self.metpo_pattern_to_predicate.get("required for growth")
                predicate = predicate_data["positive"] if predicate_data else "biolink:capable_of"

                # Get canonical name if not already set
                if not canonical_name and self.chemical_loader:
                    canonical_name = self.chemical_loader.get_canonical_name(chebi_id)

                return {
                    "curie": chebi_id,
                    "category": "biolink:ChemicalEntity",
                    "name": canonical_name or substance,
                    "predicate": predicate,
                }

        return None

    def _resolve_phenotype_trait(self, trait_name: str) -> Optional[dict]:
        """
        Resolve simple phenotype traits using METPO lookups.

        Handles patterns like:
        - "aerotolerant" -> METPO:1000609 (aerotolerant)
        - "facultative anaerobe" -> METPO:1000605 (facultatively anaerobic)
        - "acidophilic" -> METPO:1003003 (acidophilic)
        - "capnophilic" -> METPO:1005021 (capnophilic)

        :param trait_name: The trait name to resolve
        :return: dict with curie, category, name, predicate or None if no match
        """
        normalized = trait_name.lower().strip()

        # Try direct label lookup first
        metpo_class = self.metpo_label_to_class.get(normalized)
        if not metpo_class:
            # Try synonym lookup
            metpo_class = self.metpo_synonym_to_class.get(normalized)

        if metpo_class:
            # Get predicate from METPO lookups
            predicate_data = self.metpo_pattern_to_predicate.get("has phenotype")
            predicate = predicate_data["positive"] if predicate_data else "biolink:has_phenotype"

            return {
                "curie": metpo_class["curie"],
                "category": metpo_class["category"],
                "name": metpo_class["name"],
                "predicate": predicate,
            }

        return None

    def _parse_quantitative_value(self, majority_label: str) -> Optional[float]:
        """
        Parse numeric value from majority_label format.

        Handles formats like:
        - "Median: 14.8 Celsius" → 14.8
        - "Median: 3.1 % NaCl (w/v)" → 3.1
        - "Median: 6.6 pH" → 6.6

        :param majority_label: The majority label string
        :return: Float value or None if cannot parse
        """
        import re

        # Pattern: Median: 14.8 ...
        match = re.search(r"Median:\s*(-?\d+(?:\.\d+)?)", majority_label)
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                return None
        return None

    # Source-data unit strings for the three quantitative parameters that drive
    # METPO classification. Threaded into emitted edges as the `unit` column so
    # the original measurement is recoverable after binning.
    _PARAM_UNIT = {
        "temperature": "Celsius",
        "NaCl": "%NaCl(w/v)",
        "pH": "pH",
    }

    def _classify_into_binned_range(self, value: Optional[float], param_type: str) -> Optional[dict]:
        """
        Classify a value into appropriate METPO binned range class.

        Uses range_min/range_max from METPO ontology loaded at initialization.

        :param value: Numeric value to classify
        :param param_type: Parameter type ('temperature', 'pH', or 'NaCl')
        :return: Binned class dict (with source `value`/`unit`) or None
        """
        if value is None:
            return None

        bins = self.metpo_binned_ranges.get(param_type, [])
        if not bins:
            return None

        unit = self._PARAM_UNIT.get(param_type, "")

        # Find the bin that contains this value
        for bin_class in bins:
            range_min = bin_class["range_min"]
            range_max = bin_class["range_max"]

            # Check if value falls in this bin
            # range_min is inclusive lower bound (None = -infinity)
            # range_max is inclusive upper bound (None = +infinity)
            lower_ok = range_min is None or value >= range_min
            upper_ok = range_max is None or value <= range_max

            if lower_ok and upper_ok:
                return {
                    "curie": bin_class["curie"],
                    "category": "biolink:PhenotypicQuality",
                    "name": bin_class["label"],
                    "predicate": "biolink:has_phenotype",
                    "value": value,
                    "unit": unit,
                }

        # No bin found (shouldn't happen if METPO data is complete)
        return None

    def _classify_temperature_optimum_bin(self, temp_opt: Optional[float]) -> Optional[dict]:
        """
        Classify temperature optimum into METPO binned range class.

        Uses METPO temperature optimum classes loaded from ontology.

        :param temp_opt: Optimal/growth temperature (Celsius)
        :return: Binned class dict or None
        """
        return self._classify_into_binned_range(temp_opt, "temperature")

    def _classify_temperature_phenotypes(self, temp_min: Optional[float], temp_max: Optional[float]) -> List[dict]:
        """
        Classify temperature phenotypes based on min/max values.

        Uses METPO temperature phenotype classes based on maximum temperature,
        with additional facultative classifications based on minimum.

        :param temp_min: Minimum temperature (Celsius)
        :param temp_max: Maximum temperature (Celsius)
        :return: List of phenotype dicts
        """
        phenotypes = []

        if temp_max is not None:
            # Primary classification based on maximum temperature - use METPO lookups
            phenotype_label = None
            if temp_max >= 80:
                phenotype_label = "hyperthermophilic"
            elif temp_max >= 60:
                phenotype_label = "thermophilic"
            elif temp_max < 20:
                phenotype_label = "psychrophilic"
            else:  # 20 <= temp_max < 60
                phenotype_label = "mesophilic"

            if phenotype_label:
                metpo_class = self.metpo_label_to_class.get(phenotype_label)
                if metpo_class:
                    phenotypes.append(
                        {
                            "curie": metpo_class["curie"],
                            "category": metpo_class["category"],
                            "name": metpo_class["name"],
                            "predicate": "biolink:has_phenotype",
                            "value": temp_max,
                            "unit": "Celsius",
                        }
                    )

        # Additional classification based on minimum temperature
        if temp_min is not None and temp_min < 15:
            metpo_class = self.metpo_label_to_class.get("facultative psychrophilic")
            if metpo_class:
                phenotypes.append(
                    {
                        "curie": metpo_class["curie"],
                        "category": metpo_class["category"],
                        "name": metpo_class["name"],
                        "predicate": "biolink:has_phenotype",
                        "value": temp_min,
                        "unit": "Celsius",
                    }
                )

        return phenotypes

    def _classify_nacl_optimum_bin(self, nacl_opt: Optional[float]) -> Optional[dict]:
        """
        Classify NaCl optimum into METPO binned range class.

        Uses METPO NaCl optimum classes loaded from ontology.

        :param nacl_opt: Optimal/growth salinity (% NaCl)
        :return: Binned class dict or None
        """
        return self._classify_into_binned_range(nacl_opt, "NaCl")

    def _classify_salinity_phenotypes(self, sal_min: Optional[float], sal_max: Optional[float]) -> List[dict]:
        """
        Classify salinity/halophily phenotypes based on min/max NaCl values.

        Uses METPO halophily classes based on maximum salinity tolerance.

        :param sal_min: Minimum salinity (% NaCl)
        :param sal_max: Maximum salinity (% NaCl)
        :return: List of phenotype dicts
        """
        phenotypes = []

        if sal_max is not None:
            # Classification based on maximum salinity tolerance - use METPO lookups
            phenotype_label = None
            if sal_max >= 15:
                phenotype_label = "extremely halophilic"
            elif sal_max >= 3:
                phenotype_label = "moderately halophilic"
            elif sal_max >= 1:
                phenotype_label = "slightly halophilic"
            else:
                phenotype_label = "non halophilic"

            if phenotype_label:
                metpo_class = self.metpo_label_to_class.get(phenotype_label)
                if metpo_class:
                    phenotypes.append(
                        {
                            "curie": metpo_class["curie"],
                            "category": metpo_class["category"],
                            "name": metpo_class["name"],
                            "predicate": "biolink:has_phenotype",
                            "value": sal_max,
                            "unit": "%NaCl(w/v)",
                        }
                    )

        return phenotypes

    def _classify_ph_optimum_bin(self, ph_opt: Optional[float]) -> Optional[dict]:
        """
        Classify pH optimum into METPO binned range class.

        Uses METPO pH optimum classes loaded from ontology.

        :param ph_opt: Optimal/growth pH
        :return: Binned class dict or None
        """
        return self._classify_into_binned_range(ph_opt, "pH")

    def _classify_ph_phenotypes(self, ph_min: Optional[float], ph_max: Optional[float]) -> List[dict]:
        """
        Classify pH preference phenotypes based on min/max pH values.

        Uses METPO pH phenotype classes based on pH range.

        :param ph_min: Minimum pH
        :param ph_max: Maximum pH
        :return: List of phenotype dicts
        """
        phenotypes = []

        if ph_min is not None and ph_max is not None:
            # Classification based on pH range - use METPO lookups
            if ph_max < 6.0:
                # Only grows in acidic conditions
                metpo_class = self.metpo_label_to_class.get("acidophilic")
                if metpo_class:
                    phenotypes.append(
                        {
                            "curie": metpo_class["curie"],
                            "category": metpo_class["category"],
                            "name": metpo_class["name"],
                            "predicate": "biolink:has_phenotype",
                            "value": ph_max,
                            "unit": "pH",
                        }
                    )
                # Check for obligate vs facultative
                if ph_min < 4.0:
                    metpo_class = self.metpo_label_to_class.get("obligately acidophilic")
                    if metpo_class:
                        phenotypes.append(
                            {
                                "curie": metpo_class["curie"],
                                "category": metpo_class["category"],
                                "name": metpo_class["name"],
                                "predicate": "biolink:has_phenotype",
                                "value": ph_min,
                                "unit": "pH",
                            }
                        )
            elif ph_min > 8.5:
                # Only grows in alkaline conditions
                # Use METPO:1003002 (alkaphilic) with synonym "alkaliphilic"
                metpo_class = self.metpo_label_to_class.get("alkaliphilic")
                if not metpo_class:
                    metpo_class = self.metpo_synonym_to_class.get("alkaliphilic")
                if metpo_class:
                    phenotypes.append(
                        {
                            "curie": metpo_class["curie"],
                            "category": metpo_class["category"],
                            "name": metpo_class["name"],
                            "predicate": "biolink:has_phenotype",
                            "value": ph_min,
                            "unit": "pH",
                        }
                    )
            elif ph_min >= 5.5 and ph_max <= 8.5:
                # Grows in neutral range; cite the midpoint of the recorded range
                metpo_class = self.metpo_label_to_class.get("neutrophilic")
                if metpo_class:
                    phenotypes.append(
                        {
                            "curie": metpo_class["curie"],
                            "category": metpo_class["category"],
                            "name": metpo_class["name"],
                            "predicate": "biolink:has_phenotype",
                            "value": (ph_min + ph_max) / 2,
                            "unit": "pH",
                        }
                    )
            # Broad pH tolerance (min < 5.5 and max > 8.5) - skip for now

        return phenotypes

    def _resolve_pigmentation_trait(self, trait_name: str, majority_label: str) -> Optional[dict]:
        """
        Resolve pigmentation/cell color traits using METPO pigmentation classes.

        Handles patterns like:
        - "cell color: yellow pigment" (true/false)

        Uses METPO pigmentation classes (METPO:1003022-1003031).

        :param trait_name: The trait name to resolve
        :param majority_label: The majority boolean value
        :return: dict with METPO pigmentation term or None if no match
        """
        import re

        # Extract boolean value
        has_pigment = "true" in majority_label.lower()

        # Pattern: cell color: yellow pigment
        color_match = re.match(r"^cell\s+color:\s*(\w+)\s+pigment$", trait_name.lower())
        if color_match:
            color = color_match.group(1)

            # Lookup color pigmentation class from METPO by label
            # Labels are like "yellow pigmented", "orange pigmented", etc.
            label_to_search = f"{color} pigmented"
            metpo_class = self.metpo_label_to_class.get(label_to_search.lower())

            if has_pigment and metpo_class:
                return metpo_class
            elif not has_pigment:
                # Negative pigmentation assertion: recognized trait but no
                # METPO term for the negation (METPO:100302x are positive
                # classes only). Mark as deferred so the caller skips this
                # row *without* logging to unmapped_traits.tsv — otherwise
                # "cell color: yellow pigment → false" drowns the unmapped
                # report with ~1.45M rows of expected negatives.
                return {"deferred": True}

        return None

    def _resolve_fermentation_trait(self, trait_name: str, majority_label: str) -> Optional[dict]:
        """
        Resolve fermentation capability traits.

        Handles patterns like:
        - "fermentation: D-glucose" (true/false)
        - "fermentation: lactose" (true/false)

        Uses METPO:2000011 (ferments) or METPO:2000037 (does not ferment).

        :param trait_name: The trait name to resolve
        :param majority_label: The majority boolean value
        :return: dict with fermentation details or None if no match
        """
        if not self.chemical_loader:
            return None

        import re

        # Pattern: fermentation: [substrate]
        match = re.match(r"^fermentation:\s*(.+)$", trait_name.lower())
        if match:
            substrate = match.group(1).strip()

            # Determine predicate based on boolean value using METPO pattern lookup
            can_ferment = "true" in majority_label.lower()
            predicate_data = self.metpo_pattern_to_predicate.get("fermentation")
            if not predicate_data:
                return None
            predicate = predicate_data["positive"] if can_ferment else predicate_data["negative"]

            # Lookup ChEBI ID for substrate
            chebi_id = self.chemical_loader.find_chebi_by_name(substrate)

            if chebi_id:
                canonical_name = self.chemical_loader.get_canonical_name(chebi_id)
                return {
                    "curie": chebi_id,
                    "category": "biolink:ChemicalEntity",
                    "name": canonical_name or substrate,
                    "predicate": predicate,
                }

        return None

    def _resolve_ph_preference_trait(self, trait_name: str, majority_label: str) -> Optional[dict]:
        """
        Resolve pH preference categorical traits.

        Handles patterns like:
        - "pH preference" with value "alkaliphile: (100%)"
        - "pH preference" with value "acidophile: (100%)"

        :param trait_name: The trait name to resolve
        :param majority_label: The categorical value
        :return: dict with pH preference phenotype, {"deferred": True} to skip, or None if no match
        """
        if trait_name.lower() != "ph preference":
            return None

        # Check if majority_label is empty or no robust majority
        if not majority_label or "no robust majority" in majority_label.lower():
            # Cannot determine pH preference without clear majority value - skip without adding to unmapped
            return {"deferred": True}

        # Map pH preference values to METPO classes using lookups
        if "alkaliphile" in majority_label.lower():
            # Use METPO:1003002 (alkaphilic) with synonym "alkaliphilic"
            metpo_class = self.metpo_label_to_class.get("alkaliphilic")
            if not metpo_class:
                metpo_class = self.metpo_synonym_to_class.get("alkaliphilic")
            if metpo_class:
                return {
                    "curie": metpo_class["curie"],
                    "category": metpo_class["category"],
                    "name": metpo_class["name"],
                    "predicate": "biolink:has_phenotype",
                }
        elif "acidophile" in majority_label.lower() or "acidophil" in majority_label.lower():
            # Use METPO lookup for acidophilic
            metpo_class = self.metpo_label_to_class.get("acidophilic")
            if metpo_class:
                return {
                    "curie": metpo_class["curie"],
                    "category": metpo_class["category"],
                    "name": metpo_class["name"],
                    "predicate": "biolink:has_phenotype",
                }
        elif "neutrophile" in majority_label.lower() or "neutrophil" in majority_label.lower():
            # Use METPO lookup for neutrophilic
            metpo_class = self.metpo_label_to_class.get("neutrophilic")
            if metpo_class:
                return {
                    "curie": metpo_class["curie"],
                    "category": metpo_class["category"],
                    "name": metpo_class["name"],
                    "predicate": "biolink:has_phenotype",
                }

        return None

    def _resolve_energy_source(self, trait_name: str) -> Optional[dict]:
        """
        Resolve energy source patterns: energy source: [compound].

        Handles patterns like:
        - "energy source: glucose" -> CHEBI:17234

        :param trait_name: The trait name to resolve
        :return: dict with curie, category, name, predicate or None if no match
        """
        if not self.chemical_loader:
            return None

        import re

        match = re.match(r"^energy source:\s*(.+)$", trait_name.lower())
        if match:
            compound = match.group(1).strip()
            chebi_id = self.chemical_loader.find_chebi_by_name(compound)
            if chebi_id:
                canonical_name = self.chemical_loader.get_canonical_name(chebi_id)

                # Get predicate from METPO lookups
                predicate_data = self.metpo_pattern_to_predicate.get("energy source")
                predicate = predicate_data["positive"] if predicate_data else "biolink:capable_of"

                return {
                    "curie": chebi_id,
                    "category": "biolink:ChemicalEntity",
                    "name": canonical_name or compound,
                    "predicate": predicate,
                }
        return None

    def _resolve_nitrogen_source(self, trait_name: str) -> Optional[dict]:
        """
        Resolve nitrogen source patterns: nitrogen source: [compound].

        Handles patterns like:
        - "nitrogen source: ammonia" -> CHEBI:16134

        :param trait_name: The trait name to resolve
        :return: dict with curie, category, name, predicate or None if no match
        """
        if not self.chemical_loader:
            return None

        import re

        match = re.match(r"^nitrogen source:\s*(.+)$", trait_name.lower())
        if match:
            compound = match.group(1).strip()
            chebi_id = self.chemical_loader.find_chebi_by_name(compound)
            if chebi_id:
                canonical_name = self.chemical_loader.get_canonical_name(chebi_id)

                # Get predicate from METPO lookups
                predicate_data = self.metpo_pattern_to_predicate.get("nitrogen source")
                predicate = predicate_data["positive"] if predicate_data else "biolink:capable_of"

                return {
                    "curie": chebi_id,
                    "category": "biolink:ChemicalEntity",
                    "name": canonical_name or compound,
                    "predicate": predicate,
                }
        return None

    def _resolve_sulfur_source(self, trait_name: str) -> Optional[dict]:
        """
        Resolve sulfur source patterns: sulfur source: [compound].

        Handles patterns like:
        - "sulfur source: sulfate" -> CHEBI:16189

        :param trait_name: The trait name to resolve
        :return: dict with curie, category, name, predicate or None if no match
        """
        if not self.chemical_loader:
            return None

        import re

        match = re.match(r"^sulfur source:\s*(.+)$", trait_name.lower())
        if match:
            compound = match.group(1).strip()
            chebi_id = self.chemical_loader.find_chebi_by_name(compound)
            if chebi_id:
                canonical_name = self.chemical_loader.get_canonical_name(chebi_id)

                # Get predicate from METPO lookups
                predicate_data = self.metpo_pattern_to_predicate.get("sulfur source")
                predicate = predicate_data["positive"] if predicate_data else "biolink:capable_of"

                return {
                    "curie": chebi_id,
                    "category": "biolink:ChemicalEntity",
                    "name": canonical_name or compound,
                    "predicate": predicate,
                }
        return None

    def _resolve_growth_temperature_observation(self, trait_name: str, majority_label: str) -> Optional[dict]:
        """
        Resolve specific growth temperature observations.

        Handles patterns like:
        - "growth: 42 degrees Celsius" (true/false)
        - "growth: 37 degrees celsius" (true/false)

        Uses METPO:2000054 (has growth temperature observation) as predicate.
        Returns a dict marking this as a known pattern with the observation details.

        :param trait_name: The trait name to resolve
        :param majority_label: The majority boolean value (e.g., "true: (92%)")
        :return: dict with observation details or None if no match
        """
        import re

        # Pattern: growth: <number> degrees Celsius/celsius
        match = re.match(r"^growth:\s*(\d+(?:\.\d+)?)\s*degrees?\s*celsius$", trait_name.lower())
        if not match:
            return None

        temp_value = float(match.group(1))
        can_grow = "true" in majority_label.lower()

        # Use METPO observation predicate
        # Note: This is a known pattern but we defer quantitative observation modeling
        # Return marker dict to indicate pattern was recognized
        return {
            "observation_type": "growth_temperature",
            "predicate": "METPO:2000054",  # has growth temperature observation
            "value": temp_value,
            "unit": "Cel",
            "can_grow": can_grow,
            "deferred": True,  # Mark as recognized but not yet modeled
        }

    def _resolve_growth_nacl_observation(self, trait_name: str, majority_label: str) -> Optional[dict]:
        """
        Resolve specific growth NaCl/salinity observations.

        Handles patterns like:
        - "growth: 6.5% NaCl" (true/false)
        - "growth: 10% NaCl" (true/false)
        - "growth: 1% sodium chloride" (true/false)

        Uses METPO:2000508 (has growth NaCl observation) as predicate.
        Returns a dict marking this as a known pattern with the observation details.

        :param trait_name: The trait name to resolve
        :param majority_label: The majority boolean value
        :return: dict with observation details or None if no match
        """
        import re

        # Pattern 1: growth: <number>% NaCl
        match = re.match(r"^growth:\s*(\d+(?:\.\d+)?)\s*%\s*nacl$", trait_name.lower())

        # Pattern 2: growth: <number>% sodium chloride
        if not match:
            match = re.match(r"^growth:\s*(\d+(?:\.\d+)?)\s*%\s*sodium\s+chloride$", trait_name.lower())

        if not match:
            return None

        nacl_percent = float(match.group(1))
        can_grow = "true" in majority_label.lower()

        # Use METPO observation predicate
        # Note: This is a known pattern but we defer quantitative observation modeling
        return {
            "observation_type": "growth_nacl",
            "predicate": "METPO:2000508",  # has growth NaCl observation
            "value": nacl_percent,
            "unit": "%",
            "can_grow": can_grow,
            "deferred": True,  # Mark as recognized but not yet modeled
        }

    def _is_measurement_trait(self, trait_name: str) -> bool:
        """
        Check if trait is a measurement (quantitative value, not ontology class).

        Measurement traits include temperature, pH, salinity, genome size, etc.
        These should be excluded from unmapped_traits.tsv and logged separately.

        :param trait_name: The trait name to check
        :return: True if this is a measurement trait
        """
        return trait_name.lower().strip() in self.MEASUREMENT_TRAITS

    def _create_node_row(
        self,
        node_id: str,
        category: str,
        name: str,
        description: Optional[str] = None,
        xref: Optional[str] = None,
        synonym: Optional[str] = None,
        same_as: Optional[str] = None,
    ) -> List:
        """Create a node row matching node_header."""
        node_row = [None] * len(self.node_header)
        node_row[0] = node_id
        node_row[1] = category
        node_row[2] = name
        node_row[3] = description
        node_row[4] = xref
        node_row[5] = self.knowledge_source
        node_row[6] = synonym
        node_row[7] = same_as
        return node_row

    def _to_biolink_predicate(self, predicate: str) -> str:
        """Map METPO or other predicate to biolink predicate for relation lookup."""
        return to_biolink_predicate(predicate)

    def _get_relation_for_predicate(self, predicate: str) -> str:
        """Return RO relation for a given predicate (preserves produces/capable_of/has_phenotype)."""
        biolink_pred = self._to_biolink_predicate(predicate)
        return PREDICATE_TO_RELATION.get(biolink_pred, HAS_PHENOTYPE)

    def _get_negative_predicate(self, positive_pred_id: str) -> Optional[str]:
        """Return the negative METPO predicate ID for a given positive predicate ID, or None."""
        for pair in self.metpo_pattern_to_predicate.values():
            if pair.get("positive") == positive_pred_id:
                return pair.get("negative")
        return None

    def _apply_majority_label_to_predicate(self, mapping: dict, majority_label: str) -> Optional[str]:
        """
        Return the correct METPO/biolink predicate for a mapping given the majority_label.

        If majority_label is false and a negative predicate exists, returns it.
        If majority_label is false and no negative predicate exists, returns None (caller should skip).
        The explicit 'No robust majority' sentinel has no polarity and returns None.
        Otherwise preserve the existing true/empty and nonempty-label behavior.

        :param mapping: Resolver result dict with 'predicate' key (METPO ID or biolink string)
        :param majority_label: Majority label string from input data
        :return: Predicate string to use, or None to skip this observation
        """
        if majority_label == "No robust majority":
            return None
        pos_pred = mapping["predicate"]
        is_positive = "true" in majority_label.lower() if majority_label else True
        if is_positive:
            return pos_pred
        # Negative case: look up the negative METPO predicate
        neg_pred = self._get_negative_predicate(pos_pred)
        if neg_pred:
            return neg_pred
        return None  # no negative form — caller should skip

    _CATEGORICAL_HEADERS = frozenset(
        {"cell shape", "oxygen preference", "temperature preference", "biosafety level", "ph preference"}
    )
    _CONTINUOUS_HEADERS = frozenset({"gc content", "cell width", "cell length"})

    def _resolve_summary_header(self, summary: dict) -> Optional[dict]:
        """Resolve a header's observed value, never assert the bare categorical class."""
        name = summary.get("name", "").strip().lower()
        if name not in self._CATEGORICAL_HEADERS | self._CONTINUOUS_HEADERS:
            return None
        label = summary.get("majority_label") or ""
        if name in self._CONTINUOUS_HEADERS:
            mapping = self.trait_mapping.get(name)
            # Keep the source unit literally; a percentage of true is undefined for a median.
            match = re.fullmatch(r"Median:\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)(?:\s+(.+))?\s*", label)
            if not mapping or not match:
                return {"deferred": True}
            value = float(match.group(1))
            if not math.isfinite(value):
                return {"deferred": True}
            return {**mapping, "percentage": "", "value": value, "unit": (match.group(2) or "").strip()}

        winner = re.sub(r":\s*\([^()]*%\)\s*$", "", label).strip()
        percentages = summary.get("percentages") or {}
        percentage = percentages.get(winner)
        if not winner or percentage is None or isinstance(percentage, bool):
            return {"deferred": True}
        percentage = float(percentage)
        if not math.isfinite(percentage) or not 0 < percentage <= 100:
            return {"deferred": True}
        # A numeric biosafety value must retain its field context, not match an unrelated synonym.
        keys = [f"{name}: {winner}", f"{name} {winner}"]
        if name == "biosafety level" and re.fullmatch(r"level [1-5]", winner):
            keys.insert(0, f"biosafety {winner}")
        if name != "biosafety level":
            keys.append(winner)
        mapping = None
        for key in keys:
            key = key.lower()
            mapping = (
                self.trait_mapping.get(key)
                or self.metpo_label_to_class.get(key)
                or self.metpo_synonym_to_class.get(key)
            )
            if mapping:
                break
        if mapping is None and name == "ph preference":
            mapping = self._resolve_ph_preference_trait(name, label)
        parent = self.trait_mapping.get(name)
        if not mapping or mapping.get("deferred") or (parent and mapping["curie"] == parent["curie"]):
            return {"deferred": True}
        return {**mapping, "percentage": percentage, "value": "", "unit": ""}

    @staticmethod
    def _write_record_trait_edges(writer, observations: list, question_edges: Optional[dict] = None) -> None:
        """Coalesce synonymous summaries only within one record and equal evidence context."""
        groups = {}
        for row, summary in observations:
            evidence = {
                key: value for key, value in summary.items() if key not in {"name", "majority_label", "percentages"}
            }
            majority = (summary.get("majority_label") or "").split(":", 1)[0].lower()
            polarity = majority if majority in {"true", "false", ""} else "nonboolean"
            key = (tuple(row[:7] + row[8:]), polarity, json.dumps(evidence, sort_keys=True, allow_nan=False))
            entries = groups.setdefault(key, [])
            name = summary["name"]
            # Repeated summaries of the same name are not evidence of a synonym collision.
            for previous, names in entries:
                if name not in names and row[7] != "" and previous[7] != "":
                    previous[7] = max(previous[7], row[7])
                    names.add(name)
                    row = previous
                    break
            else:
                entries.append((row, {name}))
            if question_edges is not None and id(summary) in question_edges:
                # Hold the final row by reference: a later synonym can change its percentage.
                question_edges[id(summary)] = row
        for entries in groups.values():
            for row, _ in entries:
                writer.write_row(row)

    def _emit_record_traits(self, writer, observations, audit, summaries, tax_name, tax_id, record_text):
        """Bind each selected source question, including repeats, to its emitted native row."""
        selected = (
            [(i, s) for i, s in enumerate(summaries) if s.get("name", "").strip().lower() in self.COMPOUND_QUESTIONS]
            if audit is not None
            else []
        )
        # Equal dictionaries can represent different entries in the same source array.
        question_edges = {id(s): None for _, s in selected}
        self._write_record_trait_edges(writer, observations, question_edges or None)
        if not selected:
            return
        record_hash = hashlib.sha256(record_text.encode("utf-8")).hexdigest()
        for index, summary in selected:
            edge = question_edges[id(summary)]
            result = {
                "primary_knowledge_source": self.knowledge_source,
                "tax_name": tax_name,
                "resolved_taxon": tax_id,
                "trimmed_source_record_sha256": record_hash,
                "summary_pointer": f"/summaries/{index}",
                "source_summary": {
                    key: summary[key]
                    for key in ("name", "majority_label", "percentages", "num_observations", "unique_databases")
                    if key in summary
                },
                "emitted_assertion": dict(zip(self.edge_header, edge, strict=True)) if edge is not None else None,
            }
            audit.write(self._compound_question_json(result, record_text, index) + "\n")

    @staticmethod
    def _compound_question_json(result, record_text, index):
        """Keep strict JSON evidence even for an input number beyond the native float range."""
        try:
            return json.dumps(result, ensure_ascii=False, allow_nan=False)
        except ValueError:
            # The normal input reader can accept 1e999, Infinity and NaN.
            # Keep their original tokens without silently converting them to null.
            def source_number(token):
                """Tag only source numbers that cannot be represented by a finite float."""
                value = float(token)
                return value if math.isfinite(value) else {"source_number_token": token}

            source = json.loads(record_text, parse_float=source_number, parse_constant=source_number)["summaries"][
                index
            ]
            result["source_summary"] = {key: source[key] for key in result["source_summary"]}
            if edge := result["emitted_assertion"]:
                for key, value in edge.items():
                    if isinstance(value, float) and not math.isfinite(value):
                        edge[key] = str(value)  # The literal value in the native TSV cell.
            return json.dumps(result, ensure_ascii=False, allow_nan=False)

    @property
    def indeterminate_traits_file(self) -> Path:
        """Return the shared serial/worker diagnostic path, including for GTDB."""
        return self.output_dir / "indeterminate_traits.jsonl"

    def _defer_indeterminate_trait(self, stream: TextIO, summary: dict, tax_name: str, tax_id: str) -> bool:
        """
        Preserve an explicitly indeterminate regular summary without asserting polarity.

        Numeric/measurement handling is separate and unchanged. This diagnostic
        covers summaries reached after taxon admission; it is not an inventory
        of unresolved taxa. Keep the complete typed summary and repeated records,
        without claiming a global line number for temporary worker chunks.
        """
        if summary.get("majority_label") != "No robust majority" or self._is_measurement_trait(
            summary.get("name", "").strip()
        ):
            return False
        payload = json.dumps(
            {
                "reason": "No robust majority",
                "primary_knowledge_source": self.knowledge_source,
                "tax_name": tax_name,
                "resolved_taxon": tax_id,
                "summary": summary,
            },
            ensure_ascii=False,
            allow_nan=False,
        )
        stream.write(payload + "\n")
        return True

    def _calculate_optimal_workers_for_chunking(self) -> int:
        """
        Calculate optimal worker count for chunked processing (single file split into chunks).

        Unlike _calculate_optimal_workers, this doesn't limit by file count.

        :return: Optimal number of workers
        """
        # Check environment variable override first
        if os.environ.get("METATRAITS_WORKERS"):
            try:
                workers = int(os.environ["METATRAITS_WORKERS"])
                print(f"  Using METATRAITS_WORKERS environment variable: {workers} workers")
                return workers
            except ValueError:
                print("  Warning: Invalid METATRAITS_WORKERS value, using auto-detection")

        try:
            import psutil

            cpu_cores = multiprocessing.cpu_count()
            max_cpu_workers = max(1, cpu_cores - 1)

            # Estimate 3GB per worker (OAK adapter ~2GB + overhead)
            available_memory_gb = psutil.virtual_memory().available / (1024**3)
            max_memory_workers = max(1, int(available_memory_gb / 3))

            # For chunking, don't limit by file count (we're splitting 1 file)
            optimal = min(max_cpu_workers, max_memory_workers)

            print("  Resource-aware worker selection (chunked mode):")
            print(f"    CPU cores: {cpu_cores} → max {max_cpu_workers} workers")
            print(f"    Available memory: {available_memory_gb:.1f}GB → max {max_memory_workers} workers")
            print(f"    Selected: {optimal} parallel workers for chunking")

            return optimal

        except ImportError:
            print("  Warning: psutil not installed, using CPU count only")
            cpu_cores = multiprocessing.cpu_count()
            optimal = max(1, cpu_cores - 1)
            print(f"    CPU cores: {cpu_cores} → using {optimal} workers")
            return optimal

    def _calculate_optimal_workers(self, input_files: List[Path]) -> int:
        """
        Calculate optimal number of workers based on system resources.

        :param input_files: List of input files to process
        :return: Optimal number of parallel workers
        """
        # Check environment variable override first
        if os.environ.get("METATRAITS_WORKERS"):
            try:
                workers = int(os.environ["METATRAITS_WORKERS"])
                print(f"  Using METATRAITS_WORKERS environment variable: {workers} workers")
                return workers
            except ValueError:
                print("  Warning: Invalid METATRAITS_WORKERS value, using auto-detection")

        try:
            import psutil

            cpu_cores = multiprocessing.cpu_count()
            max_cpu_workers = max(1, cpu_cores - 1)

            # Estimate 3GB per worker (OAK adapter ~2GB + overhead)
            available_memory_gb = psutil.virtual_memory().available / (1024**3)
            max_memory_workers = max(1, int(available_memory_gb / 3))

            max_file_workers = len(input_files)

            optimal = min(max_cpu_workers, max_memory_workers, max_file_workers)

            print("  Resource-aware worker selection:")
            print(f"    CPU cores: {cpu_cores} → max {max_cpu_workers} workers")
            print(f"    Available memory: {available_memory_gb:.1f}GB → max {max_memory_workers} workers")
            print(f"    Input files: {max_file_workers}")
            print(f"    Selected: {optimal} parallel workers")

            return optimal

        except ImportError:
            print("  Warning: psutil not installed, using CPU count only")
            cpu_cores = multiprocessing.cpu_count()
            optimal = min(max(1, cpu_cores - 1), len(input_files))
            print(f"    CPU cores: {cpu_cores} → using {optimal} workers")
            return optimal

    def _get_shared_init_data(self) -> Dict[str, Any]:
        """
        Get read-only initialization data for workers.

        :return: Dictionary with shared initialization data
        """
        return {
            "transform_class": self.__class__,  # Pass actual class for worker instantiation
            "input_base_dir": str(self.input_base_dir),
            "output_dir": str(self.output_dir),
            "knowledge_source": self.knowledge_source,
            "ncbitaxon_name_to_id": self.ncbitaxon_name_to_id,
            "trait_mapping": self.trait_mapping,
            "microbial_mappings": self.microbial_mappings,
            "metpo_mappings": self.metpo_mappings,
            "metpo_binned_ranges": self.metpo_binned_ranges,
            "metpo_label_to_class": self.metpo_label_to_class,
            "metpo_synonym_to_class": self.metpo_synonym_to_class,
            "metpo_pattern_to_predicate": self.metpo_pattern_to_predicate,
            "special_chemical_mappings": self.special_chemical_mappings,
            # chemical_name_synonyms removed - now in unified file (Phase 2, 2026-04-07)
            "ec_to_go": self.ec_to_go,
            "enzyme_name_to_go": self.enzyme_name_to_go,
            "ncbi_to_gtdb_mappings": self.ncbi_to_gtdb_mappings,
            # Note: chemical_loader not included (too large, reconstruct in worker)
        }

    def _init_from_shared_data(self, shared_data: Dict[str, Any]) -> None:
        """
        Initialize transform instance in worker from shared data.

        :param shared_data: Shared initialization data from main process
        """
        self.input_base_dir = Path(shared_data["input_base_dir"])
        self.output_dir = Path(shared_data["output_dir"])
        self.knowledge_source = shared_data["knowledge_source"]
        self.ncbitaxon_name_to_id = shared_data["ncbitaxon_name_to_id"]
        self.trait_mapping = shared_data["trait_mapping"]
        self.microbial_mappings = shared_data["microbial_mappings"]
        self.metpo_mappings = shared_data["metpo_mappings"]
        self.metpo_binned_ranges = shared_data["metpo_binned_ranges"]
        self.metpo_label_to_class = shared_data["metpo_label_to_class"]
        self.metpo_synonym_to_class = shared_data["metpo_synonym_to_class"]
        self.metpo_pattern_to_predicate = shared_data["metpo_pattern_to_predicate"]
        self.special_chemical_mappings = shared_data["special_chemical_mappings"]
        # chemical_name_synonyms removed - now in unified file (Phase 2, 2026-04-07)
        self.ec_to_go = shared_data["ec_to_go"]
        self.enzyme_name_to_go = shared_data["enzyme_name_to_go"]
        self.ncbi_to_gtdb_mappings = shared_data["ncbi_to_gtdb_mappings"]

        # Reconstruct chemical loader (too large to pickle efficiently)
        try:
            self.chemical_loader = ChemicalMappingLoader()
        except Exception:
            self.chemical_loader = None

        # Worker-local state
        self._ncbi_adapter = None  # Lazy init per worker

        # Reconstruct headers
        self.node_header = [
            ID_COLUMN,
            "category",
            "name",
            "description",
            "xref",
            "provided_by",
            "synonym",
            "deprecated",
            "same_as",
        ]
        self.edge_header = [
            "subject",
            "predicate",
            "object",
            "relation",
            "primary_knowledge_source",
            "knowledge_level",
            "agent_type",
            "has_percentage",
            "value",
            "unit",
        ]

    def _process_single_file(self, input_file: Path, temp_output_dir: Path, show_status: bool = True) -> Dict[str, Any]:
        """
        Process a single JSONL file and write to temporary output files.

        :param input_file: Path to input JSONL file
        :param temp_output_dir: Directory for temporary output files
        :param show_status: Whether to show progress bar
        :return: Dictionary with processing results
        """
        temp_nodes_file = temp_output_dir / f"{input_file.stem}_nodes.tsv"
        temp_edges_file = temp_output_dir / f"{input_file.stem}_edges.tsv"
        temp_indeterminate_file = temp_output_dir / f"{input_file.stem}_indeterminate_traits.jsonl"
        compound_file = temp_output_dir / f"{input_file.stem}_{self.COMPOUND_QUESTION_REPORT}"

        seen_taxon_nodes: Set[str] = set()
        seen_trait_nodes: Set[str] = set()
        unmapped_traits: List[Tuple[str, str, str, int]] = []
        measurement_traits: List[Tuple[str, str, str, int]] = []
        unresolved_taxa: List[str] = []

        # Process file with streaming writers
        with (
            _StreamingRowWriter(temp_nodes_file, self.node_header) as node_writer,
            _StreamingRowWriter(temp_edges_file, self.edge_header) as edge_writer,
            temp_indeterminate_file.open("w", encoding="utf-8") as indeterminate_writer,
            compound_file.open("w", encoding="utf-8") if self.COMPOUND_QUESTIONS else nullcontext() as compound_writer,
        ):

            def emit_taxon_if_needed(taxon_id: str, taxon_name: str) -> None:
                """Declare a subject when an assertion is emitted, including numeric-only taxa."""
                if taxon_id not in seen_taxon_nodes:
                    seen_taxon_nodes.add(taxon_id)
                    node_writer.write_row(self._create_node_row(taxon_id, NCBI_CATEGORY, taxon_name))

            with _open_jsonl(input_file) as f:
                line_iter = tqdm(f, desc=f"  {input_file.name}", leave=False) if show_status else f
                for line in line_iter:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    tax_name = obj.get("tax_name")
                    if not tax_name:
                        continue

                    tax_id = self._search_ncbitaxon_by_label(tax_name)

                    if not tax_id:
                        # Try strain resolution strategy
                        components = self._parse_taxonomic_components(tax_name)
                        genus = components["genus"]
                        species = components["species"]
                        strain_id = components["strain_id"]

                        if genus and strain_id:
                            # CASE 1: Strain-level name (e.g., "Arthrobacter sp. SF27")
                            # Create provisional strain node
                            tax_id = self._create_provisional_strain_node(
                                tax_name, genus, species, strain_id, node_writer
                            )

                            # Link to parent taxon
                            if species:
                                # Try exact species match
                                species_name = f"{genus} {species}"
                                species_id = self._search_ncbitaxon_by_label(species_name)

                                if species_id:
                                    # strain → NCBITaxon:species
                                    parent_id = species_id
                                    relation = INFERRED_SUBCLASS_RELATION
                                else:
                                    # Create provisional species → search genus
                                    parent_id = self._create_provisional_species_node(genus, species, node_writer)
                                    relation = INFERRED_SUBCLASS_RELATION

                                    # Link provisional species → NCBITaxon:genus or higher
                                    genus_id = self._search_ncbitaxon_by_label(genus)
                                    if genus_id:
                                        edge_writer.write_row(
                                            [
                                                parent_id,
                                                SUBCLASS_PREDICATE,
                                                genus_id,
                                                INFERRED_SUBCLASS_RELATION,
                                                self.knowledge_source,
                                                PREDICTION,
                                                AUTOMATED_AGENT,
                                            ]
                                        )
                                    else:
                                        # Search higher ranks
                                        higher_rank = self._search_higher_ranks_in_ncbitaxon(genus)
                                        if higher_rank:
                                            edge_writer.write_row(
                                                [
                                                    parent_id,
                                                    SUBCLASS_PREDICATE,
                                                    higher_rank[0],
                                                    INFERRED_SUBCLASS_RELATION,
                                                    self.knowledge_source,
                                                    PREDICTION,
                                                    AUTOMATED_AGENT,
                                                ]
                                            )
                            else:
                                # Only genus available - search genus
                                genus_id = self._search_ncbitaxon_by_label(genus)
                                if genus_id:
                                    parent_id = genus_id
                                    relation = INFERRED_SUBCLASS_RELATION
                                else:
                                    # Search higher ranks
                                    higher_rank = self._search_higher_ranks_in_ncbitaxon(genus)
                                    if higher_rank:
                                        parent_id = higher_rank[0]
                                        relation = INFERRED_SUBCLASS_RELATION
                                    else:
                                        # Still can't resolve - mark as unresolved
                                        unresolved_taxa.append(tax_name)
                                        continue

                            # Create strain → parent edge
                            edge_writer.write_row(
                                [
                                    tax_id,
                                    SUBCLASS_PREDICATE,
                                    parent_id,
                                    relation,
                                    self.knowledge_source,
                                    PREDICTION,
                                    AUTOMATED_AGENT,
                                ]
                            )

                        elif genus and species:
                            # CASE 2: Valid species name without NCBITaxon match (e.g., "Algoriphagus aquimaris")
                            # Create provisional species
                            tax_id = self._create_provisional_species_node(genus, species, node_writer)

                            # Link to genus or higher rank
                            genus_id = self._search_ncbitaxon_by_label(genus)
                            if genus_id:
                                edge_writer.write_row(
                                    [
                                        tax_id,
                                        SUBCLASS_PREDICATE,
                                        genus_id,
                                        INFERRED_SUBCLASS_RELATION,
                                        self.knowledge_source,
                                        PREDICTION,
                                        AUTOMATED_AGENT,
                                    ]
                                )
                            else:
                                higher_rank = self._search_higher_ranks_in_ncbitaxon(genus)
                                if higher_rank:
                                    edge_writer.write_row(
                                        [
                                            tax_id,
                                            SUBCLASS_PREDICATE,
                                            higher_rank[0],
                                            INFERRED_SUBCLASS_RELATION,
                                            self.knowledge_source,
                                            PREDICTION,
                                            AUTOMATED_AGENT,
                                        ]
                                    )
                                else:
                                    # Can't resolve genus - still mark as unresolved
                                    unresolved_taxa.append(tax_name)
                                    continue
                        else:
                            # CASE 3: Cannot parse - keep as unresolved
                            unresolved_taxa.append(tax_name)
                            continue

                    summaries = obj.get("summaries", [])

                    # First pass: collect quantitative values for phenotype classification
                    quant_data = {
                        "temp_min": None,
                        "temp_max": None,
                        "temp_growth": None,
                        "sal_min": None,
                        "sal_max": None,
                        "sal_growth": None,
                        "ph_min": None,
                        "ph_max": None,
                        "ph_growth": None,
                    }

                    for s in summaries:
                        trait_name = s.get("name", "").strip()
                        if not trait_name:
                            continue
                        majority_label = s.get("majority_label", "")

                        # Extract quantitative values
                        if trait_name == "temperature minimum":
                            quant_data["temp_min"] = self._parse_quantitative_value(majority_label)
                        elif trait_name == "temperature maximum":
                            quant_data["temp_max"] = self._parse_quantitative_value(majority_label)
                        elif trait_name == "temperature growth":
                            quant_data["temp_growth"] = self._parse_quantitative_value(majority_label)
                        elif trait_name == "salinity minimum":
                            quant_data["sal_min"] = self._parse_quantitative_value(majority_label)
                        elif trait_name == "salinity maximum":
                            quant_data["sal_max"] = self._parse_quantitative_value(majority_label)
                        elif trait_name == "salinity growth":
                            quant_data["sal_growth"] = self._parse_quantitative_value(majority_label)
                        elif trait_name == "pH minimum":
                            quant_data["ph_min"] = self._parse_quantitative_value(majority_label)
                        elif trait_name == "pH maximum":
                            quant_data["ph_max"] = self._parse_quantitative_value(majority_label)
                        elif trait_name == "pH growth":
                            quant_data["ph_growth"] = self._parse_quantitative_value(majority_label)

                    # Create binned optimum value edges (not raw quantitative values)
                    # Temperature optimum bin
                    temp_opt_bin = self._classify_temperature_optimum_bin(quant_data["temp_growth"])
                    if temp_opt_bin:
                        emit_taxon_if_needed(tax_id, tax_name)
                        curie = temp_opt_bin["curie"]
                        if curie not in seen_trait_nodes:
                            seen_trait_nodes.add(curie)
                            node_writer.write_row(
                                self._create_node_row(curie, temp_opt_bin["category"], temp_opt_bin["name"])
                            )
                        edge_writer.write_row(
                            [
                                tax_id,
                                temp_opt_bin["predicate"],
                                curie,
                                self._get_relation_for_predicate(temp_opt_bin["predicate"]),
                                self.knowledge_source,
                                OBSERVATION,
                                AUTOMATED_AGENT,
                                100.0,
                                temp_opt_bin["value"],
                                temp_opt_bin["unit"],
                            ]
                        )

                    # NaCl optimum bin
                    nacl_opt_bin = self._classify_nacl_optimum_bin(quant_data["sal_growth"])
                    if nacl_opt_bin:
                        emit_taxon_if_needed(tax_id, tax_name)
                        curie = nacl_opt_bin["curie"]
                        if curie not in seen_trait_nodes:
                            seen_trait_nodes.add(curie)
                            node_writer.write_row(
                                self._create_node_row(curie, nacl_opt_bin["category"], nacl_opt_bin["name"])
                            )
                        edge_writer.write_row(
                            [
                                tax_id,
                                nacl_opt_bin["predicate"],
                                curie,
                                self._get_relation_for_predicate(nacl_opt_bin["predicate"]),
                                self.knowledge_source,
                                OBSERVATION,
                                AUTOMATED_AGENT,
                                100.0,
                                nacl_opt_bin["value"],
                                nacl_opt_bin["unit"],
                            ]
                        )

                    # pH optimum bin
                    ph_opt_bin = self._classify_ph_optimum_bin(quant_data["ph_growth"])
                    if ph_opt_bin:
                        emit_taxon_if_needed(tax_id, tax_name)
                        curie = ph_opt_bin["curie"]
                        if curie not in seen_trait_nodes:
                            seen_trait_nodes.add(curie)
                            node_writer.write_row(
                                self._create_node_row(curie, ph_opt_bin["category"], ph_opt_bin["name"])
                            )
                        edge_writer.write_row(
                            [
                                tax_id,
                                ph_opt_bin["predicate"],
                                curie,
                                self._get_relation_for_predicate(ph_opt_bin["predicate"]),
                                self.knowledge_source,
                                OBSERVATION,
                                AUTOMATED_AGENT,
                                100.0,
                                ph_opt_bin["value"],
                                ph_opt_bin["unit"],
                            ]
                        )

                    # Classify and create phenotype edges
                    temp_phenotypes = self._classify_temperature_phenotypes(
                        quant_data["temp_min"], quant_data["temp_max"]
                    )
                    for phenotype in temp_phenotypes:
                        emit_taxon_if_needed(tax_id, tax_name)
                        curie = phenotype["curie"]
                        if curie not in seen_trait_nodes:
                            seen_trait_nodes.add(curie)
                            node_writer.write_row(
                                self._create_node_row(curie, phenotype["category"], phenotype["name"])
                            )
                        edge_writer.write_row(
                            [
                                tax_id,
                                phenotype["predicate"],
                                curie,
                                self._get_relation_for_predicate(phenotype["predicate"]),
                                self.knowledge_source,
                                OBSERVATION,
                                AUTOMATED_AGENT,
                                100.0,
                                phenotype.get("value", ""),
                                phenotype.get("unit", ""),
                            ]
                        )

                    sal_phenotypes = self._classify_salinity_phenotypes(quant_data["sal_min"], quant_data["sal_max"])
                    for phenotype in sal_phenotypes:
                        emit_taxon_if_needed(tax_id, tax_name)
                        curie = phenotype["curie"]
                        if curie not in seen_trait_nodes:
                            seen_trait_nodes.add(curie)
                            node_writer.write_row(
                                self._create_node_row(curie, phenotype["category"], phenotype["name"])
                            )
                        edge_writer.write_row(
                            [
                                tax_id,
                                phenotype["predicate"],
                                curie,
                                self._get_relation_for_predicate(phenotype["predicate"]),
                                self.knowledge_source,
                                OBSERVATION,
                                AUTOMATED_AGENT,
                                100.0,
                                phenotype.get("value", ""),
                                phenotype.get("unit", ""),
                            ]
                        )

                    ph_phenotypes = self._classify_ph_phenotypes(quant_data["ph_min"], quant_data["ph_max"])
                    for phenotype in ph_phenotypes:
                        emit_taxon_if_needed(tax_id, tax_name)
                        curie = phenotype["curie"]
                        if curie not in seen_trait_nodes:
                            seen_trait_nodes.add(curie)
                            node_writer.write_row(
                                self._create_node_row(curie, phenotype["category"], phenotype["name"])
                            )
                        edge_writer.write_row(
                            [
                                tax_id,
                                phenotype["predicate"],
                                curie,
                                self._get_relation_for_predicate(phenotype["predicate"]),
                                self.knowledge_source,
                                OBSERVATION,
                                AUTOMATED_AGENT,
                                100.0,
                                phenotype.get("value", ""),
                                phenotype.get("unit", ""),
                            ]
                        )

                    # Second pass: process regular traits
                    record_trait_edges = []
                    for s in summaries:
                        trait_name = s.get("name", "").strip()
                        if not trait_name:
                            continue

                        # Skip quantitative traits (already processed)
                        if trait_name in [
                            "temperature minimum",
                            "temperature maximum",
                            "temperature growth",
                            "salinity minimum",
                            "salinity maximum",
                            "salinity growth",
                            "pH minimum",
                            "pH maximum",
                            "pH growth",
                        ]:
                            continue

                        if self._defer_indeterminate_trait(indeterminate_writer, s, tax_name, tax_id):
                            continue
                        majority_label = s.get("majority_label", "")
                        percentages = s.get("percentages", {}) or {}
                        # Preserve 0.0 as float (avoid 'or 0' which coerces to int)
                        pct_true = float(percentages.get("true") if percentages.get("true") is not None else 0)

                        # Lookup order (METPO-first priority):
                        # Tier 1: METPO ontology mappings (HIGHEST PRIORITY - authoritative source)
                        # Tier 2: Curated external ontology mappings (ChEBI, GO, EC only)
                        # Tier 3: Pattern-based resolvers (chemical, metabolic, growth, trophic, enzyme, phenotype)

                        header_mapping = self._resolve_summary_header(s)
                        value, unit = "", ""
                        if header_mapping is not None:
                            if header_mapping.get("deferred"):
                                continue
                            pct_true = header_mapping["percentage"]
                            value, unit = header_mapping["value"], header_mapping["unit"]
                            mapping = header_mapping
                        else:
                            mapping = self.trait_mapping.get(trait_name) or self.trait_mapping.get(trait_name.lower())
                        if mapping:
                            resolved_pred = (
                                mapping["predicate"]
                                if header_mapping is not None
                                else self._apply_majority_label_to_predicate(mapping, majority_label)
                            )
                            if resolved_pred is None:
                                continue
                            curie = mapping["curie"]
                            category = mapping["category"]
                            pred = resolved_pred
                            label = mapping["name"]
                        else:
                            # Tier 2: Manual mappings (external ontologies + METPO terms not in synonyms)
                            micro_mapping = self._reviewed_manual_mapping(trait_name)
                            if micro_mapping:
                                # Manual mapping (ChEBI, GO, EC, or METPO term not in METPO synonyms)
                                resolved_pred = self._apply_majority_label_to_predicate(
                                    {"predicate": micro_mapping["biolink_predicate"]}, majority_label
                                )
                                if resolved_pred is None:
                                    continue
                                curie = micro_mapping["object_id"]
                                category = micro_mapping["object_category"]
                                pred = resolved_pred
                                label = micro_mapping["object_label"]
                            elif temp_obs := self._resolve_growth_temperature_observation(trait_name, majority_label):
                                # Tier 3.0a: Growth temperature observations (growth: 42 degrees Celsius)
                                # Known pattern but deferred - skip without adding to unmapped
                                if temp_obs.get("deferred"):
                                    continue
                                # If not deferred (future implementation), create edge
                                curie = f"kgmicrobe.observation:{tax_id}_{trait_name}"
                                category = "biolink:Attribute"
                                pred = "biolink:has_attribute"
                                label = f"Growth at {temp_obs['value']} {temp_obs['unit']}"
                            elif nacl_obs := self._resolve_growth_nacl_observation(trait_name, majority_label):
                                # Tier 3.0b: Growth NaCl observations (growth: 6.5% NaCl)
                                # Known pattern but deferred - skip without adding to unmapped
                                if nacl_obs.get("deferred"):
                                    continue
                                # If not deferred (future implementation), create edge
                                curie = f"kgmicrobe.observation:{tax_id}_{trait_name}"
                                category = "biolink:Attribute"
                                pred = "biolink:has_attribute"
                                label = f"Growth at {nacl_obs['value']}{nacl_obs['unit']} NaCl"
                            elif pigmentation := self._resolve_pigmentation_trait(trait_name, majority_label):
                                # Tier 3.0c: Pigmentation (cell color: yellow pigment)
                                # Deferred = recognized but negative (no METPO
                                # negation class); skip without logging unmapped.
                                if pigmentation.get("deferred"):
                                    continue
                                curie = pigmentation["curie"]
                                category = pigmentation["category"]
                                pred = pigmentation["predicate"]
                                label = pigmentation["name"]
                            elif fermentation := self._resolve_fermentation_trait(trait_name, majority_label):
                                # Tier 3.0d: Fermentation (fermentation: D-glucose)
                                curie = fermentation["curie"]
                                category = fermentation["category"]
                                pred = fermentation["predicate"]
                                label = fermentation["name"]
                            elif ph_pref := self._resolve_ph_preference_trait(trait_name, majority_label):
                                # Tier 3.0e: pH preference (pH preference: alkaliphile)
                                # Known pattern but skip if no robust majority
                                if ph_pref.get("deferred"):
                                    continue
                                curie = ph_pref["curie"]
                                category = ph_pref["category"]
                                pred = ph_pref["predicate"]
                                label = ph_pref["name"]
                            elif chemical_mapping := self._resolve_chemical_trait(trait_name):
                                # Tier 3.1: Chemical resolver (produces, ferments, carbon source, etc.)
                                resolved_pred = self._apply_majority_label_to_predicate(
                                    chemical_mapping, majority_label
                                )
                                if resolved_pred is None:
                                    continue
                                curie = chemical_mapping["curie"]
                                category = chemical_mapping["category"]
                                pred = resolved_pred
                                label = chemical_mapping["name"]
                            elif metabolic_mapping := self._resolve_metabolic_trait(trait_name):
                                # Tier 3.2: Metabolic processes (electron acceptors, respiration, oxidation, reduction)
                                resolved_pred = self._apply_majority_label_to_predicate(
                                    metabolic_mapping, majority_label
                                )
                                if resolved_pred is None:
                                    continue
                                curie = metabolic_mapping["curie"]
                                category = metabolic_mapping["category"]
                                pred = resolved_pred
                                label = metabolic_mapping["name"]
                            elif growth_mapping := self._resolve_growth_substrate(trait_name):
                                # Tier 3.3: Growth substrates (growth: X, builds acid from: X)
                                resolved_pred = self._apply_majority_label_to_predicate(growth_mapping, majority_label)
                                if resolved_pred is None:
                                    continue
                                curie = growth_mapping["curie"]
                                category = growth_mapping["category"]
                                pred = resolved_pred
                                label = growth_mapping["name"]
                            elif trophic_mapping := self._resolve_trophic_mode(trait_name):
                                # Tier 3.4: Trophic modes (phototrophy, chemoheterotrophy, aerobic/anaerobic)
                                resolved_pred = self._apply_majority_label_to_predicate(trophic_mapping, majority_label)
                                if resolved_pred is None:
                                    continue
                                curie = trophic_mapping["curie"]
                                category = trophic_mapping["category"]
                                pred = resolved_pred
                                label = trophic_mapping["name"]
                            elif enzyme_mapping := self._resolve_enzyme_activity(trait_name):
                                # Tier 3.5: Enzyme activities with EC numbers or GO mappings
                                resolved_pred = self._apply_majority_label_to_predicate(enzyme_mapping, majority_label)
                                if resolved_pred is None:
                                    continue
                                curie = enzyme_mapping["curie"]
                                category = enzyme_mapping["category"]
                                pred = resolved_pred
                                label = enzyme_mapping["name"]
                            elif required_mapping := self._resolve_required_for_growth(trait_name):
                                # Tier 3.55: Required for growth (required for growth: biotin)
                                resolved_pred = self._apply_majority_label_to_predicate(
                                    required_mapping, majority_label
                                )
                                if resolved_pred is None:
                                    continue
                                curie = required_mapping["curie"]
                                category = required_mapping["category"]
                                pred = resolved_pred
                                label = required_mapping["name"]
                            elif phenotype_mapping := self._resolve_phenotype_trait(trait_name):
                                # Tier 3.6: Simple phenotypes (aerotolerant, facultative, acidophilic)
                                resolved_pred = self._apply_majority_label_to_predicate(
                                    phenotype_mapping, majority_label
                                )
                                if resolved_pred is None:
                                    continue
                                curie = phenotype_mapping["curie"]
                                category = phenotype_mapping["category"]
                                pred = resolved_pred
                                label = phenotype_mapping["name"]
                            elif energy_mapping := self._resolve_energy_source(trait_name):
                                # Tier 3.7: Energy sources (energy source: glucose)
                                resolved_pred = self._apply_majority_label_to_predicate(energy_mapping, majority_label)
                                if resolved_pred is None:
                                    continue
                                curie = energy_mapping["curie"]
                                category = energy_mapping["category"]
                                pred = resolved_pred
                                label = energy_mapping["name"]
                            elif nitrogen_mapping := self._resolve_nitrogen_source(trait_name):
                                # Tier 3.8: Nitrogen sources (nitrogen source: ammonia)
                                resolved_pred = self._apply_majority_label_to_predicate(
                                    nitrogen_mapping, majority_label
                                )
                                if resolved_pred is None:
                                    continue
                                curie = nitrogen_mapping["curie"]
                                category = nitrogen_mapping["category"]
                                pred = resolved_pred
                                label = nitrogen_mapping["name"]
                            elif sulfur_mapping := self._resolve_sulfur_source(trait_name):
                                # Tier 3.9: Sulfur sources (sulfur source: sulfate)
                                resolved_pred = self._apply_majority_label_to_predicate(sulfur_mapping, majority_label)
                                if resolved_pred is None:
                                    continue
                                curie = sulfur_mapping["curie"]
                                category = sulfur_mapping["category"]
                                pred = resolved_pred
                                label = sulfur_mapping["name"]
                            else:
                                # No mapping found - check if measurement trait or unmapped
                                if self._is_measurement_trait(trait_name):
                                    # Measurement trait - log separately
                                    measurement_traits.append(
                                        (
                                            trait_name,
                                            tax_name,
                                            majority_label,
                                            s.get("num_observations", 0),
                                        )
                                    )
                                else:
                                    # Unmapped trait (not a measurement)
                                    unmapped_traits.append(
                                        (
                                            trait_name,
                                            tax_name,
                                            majority_label,
                                            s.get("num_observations", 0),
                                        )
                                    )
                                continue

                        if (
                            pred in {HAS_PHENOTYPE_PREDICATE, CAPABLE_OF_PREDICATE, HAS_ATTRIBUTE_PREDICATE}
                            and pct_true == 0
                            and value == ""
                        ):
                            # No positive assertion is supported by zero positive observations.
                            continue

                        emit_taxon_if_needed(tax_id, tax_name)

                        if curie not in seen_trait_nodes:
                            seen_trait_nodes.add(curie)
                            trait_enrich = (
                                self.chemical_loader.get_node_enrichment(curie)
                                if self.chemical_loader is not None
                                else {"xref": "", "synonym": ""}
                            )
                            node_writer.write_row(
                                self._create_node_row(
                                    curie,
                                    category,
                                    label,
                                    xref=trait_enrich["xref"] or None,
                                    synonym=trait_enrich["synonym"] or None,
                                )
                            )

                        relation = self._get_relation_for_predicate(pred)
                        record_trait_edges.append(
                            (
                                [
                                    tax_id,
                                    pred,
                                    curie,
                                    relation,
                                    self.knowledge_source,
                                    OBSERVATION,
                                    AUTOMATED_AGENT,
                                    pct_true,
                                    value,
                                    unit,
                                ],
                                s,
                            )
                        )
                    self._emit_record_traits(
                        edge_writer, record_trait_edges, compound_writer, summaries, tax_name, tax_id, line
                    )

        return {
            "nodes_file": temp_nodes_file,
            "edges_file": temp_edges_file,
            "indeterminate_traits_file": temp_indeterminate_file,
            "compound_questions_file": compound_file if self.COMPOUND_QUESTIONS else None,
            "unmapped_traits": unmapped_traits,
            "measurement_traits": measurement_traits,
            "unresolved_taxa": unresolved_taxa,
        }

    def _merge_worker_outputs(self, results: List[Dict[str, Any]], temp_dir: Path) -> None:
        """
        Merge temporary output files from parallel workers using chunked processing.

        Uses chunked reading and writing to keep peak memory bounded even for
        large outputs. Deduplication is done in a final pass.

        :param results: List of result dictionaries from workers
        :param temp_dir: Temporary directory containing worker output files
        """
        print("  Merging worker outputs...")

        # Process nodes: concatenate with chunked reading, then deduplicate
        print("    Concatenating node files...")
        first_file = True
        for result in results:
            # Read in chunks to reduce peak memory
            for chunk in pd.read_csv(result["nodes_file"], sep="\t", dtype=str, chunksize=50000):
                chunk.to_csv(
                    self.output_node_file,
                    sep="\t",
                    index=False,
                    mode="w" if first_file else "a",
                    header=first_file,
                )
                first_file = False

        # Deduplicate nodes in chunks
        print("    Deduplicating nodes...")
        temp_dedup = temp_dir / "nodes_dedup.tsv"
        seen_ids = set()
        first_chunk = True
        for chunk in pd.read_csv(self.output_node_file, sep="\t", dtype=str, chunksize=50000):
            # Filter out duplicates within and across chunks
            chunk = chunk[~chunk[ID_COLUMN].isin(seen_ids)]
            chunk = chunk.drop_duplicates(subset=[ID_COLUMN])
            seen_ids.update(chunk[ID_COLUMN])

            chunk.to_csv(temp_dedup, sep="\t", index=False, mode="w" if first_chunk else "a", header=first_chunk)
            first_chunk = False

        # Replace with deduplicated file and sort
        temp_dedup.replace(self.output_node_file)
        print("    Sorting nodes...")
        nodes_df = pd.read_csv(self.output_node_file, sep="\t", dtype=str)
        nodes_df = nodes_df.sort_values(by=ID_COLUMN)
        nodes_df.to_csv(self.output_node_file, sep="\t", index=False)

        # Process edges: concatenate with chunked reading, then deduplicate
        print("    Concatenating edge files...")
        first_file = True
        for result in results:
            for chunk in pd.read_csv(result["edges_file"], sep="\t", dtype=str, chunksize=50000):
                chunk.to_csv(
                    self.output_edge_file,
                    sep="\t",
                    index=False,
                    mode="w" if first_file else "a",
                    header=first_file,
                )
                first_file = False

        # Deduplicate edges in chunks
        print("    Deduplicating edges...")
        temp_dedup_edges = temp_dir / "edges_dedup.tsv"
        seen_edges = set()
        first_chunk = True
        for chunk in pd.read_csv(self.output_edge_file, sep="\t", dtype=str, chunksize=50000):
            # The seen set covers earlier chunks, not repeats inside this one.
            chunk = chunk.drop_duplicates()
            # Create tuple key for each edge row
            chunk_tuples = chunk.apply(tuple, axis=1)
            mask = ~chunk_tuples.isin(seen_edges)
            chunk = chunk[mask]
            seen_edges.update(chunk_tuples[mask])

            chunk.to_csv(temp_dedup_edges, sep="\t", index=False, mode="w" if first_chunk else "a", header=first_chunk)
            first_chunk = False

        # Replace with deduplicated file
        temp_dedup_edges.replace(self.output_edge_file)

        # Merge unmapped traits, measurement traits, and unresolved taxa lists
        all_unmapped = []
        all_measurements = []
        all_unresolved = set()
        for result in results:
            all_unmapped.extend(result["unmapped_traits"])
            all_measurements.extend(result["measurement_traits"])
            all_unresolved.update(result["unresolved_taxa"])

        # Write unmapped traits
        with open(self.unmapped_traits_file, "w", newline="") as uf:
            uw = tsv_writer(uf)
            uw.writerow(["trait_name", "tax_name", "majority_label", "num_observations"])
            uw.writerows(all_unmapped)

        # Write measurement traits
        with open(self.measurement_traits_file, "w", newline="") as mf:
            mw = tsv_writer(mf)
            mw.writerow(["trait_name", "tax_name", "majority_label", "num_observations"])
            mw.writerows(all_measurements)

        # Write unresolved taxa
        with open(self.unresolved_taxa_file, "w", newline="") as rf:
            rw = tsv_writer(rf)
            rw.writerow(["tax_name"])
            for t in sorted(all_unresolved):
                rw.writerow([t])

        # Stream diagnostics exactly once, retaining identical source summaries.
        with self.indeterminate_traits_file.open("wb") as output:
            for result in results:
                with result["indeterminate_traits_file"].open("rb") as source:
                    shutil.copyfileobj(source, output)

        if self.COMPOUND_QUESTIONS:
            with (self.output_dir / self.COMPOUND_QUESTION_REPORT).open("wb") as output:
                for result in results:
                    with result["compound_questions_file"].open("rb") as source:
                        shutil.copyfileobj(source, output)

        # Cleanup temp files
        shutil.rmtree(temp_dir)
        print("  Merge complete.")

    def _split_file_into_chunks(self, input_file: Path, num_chunks: int, temp_dir: Path) -> List[Path]:
        """
        Split a single JSONL file into multiple chunk files for parallel processing.

        :param input_file: Input JSONL file to split
        :param num_chunks: Number of chunks to create
        :param temp_dir: Directory to write chunk files
        :return: List of chunk file paths
        """
        # Count total items first
        print(f"  Counting items in {input_file.name}...")
        with _open_jsonl(input_file) as f:
            total_items = sum(1 for line in f if line.strip())

        chunk_size = (total_items + num_chunks - 1) // num_chunks  # Ceiling division
        print(f"  Splitting {total_items} items into {num_chunks} chunks (~{chunk_size} items each)...")

        # Create chunk files
        chunk_files = []
        chunk_dir = temp_dir / "chunks"
        chunk_dir.mkdir(exist_ok=True, parents=True)

        current_chunk = 0
        items_in_chunk = 0
        chunk_file = None
        chunk_handle = None

        try:
            with _open_jsonl(input_file) as f:
                for line in tqdm(f, total=total_items, desc="  Creating chunks"):
                    line = line.strip()
                    if not line:
                        continue

                    # Start new chunk if needed
                    if items_in_chunk == 0:
                        if chunk_handle:
                            chunk_handle.close()
                        chunk_file = chunk_dir / f"chunk_{current_chunk:04d}.jsonl"
                        chunk_files.append(chunk_file)
                        chunk_handle = open(chunk_file, "w")

                    # Write to current chunk
                    chunk_handle.write(line + "\n")
                    items_in_chunk += 1

                    # Move to next chunk if full
                    if items_in_chunk >= chunk_size:
                        items_in_chunk = 0
                        current_chunk += 1

            if chunk_handle:
                chunk_handle.close()

        except Exception:
            if chunk_handle:
                chunk_handle.close()
            raise

        print(f"  Created {len(chunk_files)} chunk files")
        return chunk_files

    def _run_parallel_chunked(
        self, input_file: Path, show_status: bool = True, num_workers: Optional[int] = None
    ) -> None:
        """
        Process a single file in parallel by splitting into chunks.

        :param input_file: Input file to process
        :param show_status: Whether to show progress bars
        :param num_workers: Number of workers (None = auto-detect)
        """
        if num_workers is None:
            # For chunked processing, don't limit by file count (we're splitting 1 file)
            # Pass a dummy list to avoid file count limitation
            num_workers = self._calculate_optimal_workers_for_chunking()

        # Setup: create temp output directory
        temp_dir = self.output_dir / "temp"
        temp_dir.mkdir(exist_ok=True, parents=True)

        # Split file into chunks
        chunk_files = self._split_file_into_chunks(input_file, num_workers, temp_dir)

        # Process chunks using existing parallel infrastructure
        self._run_parallel(chunk_files, show_status, num_workers)

        # Cleanup chunk files
        chunk_dir = temp_dir / "chunks"
        if chunk_dir.exists():
            shutil.rmtree(chunk_dir)

    def _run_parallel(
        self, input_files: List[Path], show_status: bool = True, num_workers: Optional[int] = None
    ) -> None:
        """
        Process files in parallel using multiprocessing.

        :param input_files: List of input files to process
        :param show_status: Whether to show progress bars
        :param num_workers: Number of workers (None = auto-detect)
        """
        if num_workers is None:
            num_workers = self._calculate_optimal_workers(input_files)

        # Setup: create temp output directory
        temp_dir = self.output_dir / "temp"
        temp_dir.mkdir(exist_ok=True, parents=True)

        # Prepare worker arguments
        shared_init = self._get_shared_init_data()
        worker_args = [(f, temp_dir, shared_init, show_status) for f in input_files]

        # A single worker stays in-process. This keeps unit tests hermetic,
        # avoids needless process startup, and preserves injected adapters.
        if num_workers == 1:
            print(f"  Processing {len(input_files)} files with 1 in-process worker...")
            results = [_process_file_worker(args) for args in worker_args]
        else:
            print(f"  Processing {len(input_files)} files with {num_workers} parallel workers...")
            with multiprocessing.Pool(num_workers) as pool:
                if show_status:
                    results = list(
                        tqdm(
                            pool.imap(_process_file_worker, worker_args),
                            total=len(input_files),
                            desc="Processing files in parallel",
                        )
                    )
                else:
                    results = pool.map(_process_file_worker, worker_args)

        # Merge results
        self._merge_worker_outputs(results, temp_dir)

    def _run_sequential(self, input_files: List[Path], show_status: bool = True) -> None:
        """
        Process files sequentially (original implementation).

        :param input_files: List of input files to process
        :param show_status: Whether to show progress bars
        """
        seen_taxon_nodes: Set[str] = set()
        seen_trait_nodes: Set[str] = set()
        unmapped_traits: List[Tuple[str, str, str, int]] = []
        measurement_traits: List[Tuple[str, str, str, int]] = []
        unresolved_taxa: List[str] = []

        # Create output directory
        Path.mkdir(self.output_dir, exist_ok=True, parents=True)

        # Use streaming writers to avoid memory accumulation
        with (
            _StreamingRowWriter(self.output_node_file, self.node_header) as node_writer,
            _StreamingRowWriter(self.output_edge_file, self.edge_header) as edge_writer,
            self.indeterminate_traits_file.open("w", encoding="utf-8") as indeterminate_writer,
            (
                (self.output_dir / self.COMPOUND_QUESTION_REPORT).open("w", encoding="utf-8")
                if self.COMPOUND_QUESTIONS
                else nullcontext()
            ) as compound_writer,
        ):
            iterable = tqdm(input_files, desc="Processing files") if show_status else input_files

            for input_path in iterable:
                with _open_jsonl(input_path) as f:
                    line_iter = tqdm(f, desc=f"  {input_path.name}", leave=False) if show_status else f
                    for line in line_iter:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue

                        tax_name = obj.get("tax_name")
                        if not tax_name:
                            continue

                        tax_id = self._search_ncbitaxon_by_label(tax_name)

                        if not tax_id:
                            # Try strain resolution strategy
                            components = self._parse_taxonomic_components(tax_name)
                            genus = components["genus"]
                            species = components["species"]
                            strain_id = components["strain_id"]

                            if genus and strain_id:
                                # CASE 1: Strain-level name (e.g., "Arthrobacter sp. SF27")
                                # Create provisional strain node
                                tax_id = self._create_provisional_strain_node(
                                    tax_name, genus, species, strain_id, node_writer
                                )

                                # Link to parent taxon
                                if species:
                                    # Try exact species match
                                    species_name = f"{genus} {species}"
                                    species_id = self._search_ncbitaxon_by_label(species_name)

                                    if species_id:
                                        # strain → NCBITaxon:species
                                        parent_id = species_id
                                        relation = INFERRED_SUBCLASS_RELATION
                                    else:
                                        # Create provisional species → search genus
                                        parent_id = self._create_provisional_species_node(genus, species, node_writer)
                                        relation = INFERRED_SUBCLASS_RELATION

                                        # Link provisional species → NCBITaxon:genus or higher
                                        genus_id = self._search_ncbitaxon_by_label(genus)
                                        if genus_id:
                                            edge_writer.write_row(
                                                [
                                                    parent_id,
                                                    SUBCLASS_PREDICATE,
                                                    genus_id,
                                                    INFERRED_SUBCLASS_RELATION,
                                                    self.knowledge_source,
                                                    PREDICTION,
                                                    AUTOMATED_AGENT,
                                                ]
                                            )
                                        else:
                                            # Search higher ranks
                                            higher_rank = self._search_higher_ranks_in_ncbitaxon(genus)
                                            if higher_rank:
                                                edge_writer.write_row(
                                                    [
                                                        parent_id,
                                                        SUBCLASS_PREDICATE,
                                                        higher_rank[0],
                                                        INFERRED_SUBCLASS_RELATION,
                                                        self.knowledge_source,
                                                        PREDICTION,
                                                        AUTOMATED_AGENT,
                                                    ]
                                                )
                                else:
                                    # Only genus available - search genus
                                    genus_id = self._search_ncbitaxon_by_label(genus)
                                    if genus_id:
                                        parent_id = genus_id
                                        relation = INFERRED_SUBCLASS_RELATION
                                    else:
                                        # Search higher ranks
                                        higher_rank = self._search_higher_ranks_in_ncbitaxon(genus)
                                        if higher_rank:
                                            parent_id = higher_rank[0]
                                            relation = INFERRED_SUBCLASS_RELATION
                                        else:
                                            # Still can't resolve - mark as unresolved
                                            unresolved_taxa.append(tax_name)
                                            continue

                                # Create strain → parent edge
                                edge_writer.write_row(
                                    [
                                        tax_id,
                                        SUBCLASS_PREDICATE,
                                        parent_id,
                                        relation,
                                        self.knowledge_source,
                                        PREDICTION,
                                        AUTOMATED_AGENT,
                                    ]
                                )

                            elif genus and species:
                                # CASE 2: Valid species name without NCBITaxon match (e.g., "Algoriphagus aquimaris")
                                # Create provisional species
                                tax_id = self._create_provisional_species_node(genus, species, node_writer)

                                # Link to genus or higher rank
                                genus_id = self._search_ncbitaxon_by_label(genus)
                                if genus_id:
                                    edge_writer.write_row(
                                        [
                                            tax_id,
                                            SUBCLASS_PREDICATE,
                                            genus_id,
                                            INFERRED_SUBCLASS_RELATION,
                                            self.knowledge_source,
                                            PREDICTION,
                                            AUTOMATED_AGENT,
                                        ]
                                    )
                                else:
                                    higher_rank = self._search_higher_ranks_in_ncbitaxon(genus)
                                    if higher_rank:
                                        edge_writer.write_row(
                                            [
                                                tax_id,
                                                SUBCLASS_PREDICATE,
                                                higher_rank[0],
                                                INFERRED_SUBCLASS_RELATION,
                                                self.knowledge_source,
                                                PREDICTION,
                                                AUTOMATED_AGENT,
                                            ]
                                        )
                                    else:
                                        # Can't resolve genus - still mark as unresolved
                                        unresolved_taxa.append(tax_name)
                                        continue
                            else:
                                # CASE 3: Cannot parse - keep as unresolved
                                unresolved_taxa.append(tax_name)
                                continue

                        summaries = obj.get("summaries", [])
                        record_trait_edges = []
                        for s in summaries:
                            trait_name = s.get("name", "").strip()
                            if not trait_name:
                                continue

                            if self._defer_indeterminate_trait(indeterminate_writer, s, tax_name, tax_id):
                                continue
                            majority_label = s.get("majority_label", "")
                            percentages = s.get("percentages", {}) or {}
                            # Preserve 0.0 as float (avoid 'or 0' which coerces to int)
                            pct_true = float(percentages.get("true") if percentages.get("true") is not None else 0)

                            # Lookup order (METPO-first priority):
                            header_mapping = self._resolve_summary_header(s)
                            value, unit = "", ""
                            if header_mapping is not None:
                                if header_mapping.get("deferred"):
                                    continue
                                pct_true = header_mapping["percentage"]
                                value, unit = header_mapping["value"], header_mapping["unit"]
                                mapping = header_mapping
                            else:
                                mapping = self.trait_mapping.get(trait_name) or self.trait_mapping.get(
                                    trait_name.lower()
                                )
                            if mapping:
                                resolved_pred = (
                                    mapping["predicate"]
                                    if header_mapping is not None
                                    else self._apply_majority_label_to_predicate(mapping, majority_label)
                                )
                                if resolved_pred is None:
                                    continue
                                curie = mapping["curie"]
                                category = mapping["category"]
                                pred = resolved_pred
                                label = mapping["name"]
                            else:
                                # Tier 2: Manual mappings (external ontologies + METPO terms not in synonyms)
                                micro_mapping = self._reviewed_manual_mapping(trait_name)
                                if micro_mapping:
                                    # Manual mapping (ChEBI, GO, EC, or METPO term not in METPO synonyms)
                                    resolved_pred = self._apply_majority_label_to_predicate(
                                        {"predicate": micro_mapping["biolink_predicate"]}, majority_label
                                    )
                                    if resolved_pred is None:
                                        continue
                                    curie = micro_mapping["object_id"]
                                    category = micro_mapping["object_category"]
                                    pred = resolved_pred
                                    label = micro_mapping["object_label"]
                                elif pigmentation := self._resolve_pigmentation_trait(trait_name, majority_label):
                                    # Tier 3.0b: Pigmentation
                                    if pigmentation.get("deferred"):
                                        continue
                                    curie = pigmentation["curie"]
                                    category = pigmentation["category"]
                                    pred = pigmentation["predicate"]
                                    label = pigmentation["name"]
                                elif fermentation := self._resolve_fermentation_trait(trait_name, majority_label):
                                    # Tier 3.0c: Fermentation
                                    curie = fermentation["curie"]
                                    category = fermentation["category"]
                                    pred = fermentation["predicate"]
                                    label = fermentation["name"]
                                elif ph_pref := self._resolve_ph_preference_trait(trait_name, majority_label):
                                    # Tier 3.0d: pH preference
                                    # Known pattern but skip if no robust majority
                                    if ph_pref.get("deferred"):
                                        continue
                                    curie = ph_pref["curie"]
                                    category = ph_pref["category"]
                                    pred = ph_pref["predicate"]
                                    label = ph_pref["name"]
                                elif chemical_mapping := self._resolve_chemical_trait(trait_name):
                                    resolved_pred = self._apply_majority_label_to_predicate(
                                        chemical_mapping, majority_label
                                    )
                                    if resolved_pred is None:
                                        continue
                                    curie = chemical_mapping["curie"]
                                    category = chemical_mapping["category"]
                                    pred = resolved_pred
                                    label = chemical_mapping["name"]
                                elif metabolic_mapping := self._resolve_metabolic_trait(trait_name):
                                    resolved_pred = self._apply_majority_label_to_predicate(
                                        metabolic_mapping, majority_label
                                    )
                                    if resolved_pred is None:
                                        continue
                                    curie = metabolic_mapping["curie"]
                                    category = metabolic_mapping["category"]
                                    pred = resolved_pred
                                    label = metabolic_mapping["name"]
                                elif growth_mapping := self._resolve_growth_substrate(trait_name):
                                    resolved_pred = self._apply_majority_label_to_predicate(
                                        growth_mapping, majority_label
                                    )
                                    if resolved_pred is None:
                                        continue
                                    curie = growth_mapping["curie"]
                                    category = growth_mapping["category"]
                                    pred = resolved_pred
                                    label = growth_mapping["name"]
                                elif trophic_mapping := self._resolve_trophic_mode(trait_name):
                                    resolved_pred = self._apply_majority_label_to_predicate(
                                        trophic_mapping, majority_label
                                    )
                                    if resolved_pred is None:
                                        continue
                                    curie = trophic_mapping["curie"]
                                    category = trophic_mapping["category"]
                                    pred = resolved_pred
                                    label = trophic_mapping["name"]
                                elif enzyme_mapping := self._resolve_enzyme_activity(trait_name):
                                    resolved_pred = self._apply_majority_label_to_predicate(
                                        enzyme_mapping, majority_label
                                    )
                                    if resolved_pred is None:
                                        continue
                                    curie = enzyme_mapping["curie"]
                                    category = enzyme_mapping["category"]
                                    pred = resolved_pred
                                    label = enzyme_mapping["name"]
                                elif required_mapping := self._resolve_required_for_growth(trait_name):
                                    resolved_pred = self._apply_majority_label_to_predicate(
                                        required_mapping, majority_label
                                    )
                                    if resolved_pred is None:
                                        continue
                                    curie = required_mapping["curie"]
                                    category = required_mapping["category"]
                                    pred = resolved_pred
                                    label = required_mapping["name"]
                                elif phenotype_mapping := self._resolve_phenotype_trait(trait_name):
                                    resolved_pred = self._apply_majority_label_to_predicate(
                                        phenotype_mapping, majority_label
                                    )
                                    if resolved_pred is None:
                                        continue
                                    curie = phenotype_mapping["curie"]
                                    category = phenotype_mapping["category"]
                                    pred = resolved_pred
                                    label = phenotype_mapping["name"]
                                elif energy_mapping := self._resolve_energy_source(trait_name):
                                    resolved_pred = self._apply_majority_label_to_predicate(
                                        energy_mapping, majority_label
                                    )
                                    if resolved_pred is None:
                                        continue
                                    curie = energy_mapping["curie"]
                                    category = energy_mapping["category"]
                                    pred = resolved_pred
                                    label = energy_mapping["name"]
                                elif nitrogen_mapping := self._resolve_nitrogen_source(trait_name):
                                    resolved_pred = self._apply_majority_label_to_predicate(
                                        nitrogen_mapping, majority_label
                                    )
                                    if resolved_pred is None:
                                        continue
                                    curie = nitrogen_mapping["curie"]
                                    category = nitrogen_mapping["category"]
                                    pred = resolved_pred
                                    label = nitrogen_mapping["name"]
                                elif sulfur_mapping := self._resolve_sulfur_source(trait_name):
                                    resolved_pred = self._apply_majority_label_to_predicate(
                                        sulfur_mapping, majority_label
                                    )
                                    if resolved_pred is None:
                                        continue
                                    curie = sulfur_mapping["curie"]
                                    category = sulfur_mapping["category"]
                                    pred = resolved_pred
                                    label = sulfur_mapping["name"]
                                else:
                                    # No mapping found - check if measurement trait or unmapped
                                    if self._is_measurement_trait(trait_name):
                                        # Measurement trait - log separately
                                        measurement_traits.append(
                                            (
                                                trait_name,
                                                tax_name,
                                                majority_label,
                                                s.get("num_observations", 0),
                                            )
                                        )
                                    else:
                                        # Unmapped trait (not a measurement)
                                        unmapped_traits.append(
                                            (
                                                trait_name,
                                                tax_name,
                                                majority_label,
                                                s.get("num_observations", 0),
                                            )
                                        )
                                    continue

                            if (
                                pred in {HAS_PHENOTYPE_PREDICATE, CAPABLE_OF_PREDICATE, HAS_ATTRIBUTE_PREDICATE}
                                and pct_true == 0
                                and value == ""
                            ):
                                # No positive assertion is supported by zero positive observations.
                                continue

                            if tax_id not in seen_taxon_nodes:
                                seen_taxon_nodes.add(tax_id)
                                node_writer.write_row(
                                    self._create_node_row(
                                        tax_id,
                                        NCBI_CATEGORY,
                                        tax_name,
                                    )
                                )

                            if curie not in seen_trait_nodes:
                                seen_trait_nodes.add(curie)
                                trait_enrich = (
                                    self.chemical_loader.get_node_enrichment(curie)
                                    if self.chemical_loader is not None
                                    else {"xref": "", "synonym": ""}
                                )
                                node_writer.write_row(
                                    self._create_node_row(
                                        curie,
                                        category,
                                        label,
                                        xref=trait_enrich["xref"] or None,
                                        synonym=trait_enrich["synonym"] or None,
                                    )
                                )

                            relation = self._get_relation_for_predicate(pred)
                            record_trait_edges.append(
                                (
                                    [
                                        tax_id,
                                        pred,
                                        curie,
                                        relation,
                                        self.knowledge_source,
                                        OBSERVATION,
                                        AUTOMATED_AGENT,
                                        pct_true,
                                        value,
                                        unit,
                                    ],
                                    s,
                                )
                            )
                        self._emit_record_traits(
                            edge_writer, record_trait_edges, compound_writer, summaries, tax_name, tax_id, line
                        )

        # Streaming writers close when exiting context manager
        # Run deduplication on the output files
        drop_duplicates(self.output_node_file, sort_by_column=ID_COLUMN)
        drop_duplicates(self.output_edge_file)

        # Write unmapped traits, measurement traits, and unresolved taxa
        with open(self.unmapped_traits_file, "w", newline="") as uf:
            uw = tsv_writer(uf)
            uw.writerow(["trait_name", "tax_name", "majority_label", "num_observations"])
            uw.writerows(unmapped_traits)

        with open(self.measurement_traits_file, "w", newline="") as mf:
            mw = tsv_writer(mf)
            mw.writerow(["trait_name", "tax_name", "majority_label", "num_observations"])
            mw.writerows(measurement_traits)

        with open(self.unresolved_taxa_file, "w", newline="") as rf:
            rw = tsv_writer(rf)
            rw.writerow(["tax_name"])
            for t in sorted(set(unresolved_taxa)):
                rw.writerow([t])

    def run(
        self,
        data_file: Union[Optional[Path], Optional[str]] = None,
        show_status: bool = True,
    ) -> None:
        """
        Run MetaTraitsTransform with optional multiprocessing.

        :param data_file: Ignored; uses configured input file list.
        :param show_status: Whether to show progress bar.
        """
        input_base = Path(self.input_base_dir)

        # Find which input files exist
        input_files: List[Path] = []
        seen: Set[str] = set()
        for name in self._get_input_file_names():
            p = input_base / name
            if p.exists() and str(p) not in seen:
                input_files.append(p)
                seen.add(str(p))
            else:
                plain_name = name.replace(".gz", "")
                p = input_base / plain_name
                if p.exists() and str(p) not in seen:
                    input_files.append(p)
                    seen.add(str(p))

        if not input_files:
            raise FileNotFoundError(
                f"No metatraits JSONL files found in {input_base}. Expected one of: {self._get_input_file_names()}"
            )

        # Check environment variable for disabling multiprocessing
        use_mp = self.use_multiprocessing
        if os.environ.get("METATRAITS_MULTIPROCESSING", "").lower() in ("false", "0", "no"):
            use_mp = False
            print("  Multiprocessing disabled via METATRAITS_MULTIPROCESSING environment variable")

        # Pre-flight check the NCBITaxon DB — always, not only under MP.
        # MP mode *requires* the parent to build/heal so workers never attempt
        # cache repair concurrently (that is what corrupts the shared cache).
        # Sequential mode previously deferred to OAK's lazy download/refresh,
        # which never triggered the single-source drift rebuild: a stale
        # ncbitaxon.db was reused and the warn-only version gate merely
        # surfaced the gap rather than closing it (#614). Sequential runs are
        # single-process, so running the pre-flight here shares MP's safety
        # while extending the drift realign to that path too.
        _ensure_ncbitaxon_db_ready()

        # Version-alignment guard runs regardless of MP mode (the mismatch it
        # catches is independent of parallelism). No-ops when the DB isn't
        # present yet — sequential runs fetch it lazily downstream.
        local_db, _ = _ncbitaxon_db_paths()
        if local_db.exists():
            from kg_microbe.utils.ontology_utils import assert_ncbitaxon_version_alignment

            assert_ncbitaxon_version_alignment(str(local_db))

        # Decide whether to use parallel or sequential processing
        try:
            if use_mp and len(input_files) > 1:
                # Multiple files: distribute files across workers
                self._run_parallel(input_files, show_status, self.num_workers)
            elif use_mp and len(input_files) == 1:
                # Single file: split into chunks for parallel processing
                workers = self.num_workers or "auto"
                print(f"  Using parallel chunked processing (splitting 1 file across {workers} workers)")
                self._run_parallel_chunked(input_files[0], show_status, self.num_workers)
            else:
                # No multiprocessing: sequential
                self._run_sequential(input_files, show_status)
        finally:
            # Clean up OAK adapter resources
            try:
                if hasattr(self, "_ncbi_adapter") and self._ncbi_adapter is not None:
                    if hasattr(self._ncbi_adapter, "engine") and self._ncbi_adapter.engine is not None:
                        self._ncbi_adapter.engine.dispose()
                self._ncbi_adapter = None
            except Exception:  # noqa: S110
                pass  # Ignore cleanup errors
