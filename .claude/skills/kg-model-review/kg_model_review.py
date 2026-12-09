#!/usr/bin/env python3
"""
KG-Microbe Knowledge Modeling Review

Checks alignment of transform outputs and merged KG with:
  - KGX specification (required columns, CURIE format)
  - Biolink Model (valid categories, valid predicates)
  - METPO (class and predicate CURIEs)
  - CURIE prefix registration
"""

import argparse
import csv
import gzip
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import yaml
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path


def _save_review_artifact(content: str, scope: str, ext: str = "txt") -> Path:
    """Save review output to <skill_dir>/reviews/<YYYYMMDD_HHMMSS>_<scope>.<ext>."""
    out_dir = Path(__file__).parent / "reviews"
    out_dir.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe = re.sub(r"[^\w.-]+", "_", scope).strip("_") or "review"
    path = out_dir / f"{ts}_{safe}.{ext}"
    path.write_text(content, encoding="utf-8")
    return path

# ── Paths ────────────────────────────────────────────────────────────────────
HERE = Path(__file__).parent
REPO_ROOT = HERE.parent.parent.parent  # .claude/skills/kg-model-review → repo root
TRANSFORMS_DIR = REPO_ROOT / "data" / "transformed"
MERGED_DIR = REPO_ROOT / "data" / "merged"
CUSTOM_CURIES_FILE = REPO_ROOT / "kg_microbe" / "transform_utils" / "custom_curies.yaml"
PREFIXMAP_FILE = REPO_ROOT / "kg_microbe" / "transform_utils" / "prefixmap.json"
ONTOLOGIES_DIR = TRANSFORMS_DIR / "ontologies"

# ── KGX spec ─────────────────────────────────────────────────────────────────
NODES_REQUIRED = {"id", "category", "name"}
EDGES_REQUIRED = {"subject", "predicate", "object", "relation"}

CURIE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_\-.]*:.+")

# ── Biolink Model (authoritative) ─────────────────────────────────────────────
# Source of truth: the `bmt` (Biolink Model Toolkit) package, which loads the
# published biolink-model YAML schema. Previously these were hand-maintained
# lists that drifted from the model. We still layer a small KG-Microbe
# extension whitelist on top for (a) KG-Microbe-specific classes that aren't
# in upstream biolink, (b) deprecated classes we intentionally still emit
# (e.g. biolink:ChemicalSubstance for CHEBI normalization), and (c) non-biolink
# OWL/RDFS structural predicates used by the ontologies transform.

# Categories we emit that are NOT covered by `bmt.get_all_classes`.
# Most "unusual" biolink classes (TaxonomicRank, OntologyClass,
# MacromolecularMachineMixin, GenomicEntity, ActivityAndBehavior) ARE defined
# in biolink — they just aren't `named thing` descendants — so `get_all_classes`
# below captures them without a whitelist entry. A few classes were removed
# upstream but still flow through via OAK/ontology import closures.
KGMICROBE_EXTENSION_CATEGORIES = {
    "biolink:GrowthMedium",           # KG-Microbe native extension
    "biolink:SequenceFeature",        # removed upstream; OAK output (NCBITaxon, GO)
    "biolink:EnvironmentalMaterial",  # removed upstream; OAK output (ENVO)
    # METPO class CURIEs intentionally carried alongside a biolink category in
    # multi-cat node rows (the pipe-split check flags each component
    # independently, so the METPO half needs to be whitelisted explicitly).
    "METPO:1001000",                  # observation — BacDive assay nodes (paired with biolink:Procedure)
}

# Predicates we emit that are NOT biolink slots — structural/OWL predicates.
STRUCTURAL_PREDICATES = {
    "rdfs:subPropertyOf",
    "owl:inverseOf",
    "rdf:type",
}

# KG-Microbe-only predicates absent from upstream biolink (intentional emits).
KGMICROBE_EXTENSION_PREDICATES = {
    "biolink:positively_regulates",  # emitted by some transforms; not in current biolink
    "biolink:negatively_regulates",
    "MICRO:0001206",  # assay for the enzymatic activity of (GO/EC), raw micro.owl
    "MICRO:0001215",  # assay for the biological process of, raw micro.owl
    "MICRO:0000065",  # assay using the chemical reagent, raw micro.owl
}


def _load_biolink_sets():
    """Load pinned local biolink category + predicate sets from bmt.

    Returns (categories, predicates, biolink_version). If bmt is unavailable,
    returns (None, None, None) and the caller falls back to a minimal
    hardcoded set.
    """
    try:
        from kg_microbe.utils.biolink_model import prepare_kgx

        prepare_kgx()
        import bmt
        t = bmt.Toolkit()
        # Union of (a) concrete classes via get_all_classes — includes things
        # like TaxonomicRank, OntologyClass, SequenceFeature that aren't
        # `named thing` descendants, and (b) descendants(named thing) for
        # completeness. get_all_classes alone can miss some mixin-derived
        # classes depending on bmt version.
        cats = set(t.get_all_classes(formatted=True))
        cats |= set(t.get_descendants("named thing", formatted=True, reflexive=True))
        # get_all_slots is broader than descendants(related_to) — covers
        # has_attribute, xxx_match, etc. that aren't in the related_to tree.
        preds = set(t.get_all_slots(formatted=True))
        return cats, preds, t.get_model_version()
    except Exception:
        return None, None, None


_BIOLINK_CATS, _BIOLINK_PREDS, BIOLINK_VERSION = _load_biolink_sets()

if _BIOLINK_CATS is not None:
    VALID_CATEGORIES = _BIOLINK_CATS | KGMICROBE_EXTENSION_CATEGORIES
    VALID_PREDICATES = _BIOLINK_PREDS | STRUCTURAL_PREDICATES | KGMICROBE_EXTENSION_PREDICATES
else:
    # Minimal fallback — bmt missing; the skill still runs but with a small
    # curated set. This path should be rare (bmt is in project deps).
    VALID_CATEGORIES = {"biolink:NamedThing", "biolink:OrganismTaxon", "biolink:ChemicalEntity",
                        "biolink:Attribute", "biolink:BiologicalProcess"} | KGMICROBE_EXTENSION_CATEGORIES
    VALID_PREDICATES = {"biolink:related_to", "biolink:has_phenotype", "biolink:capable_of",
                        "biolink:produces", "biolink:subclass_of",
                        "biolink:same_as"} | STRUCTURAL_PREDICATES | KGMICROBE_EXTENSION_PREDICATES

# Deprecated categories — INFO-level flag to encourage migration where
# practical. KG-Microbe transforms now emit the replacements directly;
# `replace_deprecated_categories` normalizes any stragglers.
DEPRECATED_CATEGORIES = {
    "biolink:ChemicalSubstance": "biolink:ChemicalEntity",
    "biolink:Macromolecule": "biolink:MacromolecularComplex",
    "biolink:MacromolecularMachineMixin": "biolink:Protein or biolink:Gene",
    "biolink:ActivityAndBehavior": "biolink:BiologicalProcess or biolink:MolecularActivity",
}

# METPO:2000xxx predicates are domain-specific refinements of biolink predicates
# (e.g. METPO:2000003 "builds acid from" is more specific than biolink:produces).
try:
    from kg_microbe.utils.metpo_predicates import METPO_TO_BIOLINK_PREDICATE
    VALID_PREDICATES |= set(METPO_TO_BIOLINK_PREDICATE.keys())
except ImportError:
    pass

# Domain/range comes from three places, and every reported violation says which:
#
#   [model]  — the pinned Biolink model, read through BMT for every biolink:*
#              predicate an edge uses. Nothing is hand-copied: a hand-written
#              row for located_in once contradicted the model and produced
#              228,762 false violations in one review (#1011).
#   [house]  — HOUSE_ALLOWANCES: deliberate, documented KG-Microbe conventions
#              that are *looser* than the model. An edge that fails the model
#              but passes a house rule is counted and reported under that rule
#              as INFO, so the model's verdict stays visible instead of being
#              silently absorbed.
#   [table]  — HAND_DOMAIN_RANGE: predicates the model cannot describe (METPO
#              properties have no machine-readable domain/range yet) or where
#              KG-Microbe chooses to be *stricter* than the model.
#: Looser-than-model allowances. ``(extra subject cats, extra object cats, why)``.
HOUSE_ALLOWANCES = {
    # METPO qualities are typed PhenotypicQuality, an Attribute, not a
    # PhenotypicFeature; ~2.1M has_phenotype edges point at them. Whether they
    # move to has_attribute at scale is #643/#1000's call, not the reviewer's.
    # ...and OrganismTaxon is not a biological entity in 4.4.2, so taxa as
    # phenotype bearers (2.1M edges) pass the model only by this rule too.
    # METPO process classes without a Biolink category reach the graph as OntologyClass.
    "biolink:capable_of": (set(), {"biolink:OntologyClass"}, "METPO process classes typed OntologyClass"),
    # `enables` has domain physical entity in the pinned model, and Protein is
    # not a physical entity in 4.4.2. EC nodes carry MolecularActivity|Protein
    # (constants.EC_CATEGORY) so EC -> GO edges pass only by this convention (#645).
    # Strains and isolates sit under NCBITaxon as biolink:subclass_of by house
    # convention (CLAUDE.md, #834); Biolink gives subclass_of an OntologyClass
    # domain and range, so the model reports every one of them.
    "biolink:subclass_of": ({"biolink:OrganismTaxon"}, {"biolink:OrganismTaxon"}, "#834 house convention: strain subclass_of taxon"),
    # KG-Microbe deliberately categorizes CHEBI:33839 (macromolecule) descendants
    # -- polysaccharides, peptides, polynucleotides -- as MacromolecularComplex,
    # which is not a ChemicalEntity in Biolink (see ontology_utils.get_chebi_category).
    "biolink:associated_with_resistance_to": (set(), {"biolink:MacromolecularComplex"}, "CHEBI macromolecules as MacromolecularComplex"),
    "biolink:associated_with_sensitivity_to": (set(), {"biolink:MacromolecularComplex"}, "CHEBI macromolecules as MacromolecularComplex"),
}

#: Hand-written rows: METPO properties (no model to read), plus stricter-than-
#: model house rules. ``predicate -> (allowed subject cats, allowed object cats)``.
HAND_DOMAIN_RANGE = {
    # Native MICRO methodological references, explicitly not strict Biolink.
    "MICRO:0001206": ({"biolink:Procedure"}, {"biolink:MolecularActivity"}),
    "MICRO:0001215": ({"biolink:Procedure"}, {"biolink:BiologicalProcess"}),
    "MICRO:0000065": ({"biolink:Procedure"}, {"biolink:ChemicalEntity", "biolink:MacromolecularComplex"}),
    # Stricter than the model (which says named thing -> named thing / nothing):
    # KG-Microbe asserts these only from an organism to a chemical.
    "biolink:consumes":       ({"biolink:OrganismTaxon", "biolink:BiologicalEntity"}, {"biolink:ChemicalEntity"}),
    "biolink:produces":       ({"biolink:OrganismTaxon", "biolink:BiologicalEntity"}, {"biolink:ChemicalEntity"}),
    # ── METPO:2000xxx (organism → chemical / pathway / medium) ──────────────
    # Same MacromolecularComplex note as biolink:associated_with_resistance_to above.
    "METPO:2000002": ({"biolink:OrganismTaxon"}, {"biolink:ChemicalEntity", "biolink:MacromolecularComplex"}),  # assimilates
    "METPO:2000003": ({"biolink:OrganismTaxon"}, {"biolink:ChemicalEntity", "biolink:MacromolecularComplex"}),  # builds acid from
    "METPO:2000004": ({"biolink:OrganismTaxon"}, {"biolink:ChemicalEntity", "biolink:MacromolecularComplex"}),  # builds base from
    "METPO:2000005": ({"biolink:OrganismTaxon"}, {"biolink:ChemicalEntity", "biolink:MacromolecularComplex"}),  # builds gas from
    "METPO:2000006": ({"biolink:OrganismTaxon"}, {"biolink:ChemicalEntity", "biolink:MacromolecularComplex"}),  # uses as carbon source
    "METPO:2000007": ({"biolink:OrganismTaxon"}, {"biolink:ChemicalEntity", "biolink:EnvironmentalMaterial", "biolink:MacromolecularComplex"}),  # degrades — covers crude oil, ENVO materials, and CHEBI macromolecules
    "METPO:2000009": ({"biolink:OrganismTaxon"}, {"biolink:ChemicalEntity", "biolink:MacromolecularComplex"}),  # uses as electron donor
    "METPO:2000010": ({"biolink:OrganismTaxon"}, {"biolink:ChemicalEntity", "biolink:MacromolecularComplex"}),  # uses as energy source
    "METPO:2000011": ({"biolink:OrganismTaxon"}, {"biolink:ChemicalEntity", "biolink:MacromolecularComplex"}),  # ferments
    "METPO:2000013": ({"biolink:OrganismTaxon"}, {"biolink:ChemicalEntity", "biolink:MacromolecularComplex"}),  # hydrolyzes
    "METPO:2000014": ({"biolink:OrganismTaxon"}, {"biolink:ChemicalEntity", "biolink:MacromolecularComplex"}),  # uses as nitrogen source
    "METPO:2000103": ({"biolink:OrganismTaxon"}, {"biolink:BiologicalProcess", "biolink:MolecularActivity", "biolink:OntologyClass"}),  # capable of
    "METPO:2000517": ({"biolink:OrganismTaxon"}, {"biolink:GrowthMedium"}),  # grows in
    "METPO:2000518": ({"biolink:OrganismTaxon"}, {"biolink:GrowthMedium"}),  # does not grow in
}


def _class_level_house_reason(edge, side, subject_cats, object_cats):
    """Accept documented class-level semantics only at explicit namespace/type boundaries."""
    subject, obj = edge.get("subject", ""), edge.get("object", "")
    pred, relation = edge.get("predicate", ""), edge.get("relation", "")
    subject_cats, object_cats = set(subject_cats or ()), set(object_cats or ())
    if pred == "biolink:has_phenotype":
        # A quality class is an admissible taxon phenotype value, but an
        # arbitrary Attribute, chemical, or NamedThing is not such a value.
        if "biolink:OrganismTaxon" in subject_cats and obj.startswith(("METPO:", "PATO:", "OMP:")) and object_cats & {
            "biolink:PhenotypicQuality", "biolink:PhenotypicFeature", "biolink:OntologyClass"
        }:
            return "#643/#1000: taxon phenotype assertion to a phenotype ontology class"
    if pred == "biolink:enables" and side == "subject":
        if subject.startswith("EC:") and obj.startswith("GO:") and "biolink:Protein" in subject_cats and "biolink:MolecularActivity" in object_cats:
            return "#645: EC enzyme-class to GO activity convention (not physical gene-product identity)"
    if pred == "biolink:has_chemical_role" and side == "subject" and relation == "RO:0000087":
        if subject.startswith("CHEBI:") and obj.startswith("CHEBI:") and "biolink:MacromolecularComplex" in subject_cats and "biolink:ChemicalRole" in object_cats:
            return "ChEBI macromolecule-class role; repository macromolecule category convention"
    if pred == "biolink:in_taxon" and side == "subject" and relation == "RO:0002162":
        if subject.startswith("FOODON:") and "biolink:Food" in subject_cats and "biolink:OrganismTaxon" in object_cats:
            return "FOODON food-material class constrained to its source organism taxon"
    if pred != "biolink:subclass_of" or relation != "rdfs:subClassOf" or subject == obj:
        return None
    class_prefixes = {"CHEBI", "FOODON", "PATO", "UBERON", "ENVO", "GO", "HP", "MONDO", "BFO", "CL", "IAO", "OBI", "MICRO", "PO", "FAO", "PR", "OBO", "COB", "METPO", "EC", "RHEA"}
    semantic_categories = {
        "biolink:ChemicalEntity", "biolink:ChemicalMixture", "biolink:SmallMolecule", "biolink:ChemicalRole",
        "biolink:MacromolecularComplex", "biolink:Food", "biolink:PhenotypicQuality", "biolink:AnatomicalEntity",
        "biolink:Cell", "biolink:CellularComponent", "biolink:EnvironmentalFeature", "biolink:EnvironmentalMaterial",
        "biolink:BiologicalProcess", "biolink:MolecularActivity", "biolink:Protein", "biolink:Procedure",
        "biolink:OntologyClass", "biolink:OrganismTaxon", "biolink:PhysicalEntity", "biolink:MaterialSample",
    }
    def _ontology_class(identifier, cats):
        """Require ontology namespace and substantive category, not a fallback NamedThing."""
        return identifier.partition(":")[0] in class_prefixes and bool(cats & semantic_categories)
    if _ontology_class(subject, subject_cats) and _ontology_class(obj, object_cats):
        return "#644: asserted ontology class subsumption with semantic Biolink categories"
    if subject.startswith("kgmicrobe.assay:") and obj.startswith("MICRO:") and "biolink:Procedure" in subject_cats & object_cats:
        return "#642/#644: named assay procedure class under MICRO assay class"
    if subject.startswith("mediadive.solution:") and obj.startswith("CHEBI:") and "biolink:ChemicalMixture" in subject_cats and object_cats & {"biolink:ChemicalEntity", "biolink:ChemicalMixture"}:
        return "#644: named recipe solution class under a ChEBI material class"
    return None

# ── Standard known CURIE prefixes ─────────────────────────────────────────────
STANDARD_PREFIXES = {
    "NCBITaxon", "CHEBI", "GO", "EC", "RO", "METPO", "biolink",
    "FOODON", "UBERON", "HP", "MONDO", "ENVO", "infores", "semapv",
    "kgmicrobe.activity", "kgmicrobe.trait", "kgmicrobe.compound",
    "kgmicrobe.assay", "kgmicrobe.pathway", "kgmicrobe.carbon_substrate",
    "kgmicrobe.ingredient",  # mediadive: un-mapped ingredient placeholders
    "kgmicrobe.medium",      # bacdive/mediadive: growth media not in MediaDive catalog
    "MICRO",                 # Microbiology Ontology (mediadive ingredients)
    "UniProtKB", "PR", "SO", "RHEA", "OBI", "IAO", "BFO",
    "PATO", "CL", "NCIT", "DOID", "MESH", "OMIM", "orphanet",
    "OMP", "MOP", "KEGG", "COG", "GTDB", "skos", "owl", "rdf",
    "rdfs", "xsd", "oboInOwl", "dcterms", "schema",
    # MeSH RDF vocabulary predicates emitted by ontologies_stubs_transform
    # (meshv:broaderDescriptor, meshv:preferredMappedTo, meshv:mappedTo).
    "meshv",
    # lowercase aliases used by madin_etal NER fallback
    "envo", "foodon", "pato", "po",
    # madin_etal provisional node prefixes (fallback when no ontology term found)
    "pathways", "carbon_substrates",
    # bacdive / mediadive domain-specific prefixes
    "bacdive",                # BacDive strain ID (bare form; the transform mints these at run time)
    "bacdive.isolation_source",
    # Genome-project crosswalk prefixes surfaced by MicrobeDecoder's
    # pre-joined LPSN ↔ GOLD ↔ IMG ↔ NCBI ↔ GTDB ↔ BacDive close_match edges
    # (registered as GOLD_PREFIX / IMG_PREFIX in constants.py). GOLD organism
    # nodes are supplied by the gold transform; uppercase GOLD: is obsolete (#1065).
    "gold",                   # Genomes OnLine Database, canonical namespace
    "IMG",                    # JGI Integrated Microbial Genomes
    # mediadive prefixes
    "mediadive.medium", "mediadive.ingredient", "mediadive.solution", "mediadive.medium-type",
    "CAS-RN", "cas", "PubChem", "pubchem.compound", "PUBCHEM.COMPOUND",
    # bacdive / metatraits provisional organism prefixes
    "kgmicrobe.strain", "kgmicrobe.species", "kgmicrobe.genus",
    # LPSN — List of Prokaryotic names with Standing in Nomenclature
    "lpsn",
    # INSDC (GenBank/EMBL/DDBJ) sequence accession umbrella, used by
    # the lpsn_api transform's molecules bridge to NCBI sequence records.
    "INSDC",
    # DOI + PubMed CURIEs for publication provenance edges emitted by lpsn_api.
    "doi", "PMID",
    # bacdive assay prefix
    "assay",
    # COG functional categories
    "COG_CAT", "COG_GROUP",
    # foodon lowercase (from madin_etal)
    "foodon",
    # OBO imports reachable through NCBITaxon / MONDO / CHEBI OWL closure
    "AGRO", "BSPO", "BTO", "CARO", "CEPH", "CHR", "DRON", "ECOCORE",
    "FAO", "FLOPO", "GAZ", "GENEPIO", "HGNC", "MF", "MFOMD", "MOD",
    "NBO", "NCBIGene", "OBO", "OGMS", "OIO", "PCO", "UO",
    "UPA",  # UniPathway
    "UPHENO", "WD_Entity",
    "PO",        # Plant Ontology (OBO; reachable via ENVO/FOODON closure)
    "TAXRANK",   # Taxonomic Rank vocabulary (OBO; from NCBITaxon)
    "GenBank",   # GenBank sequence accessions (from NCBITaxon xrefs)
    # NCBI Assembly accessions (GCA_*/GCF_*) minted by the gtdb transform.
    # One prefix for both archives; the accession says which one (#882).
    "ncbi.assembly",
    "chemrof",   # chemical role framework (CHEBI-adjacent)
    "debio",     # domain entity for biology (Rhea-adjacent)
    "kgmicrobe", # KG-Microbe native prefix (bare form; dotted variants also registered)
    # Namespaces carried through by OAK
    "dc", "dcterms", "doap", "foaf", "pav",
    # URL-style ids that occasionally leak through
    "http", "https", "urn", "orcid",
    # Cross-references appearing in mapping TSVs (isolation_source_to_ontology
    # uses these when nothing in the OBO Foundry tier fits): MeSH for medical
    # subject headings, NCIT for clinical/biomedical, SNOMED for clinical,
    # PRIDE for proteomics studies, ExO for exposure ontology, VariO for
    # variation ontology.
    "mesh", "MESH", "PRIDE", "ExO", "VariO", "SNOMED", "BTO", "AGRO", "FAO",
    "OBI", "AEO", "GENEPIO", "PCO", "UO",
}


# ── Findings ──────────────────────────────────────────────────────────────────
class Finding:
    """A single review finding."""

    def __init__(self, severity: str, check: str, message: str, examples: list = None):
        self.severity = severity  # ERROR / WARNING / INFO
        self.check = check        # KGX / Biolink / METPO / Prefix
        self.message = message
        self.examples = examples or []

    def __str__(self):
        icon = {"ERROR": "❌", "WARNING": "⚠️ ", "INFO": "ℹ️ "}.get(self.severity, "  ")
        s = f"    [{self.check:<8}] {icon} {self.severity}: {self.message}"
        # Every example the check chose to return. A cap here hid three of
        # six domain/range constraints from the #810 review; the checks decide
        # how many examples are worth showing, the renderer does not.
        for ex in self.examples:
            s += f"\n              e.g. {ex!r}"
        return s


# ── Helpers ───────────────────────────────────────────────────────────────────
def load_registered_prefixes() -> set:
    """Union standard prefixes with both checked-in project registries (#1072).

    Top-level YAML keys are the CURIE prefixes the file registers (e.g.
    ``"kgmicrobe.medium"``). ``prefixmap.json`` supplies namespaces used by
    identifier compaction, including OWL-Time. Neither registry requires a
    network lookup; adding one registered prefix does not allow unknown ones.
    """
    prefixes = set(STANDARD_PREFIXES)
    if CUSTOM_CURIES_FILE.exists():
        with open(CUSTOM_CURIES_FILE) as f:
            data = yaml.safe_load(f)
        if isinstance(data, dict):
            for key, section in data.items():
                if isinstance(key, str) and key:
                    prefixes.add(key)
                # Keep the historical KGM alias so slugs under any section
                # map to the KGM: prefix that transforms mint.
                if isinstance(section, dict) and section:
                    prefixes.add("KGM")
    if PREFIXMAP_FILE.exists():
        with open(PREFIXMAP_FILE, encoding="utf-8") as f:
            prefix_map = json.load(f)
        if not isinstance(prefix_map, dict):
            raise ValueError(f"Prefix registry must be a JSON object: {PREFIXMAP_FILE}")
        prefixes.update(prefix for prefix in prefix_map if isinstance(prefix, str) and prefix)
    return prefixes


def load_metpo_curies() -> set:
    """Load all METPO CURIEs from ontologies transform output.

    The ontologies transform emits per-ontology files (e.g. ``metpo_nodes.tsv``),
    not a single ``nodes.tsv``. Prefer the dedicated METPO file when present and
    fall back to any ``*_nodes.tsv`` that contains METPO ids.
    """
    curies = set()
    if not ONTOLOGIES_DIR.exists():
        return curies

    metpo_file = ONTOLOGIES_DIR / "metpo_nodes.tsv"
    candidates = [metpo_file] if metpo_file.exists() else sorted(ONTOLOGIES_DIR.glob("*_nodes.tsv"))

    for path in candidates:
        with open(path, encoding="utf-8", errors="replace") as f:
            reader = csv.DictReader(f, delimiter="\t")
            for row in reader:
                nid = row.get("id", "")
                if nid.startswith("METPO:"):
                    curies.add(nid)
    return curies


def iter_tsv(path: Path, max_rows: int):
    """Yield dicts from a TSV (plain or gzipped), up to max_rows data rows."""
    opener = gzip.open if path.suffix == ".gz" else open
    mode = "rt" if path.suffix == ".gz" else "r"
    count = 0
    with opener(path, mode, encoding="utf-8", errors="replace") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for row in reader:
            yield row
            count += 1
            if max_rows and count >= max_rows:
                break


def iter_tsv_from_tar(tar_path: Path, member_name: str, max_rows: int):
    """Yield dicts from a TSV member inside a .tar.gz archive.

    Accepts member_name either at the archive root or nested under a single
    top-level directory (e.g. `20260422_nometatraits/merged-kg_nodes.tsv`).
    """
    count = 0
    with tarfile.open(tar_path, "r:gz") as tf:
        member = None
        try:
            member = tf.getmember(member_name)
        except KeyError:
            for m in tf.getmembers():
                if m.name.endswith("/" + member_name) or m.name == member_name:
                    member = m
                    break
        if member is None:
            return
        f = tf.extractfile(member)
        if f is None:
            return
        text = io.TextIOWrapper(f, encoding="utf-8", errors="replace")
        reader = csv.DictReader(text, delimiter="\t")
        for row in reader:
            yield row
            count += 1
            if max_rows and count >= max_rows:
                break


def sample_tsv(path: Path, max_rows: int) -> tuple[list, int]:
    """Return ``(sampled_rows, total_rows)`` from a TSV (plain or gzipped)."""
    opener = gzip.open if path.suffix == ".gz" else open
    mode = "rt" if path.suffix == ".gz" else "r"
    rows: list = []
    total = 0
    with opener(path, mode, encoding="utf-8", errors="replace") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for row in reader:
            total += 1
            if not max_rows or len(rows) < max_rows:
                rows.append(row)
    return rows, total


def sample_tsv_from_tar(tar_path: Path, member_name: str, max_rows: int) -> tuple[list, int]:
    """Return ``(sampled_rows, total_rows)`` from a TSV member inside a ``.tar.gz`` archive."""
    rows: list = []
    total = 0
    with tarfile.open(tar_path, "r:gz") as tf:
        member = None
        try:
            member = tf.getmember(member_name)
        except KeyError:
            for m in tf.getmembers():
                if m.name.endswith("/" + member_name) or m.name == member_name:
                    member = m
                    break
        if member is None:
            return [], 0
        f = tf.extractfile(member)
        if f is None:
            return [], 0
        text = io.TextIOWrapper(f, encoding="utf-8", errors="replace")
        reader = csv.DictReader(text, delimiter="\t")
        for row in reader:
            total += 1
            if not max_rows or len(rows) < max_rows:
                rows.append(row)
    return rows, total



def get_prefix(curie: str) -> str:
    return curie.split(":")[0] if ":" in curie else ""


# Cache of bmt-expanded allowed-category sets per predicate, so every edge
# lookup is a plain set membership test.
_DR_EXPANDED_CACHE: dict = {}


def _expand_allowed(cats: set) -> set:
    """Return `cats` unioned with all bmt descendants of each member.

    Falls back to the literal set when bmt is unavailable.
    """
    key = frozenset(cats)
    if key in _DR_EXPANDED_CACHE:
        return _DR_EXPANDED_CACHE[key]
    expanded = set(cats)
    try:
        t = _toolkit()
        if t is None:
            raise RuntimeError("bmt unavailable")
        for cat in cats:
            slug = cat.replace("biolink:", "")
            # bmt expects human-readable names; convert CamelCase → "space-separated"
            # only if needed — get_descendants accepts both CURIE and snake forms.
            try:
                descendants = t.get_descendants(slug, formatted=True, reflexive=True)
                expanded |= set(descendants)
            except Exception:
                # Unknown CURIE (e.g. KG-Microbe extension like biolink:GrowthMedium)
                continue
    except Exception:
        pass
    _DR_EXPANDED_CACHE[key] = expanded
    return expanded


_MODEL_DR_CACHE: dict = {}
_TOOLKIT = None


def _toolkit():
    """Return one BMT Toolkit over the pinned local model, or None if bmt is unavailable.

    ``prepare_kgx`` must run first: without it ``bmt.Toolkit()`` reaches for
    the bundled/remote schema, which the offline test environment refuses, and
    the swallowed exception made every biolink predicate read as unconstrained.
    """
    global _TOOLKIT
    if _TOOLKIT is None:
        try:
            from kg_microbe.utils.biolink_model import prepare_kgx
            prepare_kgx()
            import bmt
            _TOOLKIT = bmt.Toolkit()
        except Exception:
            _TOOLKIT = False
    return _TOOLKIT or None


def _model_domain_range(pred: str):
    """Return ``(domain cats, range cats)`` for a biolink predicate from the pinned model, or None.

    A side whose model value is absent, ``named thing`` or ``entity`` is
    unconstrained and returned as None for that side.
    """
    if pred in _MODEL_DR_CACHE:
        return _MODEL_DR_CACHE[pred]
    result = None
    if pred.startswith("biolink:"):
        try:
            t = _toolkit()
            element = None if t is None else t.get_element(pred.replace("biolink:", "").replace("_", " "))
            if element is not None:
                def _side(value):
                    if not value or str(value) in ("named thing", "entity"):
                        return None
                    return {"biolink:" + "".join(w.capitalize() for w in str(value).split())}
                result = (_side(getattr(element, "domain", None)), _side(getattr(element, "range", None)))
                if result == (None, None):
                    result = None
        except Exception:
            result = None
    _MODEL_DR_CACHE[pred] = result
    return result


def check_domain_range(node_rows: list, edge_rows: list, verbose: bool) -> list:
    """Check that each edge's subject/object categories match the predicate's domain/range.

    biolink:* predicates are judged against the pinned model; edges that fail
    the model but pass a HOUSE_ALLOWANCES rule are counted separately and
    reported as INFO under that rule. HAND_DOMAIN_RANGE rows are judged as
    written and labelled [table]. Violations are grouped by
    (predicate, side, observed category).
    """
    findings: list = []
    if not edge_rows:
        return findings

    id_to_cats: dict = {}
    for r in node_rows:
        nid = r.get("id", "")
        raw = r.get("category") or ""
        cats = tuple(sorted({c.strip() for c in raw.split("|") if c.strip()}))
        if nid and cats:
            id_to_cats[nid] = cats

    violations: dict = defaultdict(list)   # (pred, side, cat, source) -> examples
    house_saved: dict = defaultdict(int)   # (pred, side, cat, why) -> count
    checked_edges = 0
    edges_with_allowance = 0
    edges_with_violation = 0

    def _judge(pred, side, cats, allowed, source, ex, edge, subject_cats, object_cats):
        """Record the endpoint diagnostic and return its disposition."""
        if any(c in allowed for c in cats):
            return "conformant"
        category_profile = "|".join(cats)
        reason = _class_level_house_reason(edge, side, subject_cats, object_cats)
        if reason:
            house_saved[(pred, side, category_profile, reason)] += 1
            return "allowance"
        extra = HOUSE_ALLOWANCES.get(pred)
        if extra is not None:
            extra_cats, why = (extra[0], extra[2]) if side == "subject" else (extra[1], extra[2])
            if extra_cats and any(c in _expand_allowed(extra_cats) for c in cats):
                house_saved[(pred, side, category_profile, why)] += 1
                return "allowance"
        violations[(pred, side, category_profile, source)].append(ex)
        return "violation"

    for e in edge_rows:
        pred = (e.get("predicate") or "").strip()
        if pred in HAND_DOMAIN_RANGE:
            domain_allowed, range_allowed = HAND_DOMAIN_RANGE[pred]
            source = "table"
        else:
            model = _model_domain_range(pred)
            if model is None:
                continue
            domain_allowed, range_allowed = model
            source = "model"
        checked_edges += 1
        subj, obj = e.get("subject", ""), e.get("object", "")
        ex = f"{subj} → {obj}"
        subj_cats, obj_cats = id_to_cats.get(subj), id_to_cats.get(obj)
        dispositions = set()
        for side, cats, allowed in (("subject", subj_cats, domain_allowed), ("object", obj_cats, range_allowed)):
            if cats and allowed is not None:
                dispositions.add(_judge(pred, side, cats, _expand_allowed(allowed), source, ex, e, subj_cats, obj_cats))
        edges_with_allowance += "allowance" in dispositions
        edges_with_violation += "violation" in dispositions

    if not checked_edges:
        return findings  # nothing constrained in this batch

    if house_saved:
        total = sum(house_saved.values())
        lines = [f"{pred} ({side}={cat}) [house: {why}]: {n:,} edges"
                 for (pred, side, cat, why), n in sorted(house_saved.items(), key=lambda kv: -kv[1])]
        findings.append(Finding(
            "INFO", "DomainRange",
            f"Domain/range house allowance counts (edge rows {edges_with_allowance:,}, "
            f"endpoint checks {total:,}, diagnostic groups {len(house_saved):,})",
            lines if verbose else [],
        ))

    if violations:
        total_bad = sum(len(v) for v in violations.values())
        ranked = sorted(violations.items(), key=lambda kv: -len(kv[1]))
        examples = [f"{pred} ({side}={cat}) [{source}]: {len(exs):,} edges, e.g. {exs[0]}"
                    for (pred, side, cat, source), exs in ranked]
        findings.append(Finding(
            "WARNING", "DomainRange",
            f"Domain/range violation counts (edge rows {edges_with_violation:,}, "
            f"endpoint checks {total_bad:,}, diagnostic groups {len(violations):,})",
            examples if verbose else [],
        ))
    else:
        findings.append(Finding("INFO", "DomainRange", f"No domain/range warnings (constrained edge rows {checked_edges:,})"))
    return findings


# ── Per-file checks ───────────────────────────────────────────────────────────
def check_nodes_rows(rows: list, max_rows: int, registered_prefixes: set,
                     metpo_curies: set, verbose: bool, total_rows: int = None) -> list:
    """Check a pre-loaded list of node rows."""
    findings = []
    if not rows:
        findings.append(Finding("WARNING", "KGX", "nodes file is empty"))
        return findings

    cols = set(rows[0].keys())
    total = len(rows)
    file_total = total if total_rows is None else max(total, total_rows)
    pct = (total / file_total * 100.0) if file_total else 100.0

    # KGX: required columns
    missing_cols = NODES_REQUIRED - cols
    if missing_cols:
        findings.append(Finding("ERROR", "KGX", f"Missing required columns: {missing_cols}"))
    else:
        findings.append(
            Finding(
                "INFO",
                "KGX",
                f"Required columns present (**sampled {total:,} of {file_total:,} rows ({pct:.1f}%)**)",
            )
        )

    # KGX: CURIE format for id
    bad_ids = [r["id"] for r in rows if not CURIE_RE.match(r.get("id", ""))]
    if bad_ids:
        findings.append(Finding("ERROR", "KGX", f"{len(bad_ids)} non-CURIE id values",
                                bad_ids[:5] if verbose else []))

    # KGX: duplicate ids
    ids = [r.get("id", "") for r in rows]
    dupes = len(ids) - len(set(ids))
    if dupes:
        findings.append(Finding("WARNING", "KGX", f"{dupes} duplicate id values in sample"))
    else:
        findings.append(Finding("INFO", "KGX", "No duplicate IDs in sample"))

    # Biolink: category values
    cat_counts: dict = defaultdict(int)
    empty_cats = 0
    for r in rows:
        cat = r.get("category", "").strip()
        if not cat:
            empty_cats += 1
        else:
            # Handle pipe-separated lists
            for c in cat.split("|"):
                cat_counts[c.strip()] += 1

    if empty_cats:
        findings.append(Finding("WARNING", "Biolink", f"{empty_cats} rows with empty category"))

    deprecated_cats = {c: n for c, n in cat_counts.items() if c in DEPRECATED_CATEGORIES}
    # Deprecated categories are surfaced separately; don't double-flag them as "unknown".
    unknown_cats = {c: n for c, n in cat_counts.items()
                    if c not in VALID_CATEGORIES and c not in DEPRECATED_CATEGORIES}
    if unknown_cats:
        examples = [f"{c} ({n}x)" for c, n in sorted(unknown_cats.items(), key=lambda x: -x[1])[:5]]
        findings.append(Finding("WARNING", "Biolink", f"{len(unknown_cats)} unknown/unrecognized categories",
                                examples if verbose else []))
    if deprecated_cats:
        dep_msgs = [f"{c} → consider {DEPRECATED_CATEGORIES[c]} ({n}x)"
                    for c, n in deprecated_cats.items()]
        findings.append(Finding("INFO", "Biolink", f"{len(deprecated_cats)} deprecated categories in use",
                                dep_msgs if verbose else []))
    if not unknown_cats and not deprecated_cats:
        findings.append(Finding("INFO", "Biolink", "All categories recognized"))

    # Prefix: id prefixes
    prefixes_used = {get_prefix(r.get("id", "")) for r in rows if r.get("id")}
    unknown_prefixes = prefixes_used - registered_prefixes
    if unknown_prefixes:
        findings.append(Finding("WARNING", "Prefix",
                                f"Unregistered prefixes in id: {sorted(unknown_prefixes)}"))
    else:
        findings.append(Finding("INFO", "Prefix", "All id prefixes registered"))

    return findings


def check_nodes(path: Path, max_rows: int, registered_prefixes: set,
                metpo_curies: set, verbose: bool) -> list:
    """Check nodes from a file path."""
    findings = []
    if not path.exists():
        findings.append(Finding("ERROR", "KGX", f"nodes.tsv not found: {path}"))
        return findings
    rows = list(iter_tsv(path, max_rows))
    return check_nodes_rows(rows, max_rows, registered_prefixes, metpo_curies, verbose)


def read_microbedecoder_nodes(path: Path, max_rows: int) -> tuple[list, list]:
    """Reject ambiguous source slots before DictReader can erase evidence (#1223).

    A genuinely absent type column remains a supported historical profile.
    Duplicate headers or short rows do not establish intentional absence.
    Keep the generic reader and all other source/merged scopes unchanged.
    """
    rows = []
    opener = gzip.open if path.suffix == ".gz" else open
    mode = "rt" if path.suffix == ".gz" else "r"
    try:
        with opener(path, mode, encoding="utf-8", newline="") as stream:
            # MicrobeDecoder/finalized KGX TSVs use QUOTE_NONE: quotes are
            # literal evidence, not CSV syntax that may hide an invalid type.
            reader = csv.reader(stream, delimiter="\t", quoting=csv.QUOTE_NONE, quotechar=None, strict=True)
            header = next(reader, [])
            if not header or any(not column.strip() for column in header) or len(header) != len(set(header)):
                return [], [Finding(
                    "ERROR", "AttributeType",
                    f"MicrobeDecoder node header is empty, blank or duplicated: {path}",
                )]
            for values in reader:
                if not values:  # Preserve DictReader's handling of empty physical lines.
                    continue
                if len(values) != len(header):
                    return [], [Finding(
                        "ERROR", "AttributeType",
                        f"Malformed MicrobeDecoder node row at line {reader.line_num}: "
                        f"expected {len(header)} cells, found {len(values)}; slot absence is unverifiable",
                    )]
                rows.append(dict(zip(header, values)))
                if max_rows and len(rows) >= max_rows:
                    break
    except (OSError, UnicodeError, csv.Error, EOFError) as error:
        return [], [Finding("ERROR", "AttributeType", f"MicrobeDecoder node file is unreadable: {path}: {error}")]
    return rows, []


def check_microbedecoder_attribute_types(rows: list, verbose: bool) -> list:
    """Check the source-specific Attribute slot contract, not generic LinkML conformance.

    Native METPO declarations are read independently of consumer stubs. Missing
    types remain an explicit source-preservation profile exception (#1222),
    never an invitation to invent an ontology identity for an unknown value.
    """
    from kg_microbe.transform_utils.constants import (
        ATTRIBUTE_CATEGORY, CATEGORY_COLUMN, DEPRECATED_COLUMN,
        HAS_ATTRIBUTE_TYPE_COLUMN, ID_COLUMN, METPO_PREFIX, NAME_COLUMN,
    )

    findings, typed, untyped = [], [], 0
    violations = defaultdict(list)
    for row in rows:
        value = row.get(HAS_ATTRIBUTE_TYPE_COLUMN) or ""
        category = row.get(CATEGORY_COLUMN) or ""
        if not value:
            if ATTRIBUTE_CATEGORY in category.split("|"):
                untyped += 1
            continue
        node_id = row.get(ID_COLUMN, "")
        if category != ATTRIBUTE_CATEGORY:
            violations["type slot on a node not typed exactly Attribute"].append(node_id)
        if not re.fullmatch(rf"{re.escape(METPO_PREFIX)}1\d{{6}}", value):
            violations["type slot is not one native METPO class CURIE"].append(f"{node_id}: {value!r}")
            continue
        typed.append((node_id, value))

    if untyped:
        findings.append(Finding(
            "INFO", "AttributeType",
            f"{untyped:,} untyped Attribute nodes use the explicit KG-Microbe source-preservation "
            "house-profile exception: has_attribute_type is required by full Biolink, optional "
            "only in this profile; this is not full LinkML instance conformance",
        ))

    if typed:
        # Read the actual pinned slot range, without treating the node slot as
        # a graph predicate or broadening the native producer category contract.
        model = _model_domain_range(f"biolink:{HAS_ATTRIBUTE_TYPE_COLUMN}")
        expected_categories = model[1] if model else None
        if not expected_categories or len(expected_categories) != 1:
            violations["pinned Attribute slot range could not be validated"].append(HAS_ATTRIBUTE_TYPE_COLUMN)
        targets = {target for _, target in typed}
        declarations = {}
        native_file = ONTOLOGIES_DIR / "metpo_nodes.tsv"
        try:
            with native_file.open(encoding="utf-8", newline="") as stream:
                reader = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
                header = reader.fieldnames or []
                required = {ID_COLUMN, NAME_COLUMN, CATEGORY_COLUMN, DEPRECATED_COLUMN}
                if len(header) != len(set(header)) or not required.issubset(header):
                    violations["native METPO declaration header is malformed"].append(str(native_file))
                else:
                    for declaration in reader:
                        target = declaration.get(ID_COLUMN)
                        if target not in targets:
                            continue
                        if target in declarations:
                            violations["duplicate native METPO declaration"].append(target)
                        declarations[target] = declaration
                        if None in declaration or any(declaration.get(key) is None for key in required):
                            violations["malformed native METPO declaration"].append(target)
                            continue
                        if not declaration[NAME_COLUMN].strip():
                            violations["native METPO declaration has no name"].append(target)
                        if expected_categories and declaration[CATEGORY_COLUMN] not in expected_categories:
                            violations["native METPO category differs from the pinned slot range"].append(
                                f"{target}: {declaration[CATEGORY_COLUMN]!r}"
                            )
                        if declaration[DEPRECATED_COLUMN].strip().lower() not in {"", "false", "0"}:
                            violations["native METPO target is deprecated or has invalid status"].append(target)
        except (OSError, UnicodeError, csv.Error) as error:
            violations["native METPO declaration file is unreadable"].append(f"{native_file}: {error}")
        for target in sorted(targets - declarations.keys()):
            violations["missing native METPO declaration"].append(target)

    for reason, examples in sorted(violations.items()):
        findings.append(Finding("ERROR", "AttributeType", f"{len(examples):,} {reason}", examples if verbose else []))
    if typed and not violations:
        findings.append(Finding(
            "INFO", "AttributeType",
            f"{len(typed):,} singleton Attribute type slots resolve to {len({target for _, target in typed}):,} "
            "unique active native METPO declarations with the pinned slot-range category; "
            "focused source check only, not full LinkML instance conformance",
        ))
    return findings


def check_edges_rows(rows: list, max_rows: int, registered_prefixes: set,
                     metpo_curies: set, verbose: bool, total_rows: int = None) -> list:
    """Check a pre-loaded list of edge rows."""
    findings = []
    if not rows:
        findings.append(Finding("WARNING", "KGX", "edges file is empty"))
        return findings

    cols = set(rows[0].keys())
    total = len(rows)
    file_total = total if total_rows is None else max(total, total_rows)
    pct = (total / file_total * 100.0) if file_total else 100.0

    # KGX: required columns
    missing_cols = EDGES_REQUIRED - cols
    if missing_cols:
        findings.append(Finding("ERROR", "KGX", f"Missing required columns: {missing_cols}"))
    else:
        findings.append(
            Finding(
                "INFO",
                "KGX",
                f"Required columns present (**sampled {total:,} of {file_total:,} rows ({pct:.1f}%)**)",
            )
        )

    # KGX: CURIE format for subject/object
    bad_subj = [r["subject"] for r in rows if not CURIE_RE.match(r.get("subject", ""))]
    bad_obj = [r["object"] for r in rows if not CURIE_RE.match(r.get("object", ""))]
    if bad_subj:
        findings.append(Finding("ERROR", "KGX", f"{len(bad_subj)} non-CURIE subject values",
                                bad_subj[:5] if verbose else []))
    if bad_obj:
        findings.append(Finding("ERROR", "KGX", f"{len(bad_obj)} non-CURIE object values",
                                bad_obj[:5] if verbose else []))

    # Biolink: predicate values
    pred_counts: dict = defaultdict(int)
    for r in rows:
        pred_counts[r.get("predicate", "").strip()] += 1

    unknown_preds = {p: n for p, n in pred_counts.items()
                     if p and p not in VALID_PREDICATES}
    if unknown_preds:
        examples = [f"{p} ({n}x)" for p, n in sorted(unknown_preds.items(), key=lambda x: -x[1])[:5]]
        findings.append(Finding("WARNING", "Biolink",
                                f"{len(unknown_preds)} unrecognized predicate values",
                                examples if verbose else []))
    else:
        findings.append(Finding("INFO", "Biolink", "All predicates recognized"))

    # METPO: relation column should not repeat biolink predicate
    biolink_in_relation = [r for r in rows
                           if r.get("relation", "").startswith("biolink:")]
    if biolink_in_relation:
        examples = [f"{r['relation']}" for r in biolink_in_relation[:5]]
        findings.append(Finding("WARNING", "METPO",
                                f"{len(biolink_in_relation)} edges use biolink: prefix in relation column "
                                "(should be RO or METPO term)",
                                examples if verbose else []))
    else:
        findings.append(Finding("INFO", "METPO", "relation column uses non-biolink CURIEs"))

    # METPO: object CURIEs starting with METPO: should exist in ontology
    if metpo_curies:
        bad_metpo = [r["object"] for r in rows
                     if r.get("object", "").startswith("METPO:")
                     and r["object"] not in metpo_curies]
        if bad_metpo:
            findings.append(Finding("WARNING", "METPO",
                                    f"{len(bad_metpo)} METPO object CURIEs not found in ontologies output",
                                    bad_metpo[:5] if verbose else []))
        else:
            metpo_objects = sum(1 for r in rows if r.get("object", "").startswith("METPO:"))
            if metpo_objects:
                findings.append(Finding("INFO", "METPO",
                                        f"All {metpo_objects} METPO object CURIEs validated"))

    # Prefix: subject/object/relation prefixes
    all_curies = (
        [r.get("subject", "") for r in rows]
        + [r.get("object", "") for r in rows]
        + [r.get("relation", "") for r in rows]
    )
    prefixes_used = {get_prefix(c) for c in all_curies if c and ":" in c}
    unknown_prefixes = prefixes_used - registered_prefixes
    if unknown_prefixes:
        findings.append(Finding("WARNING", "Prefix",
                                f"Unregistered prefixes in edges: {sorted(unknown_prefixes)}"))
    else:
        findings.append(Finding("INFO", "Prefix", "All edge prefixes registered"))

    return findings


def check_edges(path: Path, max_rows: int, registered_prefixes: set,
                metpo_curies: set, verbose: bool) -> list:
    """Check edges from a file path."""
    findings = []
    if not path.exists():
        findings.append(Finding("ERROR", "KGX", f"edges.tsv not found: {path}"))
        return findings
    rows = list(iter_tsv(path, max_rows))
    return check_edges_rows(rows, max_rows, registered_prefixes, metpo_curies, verbose)


# ── Mapping-file review ───────────────────────────────────────────────────────
# Curation artifacts under `mappings/` and `kg_microbe/transform_utils/*/mappings/`
# drive transform-side lookups and are also published upstream to MIM /
# CultureBotAI / CultureBotHT. They are reviewed with their own validators
# because they are not KGX nodes/edges files.

MAPPINGS_DIR_REPO = REPO_ROOT / "mappings"
MAPPINGS_DIR_METATRAITS = REPO_ROOT / "kg_microbe" / "transform_utils" / "metatraits" / "mappings"

# Canonical mapping schema shared across the metatraits curation TSVs
# (chemical, enzyme, metpo_alias, pathway, phenotype). Every row in a Group A
# file MUST have these columns; missing columns are an ERROR.
CANONICAL_MAPPING_COLS = {
    "subject_label",
    "subject_label_normalized",
    "object_id",
    "object_label",
    "object_source",
    "predicate_id",
    "confidence",
    "mapping_justification",
    "curator",
    "source_dataset",
    "notes",
    "verified_date",
}

# Files known to follow CANONICAL_MAPPING_COLS (Group A).
# Maps filename → directory ('metatraits' or 'repo'). The metatraits group
# lives under kg_microbe/transform_utils/metatraits/mappings/; the repo group
# lives at the top-level mappings/.
GROUP_A_CANONICAL = {
    "chemical_mappings.tsv": "metatraits",
    "enzyme_mappings.tsv": "metatraits",
    "metpo_alias_mappings.tsv": "metatraits",
    "pathway_mappings.tsv": "metatraits",
    "phenotype_mappings.tsv": "metatraits",
    "isolation_source_to_ontology.tsv": "repo",
}

# Off-schema files with bespoke columns (Group B). Each gets its own validator.
GROUP_B_BESPOKE = {
    "enzyme_name_to_go.tsv": {"enzyme_name", "go_id", "go_label", "ec_number", "notes"},
    "special_chemical_mappings.tsv": {
        "trait_pattern", "chemical_name", "ontology_id",
        "ontology_name", "predicate", "category", "notes",
    },
}

# Allowed values for canonical confidence column.
CANONICAL_CONFIDENCE_VALUES = {"high", "medium", "low"}

# Allowed predicate prefixes in canonical mapping_justification / predicate_id.
ALLOWED_JUSTIFICATION_PREFIX = ("semapv:",)
ALLOWED_PREDICATE_ID_PREFIX = ("skos:",)


def _read_tsv_rows(path: Path, comment_prefix: str = None) -> tuple:
    """Return (header, rows) from a TSV. Skips lines beginning with comment_prefix.

    Used for both plain TSVs and SSSOM (which has `# curie_map:` YAML header).
    """
    if not path.exists():
        return None, []
    rows: list = []
    header: list = None
    opener = gzip.open if path.suffix == ".gz" else open
    mode = "rt" if path.suffix == ".gz" else "r"
    with opener(path, mode, encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f, delimiter="\t")
        for row in reader:
            if not row:
                continue
            if comment_prefix and row[0].startswith(comment_prefix):
                continue
            if header is None:
                header = row
                continue
            rows.append(dict(zip(header, row)))
    return header, rows


def _read_sssom_metadata(path: Path) -> dict:
    """Parse the YAML metadata block from an SSSOM TSV (lines starting with `#`)."""
    if not path.exists():
        return {}
    yaml_lines: list = []
    opener = gzip.open if path.suffix == ".gz" else open
    mode = "rt" if path.suffix == ".gz" else "r"
    with opener(path, mode, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.startswith("#"):
                break
            # Strip exactly the SSSOM "# " prefix (or just "#") so YAML indentation
            # is preserved. lstrip() would collapse the indented map entries under
            # `curie_map:` into a flat list, breaking the parse.
            if line.startswith("# "):
                yaml_lines.append(line[2:])
            else:
                yaml_lines.append(line[1:])
    if not yaml_lines:
        return {}
    try:
        return yaml.safe_load("".join(yaml_lines)) or {}
    except yaml.YAMLError:
        return {}


def check_canonical_mapping_file(path: Path, registered_prefixes: set,
                                 metpo_curies: set, ontology_ids: set,
                                 verbose: bool) -> tuple:
    """Validate a Group A canonical mapping TSV. Returns (findings, rows)."""
    findings: list = []
    header, rows = _read_tsv_rows(path)
    if header is None:
        findings.append(Finding("ERROR", "Mapping", f"file not found: {path}"))
        return findings, []
    if not rows:
        findings.append(Finding("WARNING", "Mapping", f"{path.name} is empty"))
        return findings, []

    # Schema: required columns
    missing = CANONICAL_MAPPING_COLS - set(header)
    if missing:
        findings.append(Finding("ERROR", "Mapping",
                                f"{path.name} missing canonical columns: {sorted(missing)}"))
    else:
        findings.append(Finding("INFO", "Mapping",
                                f"{path.name} canonical schema present ({len(rows)} rows)"))

    # Per-row checks
    bad_curies: list = []
    bad_pred: list = []
    bad_justification: list = []
    bad_confidence: list = []
    deprecated_targets: list = []
    unregistered_prefixes: dict = defaultdict(int)
    missing_metpo: list = []
    missing_ontology_ref: list = []
    blank_required: list = []

    for r in rows:
        subj = (r.get("subject_label") or "").strip()
        oid = (r.get("object_id") or "").strip()
        pred = (r.get("predicate_id") or "").strip()
        just = (r.get("mapping_justification") or "").strip()
        conf = (r.get("confidence") or "").strip().lower()

        # subject_label is always required.
        if not subj:
            blank_required.append(f"{path.name}: blank subject_label")
            continue

        # Rows with blank object_id are intentionally-unmapped curation
        # candidates (e.g. isolation_source residuals awaiting term mints).
        # Skip the per-row mapping checks for them — the unmapped state is
        # legal as long as object_id, object_label, predicate_id, etc. are
        # ALL blank (no half-populated rows).
        if not oid:
            for col in ("object_label", "object_source", "predicate_id",
                        "confidence", "mapping_justification"):
                if (r.get(col) or "").strip():
                    blank_required.append(
                        f"{path.name}: row for subject={subj!r} has blank object_id "
                        f"but non-blank {col}"
                    )
                    break
            continue

        # Mapped rows must have predicate_id + mapping_justification populated.
        for col in ("predicate_id", "mapping_justification"):
            if not (r.get(col) or "").strip():
                blank_required.append(
                    f"{path.name}: blank {col} for subject={subj!r} (object_id={oid})"
                )
                break

        if oid and not CURIE_RE.match(oid):
            bad_curies.append(f"{subj} → {oid}")
        if oid:
            prefix = get_prefix(oid)
            if prefix and prefix not in registered_prefixes:
                unregistered_prefixes[prefix] += 1
            # Deprecated biolink targets
            if oid in DEPRECATED_CATEGORIES:
                deprecated_targets.append(f"{subj} → {oid}")
            # METPO refs must exist
            if oid.startswith("METPO:") and metpo_curies and oid not in metpo_curies:
                missing_metpo.append(f"{subj} → {oid}")
            # Ontology-id resolvability against ontologies/nodes.tsv
            if ontology_ids and oid not in ontology_ids and not oid.startswith("kgmicrobe."):
                # only flag CHEBI/GO/EC/RO/UBERON/ENVO/HP/MONDO/PATO/PR/CL/FOODON/NCBITaxon
                if get_prefix(oid) in {"CHEBI", "GO", "EC", "RO", "UBERON", "ENVO",
                                       "HP", "MONDO", "PATO", "PR", "CL", "FOODON",
                                       "NCBITaxon", "OMP"}:
                    missing_ontology_ref.append(f"{subj} → {oid}")
        if pred and not pred.startswith(ALLOWED_PREDICATE_ID_PREFIX):
            bad_pred.append(f"{subj}: predicate_id={pred!r}")
        if just and not just.startswith(ALLOWED_JUSTIFICATION_PREFIX):
            bad_justification.append(f"{subj}: mapping_justification={just!r}")
        if conf and conf not in CANONICAL_CONFIDENCE_VALUES:
            bad_confidence.append(f"{subj}: confidence={conf!r}")

    if blank_required:
        findings.append(Finding("ERROR", "Mapping",
                                f"{path.name}: {len(blank_required)} rows with blank required field",
                                blank_required[:5] if verbose else []))
    if bad_curies:
        findings.append(Finding("ERROR", "Mapping",
                                f"{path.name}: {len(bad_curies)} non-CURIE object_id values",
                                bad_curies[:5] if verbose else []))
    if bad_pred:
        findings.append(Finding("WARNING", "Mapping",
                                f"{path.name}: {len(bad_pred)} predicate_id not in skos: namespace",
                                bad_pred[:5] if verbose else []))
    if bad_justification:
        findings.append(Finding("WARNING", "Mapping",
                                f"{path.name}: {len(bad_justification)} mapping_justification not in semapv:",
                                bad_justification[:5] if verbose else []))
    if bad_confidence:
        findings.append(Finding("WARNING", "Mapping",
                                f"{path.name}: {len(bad_confidence)} unknown confidence values",
                                bad_confidence[:5] if verbose else []))
    if deprecated_targets:
        findings.append(Finding("INFO", "Mapping",
                                f"{path.name}: {len(deprecated_targets)} rows target deprecated biolink classes",
                                deprecated_targets[:5] if verbose else []))
    if unregistered_prefixes:
        findings.append(Finding("WARNING", "Prefix",
                                f"{path.name}: unregistered object_id prefixes: "
                                f"{dict(unregistered_prefixes)}"))
    if missing_metpo:
        findings.append(Finding("WARNING", "METPO",
                                f"{path.name}: {len(missing_metpo)} METPO refs not in ontology output",
                                missing_metpo[:5] if verbose else []))
    if missing_ontology_ref:
        findings.append(Finding("WARNING", "Mapping",
                                f"{path.name}: {len(missing_ontology_ref)} object_ids not resolvable "
                                "in ontologies output (may indicate stale or upstream-only IDs)",
                                missing_ontology_ref[:5] if verbose else []))

    return findings, rows


def check_bespoke_mapping_file(path: Path, expected_cols: set, verbose: bool) -> tuple:
    """Group B: validate that bespoke-schema files have expected columns + plausible IDs."""
    findings: list = []
    header, rows = _read_tsv_rows(path)
    if header is None:
        findings.append(Finding("ERROR", "Mapping", f"file not found: {path}"))
        return findings, []
    if not rows:
        findings.append(Finding("WARNING", "Mapping", f"{path.name} is empty"))
        return findings, []
    missing = expected_cols - set(header)
    if missing:
        findings.append(Finding("ERROR", "Mapping",
                                f"{path.name} missing expected columns: {sorted(missing)}"))
    else:
        findings.append(Finding("INFO", "Mapping",
                                f"{path.name} bespoke schema present ({len(rows)} rows)"))

    # Common sense: any *_id column should look like a CURIE
    bad: list = []
    for r in rows:
        for col in ("go_id", "ontology_id"):
            v = (r.get(col) or "").strip()
            if v and not CURIE_RE.match(v):
                bad.append(f"{path.name}: {col}={v!r}")
    if bad:
        findings.append(Finding("ERROR", "Mapping",
                                f"{path.name}: {len(bad)} non-CURIE id values",
                                bad[:5] if verbose else []))

    return findings, rows


def check_unmapped_queue(path: Path, verbose: bool) -> tuple:
    """Validate the `mediadive_unmapped_ingredients_to_curate.tsv` queue."""
    findings: list = []
    header, rows = _read_tsv_rows(path)
    if header is None:
        findings.append(Finding("ERROR", "Mapping", f"file not found: {path}"))
        return findings, []
    expected = {"id", "preferred_term", "mapping_status", "occurrences"}
    missing = expected - set(header or [])
    if missing:
        findings.append(Finding("ERROR", "Mapping",
                                f"{path.name} missing expected columns: {sorted(missing)}"))
        return findings, rows
    statuses: dict = defaultdict(int)
    for r in rows:
        statuses[(r.get("mapping_status") or "").strip() or "BLANK"] += 1
    findings.append(Finding("INFO", "Mapping",
                            f"{path.name}: {len(rows)} rows; status counts: {dict(statuses)}"))
    return findings, rows


def check_culturebotai_reviewed(path: Path, verbose: bool) -> tuple:
    """Validate culturebotai_reviewed_ingredients.tsv (Group C audit)."""
    findings: list = []
    header, rows = _read_tsv_rows(path)
    if header is None:
        findings.append(Finding("INFO", "Mapping", f"{path.name} not present"))
        return findings, []
    expected = {"ingredient_name", "occurrence_count", "chebi_id", "mapping_status"}
    missing = expected - set(header or [])
    if missing:
        findings.append(Finding("WARNING", "Mapping",
                                f"{path.name} missing expected columns: {sorted(missing)}"))
    statuses: dict = defaultdict(int)
    bad_chebi: list = []
    for r in rows:
        statuses[(r.get("mapping_status") or "").strip() or "BLANK"] += 1
        cid = (r.get("chebi_id") or "").strip()
        if cid and not CURIE_RE.match(cid):
            bad_chebi.append(f"{r.get('ingredient_name')}: chebi_id={cid!r}")
    findings.append(Finding("INFO", "Mapping",
                            f"{path.name}: {len(rows)} rows; status counts: {dict(statuses)}"))
    if bad_chebi:
        findings.append(Finding("WARNING", "Mapping",
                                f"{path.name}: {len(bad_chebi)} non-CURIE chebi_id values",
                                bad_chebi[:5] if verbose else []))
    return findings, rows


def check_sssom_file(path: Path, registered_prefixes: set, verbose: bool) -> tuple:
    """Validate an SSSOM TSV: metadata block + per-row predicate/object format."""
    findings: list = []
    if not path.exists():
        findings.append(Finding("INFO", "Mapping", f"{path.name} not present"))
        return findings, []

    meta = _read_sssom_metadata(path)
    if not meta:
        findings.append(Finding("WARNING", "SSSOM",
                                f"{path.name}: missing or unparseable YAML metadata block"))
    else:
        # Required SSSOM fields per spec.
        required_meta = {"curie_map", "mapping_set_id"}
        missing_meta = required_meta - set(meta.keys())
        if missing_meta:
            findings.append(Finding("WARNING", "SSSOM",
                                    f"{path.name}: metadata missing required keys: "
                                    f"{sorted(missing_meta)}"))
        else:
            findings.append(Finding("INFO", "SSSOM",
                                    f"{path.name}: metadata block valid ({len(meta)} keys)"))

    header, rows = _read_tsv_rows(path, comment_prefix="#")
    if not rows:
        findings.append(Finding("WARNING", "SSSOM", f"{path.name}: no data rows"))
        return findings, []

    required_cols = {"subject_id", "subject_label", "predicate_id", "object_id",
                     "mapping_justification"}
    missing_cols = required_cols - set(header or [])
    if missing_cols:
        findings.append(Finding("ERROR", "SSSOM",
                                f"{path.name}: missing required columns {sorted(missing_cols)}"))
        return findings, rows

    bad_pred: list = []
    bad_obj: list = []
    bad_subj: list = []
    bad_just: list = []
    for r in rows:
        sid = (r.get("subject_id") or "").strip()
        oid = (r.get("object_id") or "").strip()
        pid = (r.get("predicate_id") or "").strip()
        jst = (r.get("mapping_justification") or "").strip()
        if sid and not CURIE_RE.match(sid):
            bad_subj.append(sid)
        if oid and not CURIE_RE.match(oid):
            bad_obj.append(oid)
        if pid and not pid.startswith(("skos:", "owl:", "rdfs:")):
            bad_pred.append(pid)
        if jst and not jst.startswith("semapv:"):
            bad_just.append(jst)

    if bad_subj:
        findings.append(Finding("ERROR", "SSSOM",
                                f"{path.name}: {len(bad_subj)} non-CURIE subject_id",
                                bad_subj[:5] if verbose else []))
    if bad_obj:
        findings.append(Finding("ERROR", "SSSOM",
                                f"{path.name}: {len(bad_obj)} non-CURIE object_id",
                                bad_obj[:5] if verbose else []))
    if bad_pred:
        findings.append(Finding("WARNING", "SSSOM",
                                f"{path.name}: {len(bad_pred)} predicate_id outside skos/owl/rdfs",
                                bad_pred[:5] if verbose else []))
    if bad_just:
        findings.append(Finding("WARNING", "SSSOM",
                                f"{path.name}: {len(bad_just)} mapping_justification outside semapv:",
                                bad_just[:5] if verbose else []))

    findings.append(Finding("INFO", "SSSOM",
                            f"{path.name}: {len(rows)} rows validated"))
    return findings, rows


def load_ontology_ids(max_rows: int = 0) -> set:
    """Load all node IDs from data/transformed/ontologies/*.tsv for cross-file checks."""
    ids: set = set()
    if not ONTOLOGIES_DIR.exists():
        return ids
    for path in ONTOLOGIES_DIR.glob("*_nodes.tsv"):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                reader = csv.DictReader(f, delimiter="\t")
                for r in reader:
                    nid = (r.get("id") or "").strip()
                    if nid:
                        ids.add(nid)
        except Exception:
            continue
    return ids


def cross_file_consistency(canonical_rows_by_file: dict, verbose: bool) -> list:
    """Same subject_label across canonical files mapping to different object_ids."""
    findings: list = []
    label_to_targets: dict = defaultdict(set)
    label_to_files: dict = defaultdict(set)
    for fname, rows in canonical_rows_by_file.items():
        for r in rows:
            label = (r.get("subject_label") or "").strip().lower()
            obj = (r.get("object_id") or "").strip()
            if label and obj:
                label_to_targets[label].add(obj)
                label_to_files[label].add(fname)

    conflicts: list = []
    for label, targets in label_to_targets.items():
        if len(targets) > 1:
            conflicts.append((label, sorted(targets), sorted(label_to_files[label])))

    if conflicts:
        examples = [f"{label!r} → {targets} in {files}"
                    for label, targets, files in conflicts[:5]]
        findings.append(Finding("WARNING", "Mapping",
                                f"{len(conflicts)} subject_labels mapped to >1 object_id "
                                "across canonical files",
                                examples if verbose else []))
    else:
        findings.append(Finding("INFO", "Mapping",
                                "No cross-file subject_label → object_id conflicts"))
    return findings


def review_mappings(verbose: bool, registered_prefixes: set, metpo_curies: set) -> dict:
    """Run all mapping-file validators and return a unified result dict.

    Result shape mirrors review_transform but uses 'mappings' as the section key:
    {
      "name": "mappings",
      "nodes": [Finding...],   # canonical + bespoke + queue + sssom
      "edges": [Finding...],   # cross-file consistency + curation report
      "errors": int,
      "warnings": int,
      "curation_report": str,  # markdown body for curation upgrade section
    }
    """
    result = {"name": "mappings", "nodes": [], "edges": [], "errors": 0, "warnings": 0}
    ontology_ids = load_ontology_ids()
    canonical_rows_by_file: dict = {}

    # Group A: canonical mapping files
    for fname, location in sorted(GROUP_A_CANONICAL.items()):
        base = MAPPINGS_DIR_METATRAITS if location == "metatraits" else MAPPINGS_DIR_REPO
        path = base / fname
        if not path.exists():
            result["nodes"].append(Finding("INFO", "Mapping", f"{fname} not present"))
            continue
        findings, rows = check_canonical_mapping_file(
            path, registered_prefixes, metpo_curies, ontology_ids, verbose
        )
        result["nodes"].extend(findings)
        canonical_rows_by_file[fname] = rows

    # Group B: bespoke schema files
    for fname, expected in GROUP_B_BESPOKE.items():
        path = MAPPINGS_DIR_METATRAITS / fname
        if not path.exists():
            result["nodes"].append(Finding("INFO", "Mapping", f"{fname} not present"))
            continue
        findings, _ = check_bespoke_mapping_file(path, expected, verbose)
        result["nodes"].extend(findings)

    # Group C: queues / audit / proposals (under repo /mappings/)
    queue_path = MAPPINGS_DIR_REPO / "mediadive_unmapped_ingredients_to_curate.tsv"
    f, queue_rows = check_unmapped_queue(queue_path, verbose)
    result["nodes"].extend(f)

    cb_path = MAPPINGS_DIR_REPO / "culturebotai_reviewed_ingredients.tsv"
    f, cb_rows = check_culturebotai_reviewed(cb_path, verbose)
    result["nodes"].extend(f)

    # Group D: SSSOM
    sssom_path = MAPPINGS_DIR_REPO / "ingredient_mappings.sssom.tsv"
    f, _ = check_sssom_file(sssom_path, registered_prefixes, verbose)
    result["nodes"].extend(f)

    # Cross-file consistency
    result["edges"].extend(cross_file_consistency(canonical_rows_by_file, verbose))

    # Build curation upgrade report
    result["curation_report"] = build_curation_report(
        canonical_rows_by_file, queue_rows, cb_rows, ontology_ids
    )

    # Tally
    for f in result["nodes"] + result["edges"]:
        if f.severity == "ERROR":
            result["errors"] += 1
        elif f.severity == "WARNING":
            result["warnings"] += 1
    return result


def build_curation_report(canonical_rows_by_file: dict, queue_rows: list,
                          cb_rows: list, ontology_ids: set) -> str:
    """Build a markdown report actionable for upstream curation repos.

    Sections:
      1. Top unmapped ingredients (mediadive queue) by occurrence
      2. Cross-file conflicts (same subject_label, different object_id)
      3. Object IDs not resolvable in ontologies output
      4. Low-confidence canonical rows
      5. Prefix normalization candidates
      6. CultureBotAI review queue summary
    """
    lines: list = ["## Curation upgrade report",
                   "_Targets: CultureBotAI / MIM / CultureBotHT_", ""]

    # 1. Top unmapped queue
    lines.append("### 1. Top unmapped MediaDive ingredients (by occurrence)")
    if queue_rows:
        unmapped = [r for r in queue_rows
                    if (r.get("mapping_status") or "").strip().upper() == "UNMAPPED"]

        def _occ(r):
            try:
                return int((r.get("occurrences") or "0").strip() or "0")
            except ValueError:
                return 0

        unmapped.sort(key=_occ, reverse=True)
        if unmapped:
            lines.append("| ingredient | occurrences | mediadive id | parent ingredient |")
            lines.append("|---|---:|---|---|")
            for r in unmapped[:25]:
                lines.append(
                    f"| {r.get('preferred_term', '').strip()} "
                    f"| {_occ(r)} "
                    f"| {r.get('id', '').strip()} "
                    f"| {r.get('parent_ingredient', '').strip() or '—'} |"
                )
        else:
            lines.append("_All queue rows are MAPPED._")
    else:
        lines.append("_Queue file absent._")
    lines.append("")

    # 2. Conflicts
    label_to_targets: dict = defaultdict(set)
    label_to_files: dict = defaultdict(set)
    for fname, rows in canonical_rows_by_file.items():
        for r in rows:
            label = (r.get("subject_label") or "").strip().lower()
            obj = (r.get("object_id") or "").strip()
            if label and obj:
                label_to_targets[label].add(obj)
                label_to_files[label].add(fname)
    conflicts = [(label, targets, label_to_files[label])
                 for label, targets in label_to_targets.items() if len(targets) > 1]
    lines.append("### 2. Cross-file mapping conflicts")
    if conflicts:
        lines.append("| subject_label | object_ids | files |")
        lines.append("|---|---|---|")
        for label, targets, files in sorted(conflicts):
            lines.append(f"| {label} | {', '.join(sorted(targets))} "
                         f"| {', '.join(sorted(files))} |")
    else:
        lines.append("_No conflicts detected._")
    lines.append("")

    # 3. Broken refs
    broken: list = []
    if ontology_ids:
        watched_prefixes = {"CHEBI", "GO", "EC", "RO", "UBERON", "ENVO", "HP",
                            "MONDO", "PATO", "PR", "CL", "FOODON", "NCBITaxon", "OMP"}
        for fname, rows in canonical_rows_by_file.items():
            for r in rows:
                oid = (r.get("object_id") or "").strip()
                if not oid:
                    continue
                if get_prefix(oid) in watched_prefixes and oid not in ontology_ids:
                    broken.append((fname, r.get("subject_label", ""), oid))
    lines.append("### 3. Object IDs not resolvable in ontologies output")
    if broken:
        lines.append("| file | subject_label | object_id |")
        lines.append("|---|---|---|")
        for fname, label, oid in broken[:50]:
            lines.append(f"| {fname} | {label} | {oid} |")
        if len(broken) > 50:
            lines.append(f"_…and {len(broken) - 50} more._")
    else:
        lines.append("_All object IDs resolvable (or ontology output not loaded)._")
    lines.append("")

    # 4. Low-confidence
    low_conf: list = []
    for fname, rows in canonical_rows_by_file.items():
        for r in rows:
            conf = (r.get("confidence") or "").strip().lower()
            if conf and conf != "high":
                low_conf.append((fname, r.get("subject_label", ""),
                                 r.get("object_id", ""), conf))
    lines.append("### 4. Low-confidence canonical rows")
    if low_conf:
        lines.append("| file | subject_label | object_id | confidence |")
        lines.append("|---|---|---|---|")
        for fname, label, oid, conf in low_conf[:50]:
            lines.append(f"| {fname} | {label} | {oid} | {conf} |")
    else:
        lines.append("_All canonical rows are high-confidence._")
    lines.append("")

    # 5. Prefix normalization candidates
    aliases = {
        "PUBCHEM.COMPOUND": "pubchem.compound",
        "PubChem": "pubchem.compound",
        "CAS-RN": "cas",
        "Cas-rn": "cas",
    }
    prefix_hits: dict = defaultdict(int)
    for fname, rows in canonical_rows_by_file.items():
        for r in rows:
            oid = (r.get("object_id") or "").strip()
            p = get_prefix(oid)
            if p in aliases:
                prefix_hits[(fname, p, aliases[p])] += 1
    lines.append("### 5. Prefix normalization candidates")
    if prefix_hits:
        lines.append("| file | observed prefix | canonical prefix | rows |")
        lines.append("|---|---|---|---:|")
        for (fname, observed, canonical), n in sorted(prefix_hits.items()):
            lines.append(f"| {fname} | {observed} | {canonical} | {n} |")
    else:
        lines.append("_No prefix aliasing observed in canonical files._")
    lines.append("")

    # 6. CultureBotAI summary
    lines.append("### 6. CultureBotAI ingredient review queue")
    if cb_rows:
        statuses: dict = defaultdict(int)
        for r in cb_rows:
            statuses[(r.get("mapping_status") or "").strip() or "BLANK"] += 1
        lines.append("| status | count |")
        lines.append("|---|---:|")
        for status, n in sorted(statuses.items(), key=lambda x: -x[1]):
            lines.append(f"| {status} | {n} |")
    else:
        lines.append("_culturebotai_reviewed_ingredients.tsv not present._")
    lines.append("")

    return "\n".join(lines)


# ── Main review ───────────────────────────────────────────────────────────────
def _tally(result: dict) -> dict:
    """Count errors and warnings in result findings."""
    for f in result["nodes"] + result["edges"]:
        if f.severity == "ERROR":
            result["errors"] += 1
        elif f.severity == "WARNING":
            result["warnings"] += 1
    return result


def _record_coverage(result: dict, max_rows: int, nodes_sampled: int, nodes_total: int,
                     edges_sampled: int, edges_total: int) -> None:
    """Attach per-file and aggregate sampling coverage metadata to a transform review result."""
    rows_sampled = nodes_sampled + edges_sampled
    rows_total = nodes_total + edges_total
    nodes_pct = round((nodes_sampled / nodes_total * 100.0) if nodes_total else 100.0, 2)
    edges_pct = round((edges_sampled / edges_total * 100.0) if edges_total else 100.0, 2)
    result["max_rows"] = max_rows
    result["nodes_sampled"] = nodes_sampled
    result["nodes_total"] = nodes_total
    result["edges_sampled"] = edges_sampled
    result["edges_total"] = edges_total
    result["rows_sampled"] = rows_sampled
    result["rows_total"] = rows_total
    result["coverage_pct"] = round((rows_sampled / rows_total * 100.0) if rows_total else 100.0, 2)
    result["coverage"] = {
        "nodes": {
            "rows_sampled": nodes_sampled,
            "rows_total": nodes_total,
            "coverage_pct": nodes_pct,
            "max_rows": max_rows,
        },
        "edges": {
            "rows_sampled": edges_sampled,
            "rows_total": edges_total,
            "coverage_pct": edges_pct,
            "max_rows": max_rows,
        },
    }


def _count_physical_data_rows(path: Path) -> int:
    """Count non-empty data rows after the header without parsing malformed tail cells."""
    opener = gzip.open if path.suffix == ".gz" else open
    mode = "rt" if path.suffix == ".gz" else "r"
    try:
        with opener(path, mode, encoding="utf-8", errors="replace") as f:
            non_empty = sum(1 for line in f if line.strip())
        return max(0, non_empty - 1)
    except OSError:
        return 0


def review_transform(name: str, transform_dir: Path, max_rows: int,
                     registered_prefixes: set, metpo_curies: set,
                     verbose: bool, strict_kgx: bool = False) -> dict:
    """Review a single transform's nodes.tsv and edges.tsv."""
    result = {"name": name, "nodes": [], "edges": [], "errors": 0, "warnings": 0}

    # Special case: merged KG stored as merged-kg.tar.gz in data/merged/, with
    # merged-kg_{nodes,edges}.tsv at the archive root (per _rewrite_tarball in
    # kg_microbe/merge_utils/merge_kg.py, which uses arcname=f.name).
    tar_path = transform_dir / "merged-kg.tar.gz"
    if name == "merged" and tar_path.exists():
        nodes_rows, nodes_total = sample_tsv_from_tar(tar_path, "merged-kg_nodes.tsv", max_rows)
        edges_rows, edges_total = sample_tsv_from_tar(tar_path, "merged-kg_edges.tsv", max_rows)
        _record_coverage(result, max_rows, len(nodes_rows), nodes_total, len(edges_rows), edges_total)
        result["nodes"] = check_nodes_rows(
            nodes_rows, max_rows, registered_prefixes, metpo_curies, verbose, total_rows=nodes_total
        )
        result["edges"] = check_edges_rows(
            edges_rows, max_rows, registered_prefixes, metpo_curies, verbose, total_rows=edges_total
        )
        result["edges"].extend(check_domain_range(nodes_rows, edges_rows, verbose))
        if strict_kgx:
            # Strict validation runs against a loose TSV — extract if needed
            for kind, member in (("nodes", "merged-kg_nodes.tsv"), ("edges", "merged-kg_edges.tsv")):
                extracted = transform_dir / member
                if not extracted.exists():
                    with tarfile.open(tar_path, "r:gz") as tf:
                        tf.extract(member, transform_dir)
                result[kind].extend(run_kgx_strict(extracted, kind, max_rows))
        return _tally(result)

    nodes_path = transform_dir / "nodes.tsv"
    edges_path = transform_dir / "edges.tsv"

    # Also check for gzipped variants
    if not nodes_path.exists():
        nodes_path = transform_dir / "nodes.tsv.gz"
    if not edges_path.exists():
        edges_path = transform_dir / "edges.tsv.gz"

    # Handle ontologies transform: per-ontology files (*_nodes.tsv / *_edges.tsv).
    # Cross-file id overlap is expected here — each ontology's KGX output
    # includes imports/axiom-references from other ontologies (e.g. HP
    # references MONDO classes). These duplicates are resolved at merge
    # time, so for duplicate-id checking we dedupe by id across files.
    if not nodes_path.exists():
        per_ont_nodes = sorted(transform_dir.glob("*_nodes.tsv"))
        per_ont_edges = sorted(transform_dir.glob("*_edges.tsv"))
        if per_ont_nodes or per_ont_edges:
            all_node_rows, all_edge_rows = [], []
            seen_ids = set()
            nodes_total = edges_total = 0
            for p in per_ont_nodes:
                sampled_p, total_p = sample_tsv(p, max_rows)
                nodes_total += total_p
                for r in sampled_p:
                    nid = r.get("id", "")
                    if nid in seen_ids:
                        continue
                    seen_ids.add(nid)
                    all_node_rows.append(r)
            for p in per_ont_edges:
                sampled_p, total_p = sample_tsv(p, max_rows)
                edges_total += total_p
                all_edge_rows.extend(sampled_p)
            _record_coverage(result, max_rows, len(all_node_rows), max(len(all_node_rows), nodes_total), len(all_edge_rows), edges_total)
            result["nodes"] = check_nodes_rows(
                all_node_rows, max_rows, registered_prefixes, metpo_curies, verbose, total_rows=max(len(all_node_rows), nodes_total)
            )
            result["edges"] = check_edges_rows(
                all_edge_rows, max_rows, registered_prefixes, metpo_curies, verbose, total_rows=edges_total
            )
            result["edges"].extend(check_domain_range(all_node_rows, all_edge_rows, verbose))
            return _tally(result)
        # Empty directory (transform not run) — skip silently
        result["nodes"] = [Finding("INFO", "KGX", "No output files found (transform not run or no data)")]
        result["edges"] = []
        return result

    from kg_microbe.transform_utils.constants import MICROBEDECODER
    if name == MICROBEDECODER and nodes_path.exists():
        node_rows, shape_findings = read_microbedecoder_nodes(nodes_path, max_rows)
        if shape_findings:
            result["nodes"] = shape_findings
            return _tally(result)
        nodes_total = (
            _count_physical_data_rows(nodes_path)
            if (max_rows and len(node_rows) >= max_rows)
            else len(node_rows)
        )
    elif nodes_path.exists():
        node_rows, nodes_total = sample_tsv(nodes_path, max_rows)
    else:
        node_rows, nodes_total = [], 0
    edge_rows, edges_total = sample_tsv(edges_path, max_rows) if edges_path.exists() else ([], 0)
    _record_coverage(result, max_rows, len(node_rows), nodes_total, len(edge_rows), edges_total)
    result["nodes"] = (
        check_nodes_rows(node_rows, max_rows, registered_prefixes, metpo_curies, verbose, total_rows=nodes_total)
        if node_rows else [Finding("ERROR", "KGX", f"nodes.tsv not found: {nodes_path}")]
    )
    if name == MICROBEDECODER:
        result["nodes"].extend(check_microbedecoder_attribute_types(node_rows, verbose))
    result["edges"] = (
        check_edges_rows(edge_rows, max_rows, registered_prefixes, metpo_curies, verbose, total_rows=edges_total)
        if edge_rows else [Finding("ERROR", "KGX", f"edges.tsv not found: {edges_path}")]
    )
    result["edges"].extend(check_domain_range(node_rows, edge_rows, verbose))
    if strict_kgx:
        if nodes_path.exists():
            result["nodes"].extend(run_kgx_strict(nodes_path, "nodes", max_rows))
        if edges_path.exists():
            result["edges"].extend(run_kgx_strict(edges_path, "edges", max_rows))
    return _tally(result)


def format_text(results: list, format_md: bool = False) -> str:
    lines = []
    sep = "---" if not format_md else "---"
    header = "# KG-Microbe Knowledge Modeling Review" if format_md else "=== KG-Microbe Knowledge Modeling Review ==="
    lines.append(header)
    lines.append(f"Date: {date.today()}")
    lines.append("")

    total_errors = total_warnings = 0
    total_sampled = total_available = 0
    has_coverage = False

    for r in results:
        name = r["name"]
        lines.append(f"{'## ' if format_md else ''}Transform: {name}")
        if "nodes_total" in r:
            has_coverage = True
            ns, nt = r.get("nodes_sampled", 0), r.get("nodes_total", 0)
            es, et = r.get("edges_sampled", 0), r.get("edges_total", 0)
            npct = (ns / nt * 100.0) if nt else 100.0
            epct = (es / et * 100.0) if et else 100.0
            total_sampled += ns + es
            total_available += nt + et
            lines.append(f"  nodes.tsv (**sampled {ns:,} of {nt:,} rows ({npct:.1f}%)**)")
        else:
            lines.append("  nodes.tsv")
        for f in r["nodes"]:
            lines.append(str(f))
        if "edges_total" in r:
            lines.append(f"  edges.tsv (**sampled {es:,} of {et:,} rows ({epct:.1f}%)**)")
        else:
            lines.append("  edges.tsv")
        for f in r["edges"]:
            lines.append(str(f))
        lines.append("")
        total_errors += r["errors"]
        total_warnings += r["warnings"]

    lines.append(sep)
    lines.append(f"{'## ' if format_md else ''}Summary")
    lines.append(f"  Transforms reviewed: {len(results)}")
    if has_coverage:
        overall_pct = (total_sampled / total_available * 100.0) if total_available else 100.0
        lines.append(
            f"  Coverage:            **sampled {total_sampled:,} of {total_available:,} rows ({overall_pct:.1f}%)**"
        )
    lines.append(f"  Total ERRORs:        {total_errors}")
    lines.append(f"  Total WARNINGs:      {total_warnings}")
    if total_errors == 0 and total_warnings == 0:
        lines.append("  ✅ All checks passed")
    elif total_errors == 0:
        lines.append("  ⚠️  Warnings found — review before release")
    else:
        lines.append("  ❌ Errors found — fix before merge/release")

    return "\n".join(lines)


_KGX_MULTIVALUED_NODE_FIELDS = {"category", "synonym", "xref", "provided_by"}
_KGX_MULTIVALUED_EDGE_FIELDS = {"category", "publications", "provided_by"}


def _prepare_kgx_row(row: dict, multi_fields: set) -> dict:
    """Convert pipe-separated string fields to lists as kgx.Validator expects."""
    out = dict(row)
    for k in multi_fields:
        v = out.get(k)
        if isinstance(v, str) and v:
            out[k] = [x.strip() for x in v.split("|") if x.strip()]
    return out


def run_kgx_strict(path: Path, kind: str, max_rows: int) -> list:
    """Run authoritative KGX validation against a TSV using kgx.validator.

    Uses kgx's `Validator` on per-row dicts (analyse_node / analyse_edge).
    Returns aggregated Finding list. Only invoked under --strict-kgx because
    it's slower and requires the kgx package.
    """
    findings = []
    try:
        from kgx.validator import Validator  # lazy import
    except ImportError:
        findings.append(Finding("INFO", "KGX-strict",
                                "--strict-kgx requested but `kgx` package not installed"))
        return findings
    v = Validator()
    v.clear_errors()
    multi_fields = _KGX_MULTIVALUED_NODE_FIELDS if kind == "nodes" else _KGX_MULTIVALUED_EDGE_FIELDS
    sample_count = 0
    for row in iter_tsv(path, max_rows):
        prepared = _prepare_kgx_row(row, multi_fields)
        if kind == "nodes":
            v.analyse_node(prepared.get("id", ""), prepared)
        else:
            v.analyse_edge(prepared.get("subject", ""),
                           prepared.get("object", ""),
                           None, prepared)
        sample_count += 1

    # kgx Validator.get_errors() returns nested dict:
    #   {severity: {error_type: {message: [offending_ids]}}}
    err_tree = v.get_errors() or {}
    any_found = False
    for severity, types in err_tree.items():
        for err_type, msgs in (types or {}).items():
            # Aggregate across all messages under this (severity, error_type)
            total = sum(len(ids) for ids in msgs.values())
            if total == 0:
                continue
            any_found = True
            # Pick up to 3 example (message, id) pairs for context
            examples = []
            for msg, ids in msgs.items():
                for ident in ids[:2]:
                    examples.append(f"{msg} [{ident}]")
                    if len(examples) >= 3:
                        break
                if len(examples) >= 3:
                    break
            findings.append(Finding(
                "WARNING" if severity == "WARNING" else "ERROR",
                "KGX-strict",
                f"{total} {err_type} ({kind})",
                examples,
            ))
    if not any_found:
        findings.append(Finding("INFO", "KGX-strict",
                                f"kgx.Validator clean ({sample_count:,} {kind} rows)"))
    return findings


# Default source spec for the external kgxval tool. Overridable via the
# KGXVAL_SOURCE env var to a local checkout (path or `name @ file://…`) for
# offline / pinned runs.
KGXVAL_DEFAULT_SOURCE = "kgxval @ git+https://github.com/monarch-initiative/kgxval"


def _extract_tar_member(tar_path: Path, member_name: str, dest: Path) -> bool:
    """Extract a single member (root or nested under one top dir) to dest. True on success."""
    with tarfile.open(tar_path, "r:gz") as tf:
        member = None
        try:
            member = tf.getmember(member_name)
        except KeyError:
            for m in tf.getmembers():
                if m.name.endswith("/" + member_name) or m.name == member_name:
                    member = m
                    break
        if member is None:
            return False
        src = tf.extractfile(member)
        if src is None:
            return False
        with src, open(dest, "wb") as fdst:
            shutil.copyfileobj(src, fdst)
    return True


def _summarize_kgxval_csv(out_csv: Path) -> str:
    """Render kgxval's error CSV as a contextualized markdown section.

    Buckets BAD BIOLINK predicates into three groups so the report is
    honest about what is actionable:
      * METPO-native (``METPO:*``) — KG-Microbe emits these intentionally and
        maps them to biolink downstream; expected.
      * structural — ontology metamodel axioms (``rdfs:subPropertyOf``,
        ``owl:inverseOf``, ``rdf:type``) passed through by the ontologies
        transform; the built-in review already accepts them via
        ``STRUCTURAL_PREDICATES``, so they are expected too.
      * other — genuinely unknown predicates; the only actionable ones.
    Also surfaces the top BAD SUBJECT / BAD OBJECT domain/range violations.
    """
    by_type: dict = defaultdict(int)
    bad_biolink_metpo: set = set()
    bad_biolink_micro: set = set()
    bad_biolink_structural: set = set()
    bad_biolink_other: set = set()
    domain_range: dict = defaultdict(int)  # (predicate, error, actual_cats) -> count
    with open(out_csv, newline="") as fh:
        for row in csv.DictReader(fh):
            err = row.get("ERROR", "")
            pred = row.get("PREDICATE", "")
            by_type[err] += 1
            if err == "BAD BIOLINK":
                if pred.startswith("METPO:"):
                    bad_biolink_metpo.add(pred)
                elif pred in {"MICRO:0001206", "MICRO:0001215", "MICRO:0000065"}:
                    bad_biolink_micro.add(pred)
                elif pred in STRUCTURAL_PREDICATES:
                    bad_biolink_structural.add(pred)
                else:
                    bad_biolink_other.add(pred)
            elif err in ("BAD SUBJECT", "BAD OBJECT"):
                domain_range[(pred, err, row.get("ACTUAL_CATEGORIES", ""))] += 1

    lines = ["## KGXVal biolink validation",
             "",
             "_External check: [monarch-initiative/kgxval](https://github.com/monarch-initiative/kgxval) "
             "validates every unique (subject-category, object-category, predicate) signature against "
             "BMT's Biolink domain/range descendants._",
             "",
             "| Error type | distinct signatures |",
             "|---|---:|"]
    for etype in ("BAD BIOLINK", "BAD SUBJECT", "BAD OBJECT"):
        lines.append(f"| {etype} | {by_type.get(etype, 0)} |")
    lines.append("")
    lines.append(f"**BAD BIOLINK predicates:** {len(bad_biolink_metpo)} METPO-native + "
                 f"{len(bad_biolink_micro)} MICRO assay-native + "
                 f"{len(bad_biolink_structural)} structural "
                 "(expected project extensions, not strict Biolink passes; MICRO checked by typed assay rules; structural = ontology "
                 f"metamodel axioms accepted via STRUCTURAL_PREDICATES), "
                 f"**{len(bad_biolink_other)} actionable**.")
    if bad_biolink_structural:
        lines.append("")
        lines.append("Structural (expected): " + ", ".join(f"`{p}`" for p in sorted(bad_biolink_structural)))
    if bad_biolink_other:
        lines.append("")
        lines.append("Unknown predicates (actionable):")
        for p in sorted(bad_biolink_other)[:25]:
            lines.append(f"- `{p}`")
    if domain_range:
        lines.append("")
        lines.append("Top domain/range violations (predicate → offending actual categories):")
        lines.append("")
        lines.append("| predicate | error | actual categories | count |")
        lines.append("|---|---|---|---:|")
        for (pred, err, actual), cnt in sorted(domain_range.items(), key=lambda kv: -kv[1])[:20]:
            actual_disp = actual if actual else "_(no biolink category)_"
            lines.append(f"| `{pred}` | {err} | {actual_disp} | {cnt} |")
    return "\n".join(lines)


def run_kgxval_biolink_validation(merged_dir: Path) -> "str | None":
    """Run kgxval's biolink validation on the merged KG in an isolated uv env.

    kgxval requires Python >=3.13 and is not a kg-microbe dependency, so it runs
    via ``uv run --with``. Returns a markdown section for the report, or a short
    skipped/failed note (never raises) so the main review always completes.
    """
    tar_path = merged_dir / "merged-kg.tar.gz"
    if not tar_path.exists():
        print(f"  [kgxval] {tar_path} not found; skipping", file=sys.stderr)
        return "## KGXVal biolink validation\n\n_Skipped: merged-kg.tar.gz not found._"
    if shutil.which("uv") is None:
        print("  [kgxval] `uv` not on PATH; skipping (see https://docs.astral.sh/uv/)", file=sys.stderr)
        return "## KGXVal biolink validation\n\n_Skipped: `uv` not installed (needed to run the Python≥3.13 tool)._"

    driver = Path(__file__).parent / "kgxval_validate.py"
    source = os.environ.get("KGXVAL_SOURCE", KGXVAL_DEFAULT_SOURCE)
    # Everything below is wrapped so the pass truly never raises (a corrupt
    # tarball, a malformed CSV, or uv vanishing after the which() check must
    # degrade to a note, not abort the whole review).
    try:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            nodes_p, edges_p, out_csv = tdp / "nodes.tsv", tdp / "edges.tsv", tdp / "kgxval_errors.csv"
            for member, dest in (("merged-kg_nodes.tsv", nodes_p), ("merged-kg_edges.tsv", edges_p)):
                if not _extract_tar_member(tar_path, member, dest):
                    print(f"  [kgxval] {member} not in tarball; skipping", file=sys.stderr)
                    return f"## KGXVal biolink validation\n\n_Skipped: {member} not found in tarball._"
            # --no-project: ignore kg-microbe's poetry pyproject.toml (no [project]
            # table) so uv builds a clean ephemeral env for the py>=3.13 tool.
            cmd = ["uv", "run", "--no-project", "--python", "3.13", "--with", source,
                   "python", str(driver), str(nodes_p), str(edges_p), str(out_csv)]
            print("  [kgxval] running (first run compiles the env; may take a few min)...", file=sys.stderr)
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=7200)
            except subprocess.TimeoutExpired:
                return "## KGXVal biolink validation\n\n_Skipped: timed out after 2h._"
            if proc.stdout:
                print("  [kgxval] " + proc.stdout.strip().replace("\n", "\n  [kgxval] "), file=sys.stderr)
            if proc.returncode != 0:
                print(proc.stderr[-2000:], file=sys.stderr)
                # Strip backticks so the embedded stderr can't break the md fence.
                tail = proc.stderr[-1500:].replace("`", "'")
                return (f"## KGXVal biolink validation\n\n_Failed (exit {proc.returncode}). "
                        "Last stderr:_\n\n```\n" + tail + "\n```")
            return _summarize_kgxval_csv(out_csv)
    except Exception as e:  # noqa: BLE001 — never let the external tool abort the review
        print(f"  [kgxval] unexpected error: {e!r}", file=sys.stderr)
        return f"## KGXVal biolink validation\n\n_Skipped: unexpected error ({type(e).__name__})._"


def main():
    parser = argparse.ArgumentParser(description="KG-Microbe knowledge modeling review")
    parser.add_argument("--transform", help="Review specific transform (default: all)")
    parser.add_argument("--merged", action="store_true", help="Review merged KG instead of transforms")
    parser.add_argument("--format", choices=["text", "md", "json"], default="text")
    parser.add_argument("--verbose", action="store_true", help="Show example violations")
    parser.add_argument("--max-rows", type=int, default=100_000,
                        help="Max rows to sample per file (0=all)")
    parser.add_argument("--strict-kgx", action="store_true",
                        help="Additionally run kgx.validator.Validator (authoritative KGX spec check)")
    parser.add_argument("--mappings", action="store_true",
                        help="Review curation TSVs under mappings/ and "
                             "kg_microbe/transform_utils/*/mappings/ in addition to the "
                             "transform/merged scope. Adds canonical schema + SSSOM checks "
                             "and a curation upgrade report.")
    parser.add_argument("--mappings-only", action="store_true",
                        help="Run ONLY the mappings review (skip transform/merged review).")
    parser.add_argument("--no-save", action="store_true",
                        help="Skip writing a timestamped artifact under <skill>/reviews/")
    parser.add_argument("--kgxval", action="store_true",
                        help="Additionally run monarch-initiative/kgxval biolink domain/range "
                             "validation on the merged KG (requires --merged, `uv`, and network "
                             "for the Python>=3.13 tool). Appends a KGXVal section to the report.")
    args = parser.parse_args()

    if args.kgxval and not args.merged:
        print("  Error: --kgxval requires --merged (it validates the merged KG tarball).",
              file=sys.stderr)
        sys.exit(2)

    max_rows = args.max_rows  # 0 means unlimited (iter_tsv handles 0 as no limit)

    if args.merged and max_rows == 0:
        print(
            "  Note: --max-rows 0 with --merged scans all rows in the merged tarball "
            "(full 100% coverage required for release-gate signoff).",
            file=sys.stderr,
        )

    registered_prefixes = load_registered_prefixes()
    metpo_curies = load_metpo_curies()

    if BIOLINK_VERSION:
        print(f"  Biolink Model {BIOLINK_VERSION} loaded "
              f"({len(_BIOLINK_CATS)} categories, {len(_BIOLINK_PREDS)} predicates) "
              f"+ {len(KGMICROBE_EXTENSION_CATEGORIES)} KG-Microbe extensions",
              file=sys.stderr)
    else:
        print("  Warning: bmt unavailable — using fallback biolink set", file=sys.stderr)

    if metpo_curies:
        print(f"  Loaded {len(metpo_curies)} METPO CURIEs from ontologies output", file=sys.stderr)
    else:
        print("  Warning: No METPO CURIEs loaded (run ontologies transform first)", file=sys.stderr)

    results = []
    mappings_result: dict = None

    if args.mappings_only:
        targets: list = []
    elif args.merged:
        targets = [("merged", MERGED_DIR)]
    elif args.transform:
        targets = [(args.transform, TRANSFORMS_DIR / args.transform)]
    else:
        targets = sorted(
            [(d.name, d) for d in TRANSFORMS_DIR.iterdir() if d.is_dir()],
            key=lambda x: x[0],
        )

    for name, path in targets:
        print(f"  Reviewing {name}...", file=sys.stderr)
        result = review_transform(name, path, max_rows, registered_prefixes, metpo_curies,
                                  args.verbose, strict_kgx=args.strict_kgx)
        results.append(result)

    if args.mappings or args.mappings_only:
        print(f"  Reviewing mapping files...", file=sys.stderr)
        mappings_result = review_mappings(args.verbose, registered_prefixes, metpo_curies)
        results.append(mappings_result)

    if args.format == "json":
        # Serialize findings
        output = []
        for r in results:
            entry = {
                "transform": r["name"],
                "errors": r["errors"],
                "total_errors": r["errors"],
                "warnings": r["warnings"],
                "max_rows": r.get("max_rows", max_rows),
                "nodes_sampled": r.get("nodes_sampled"),
                "nodes_total": r.get("nodes_total"),
                "edges_sampled": r.get("edges_sampled"),
                "edges_total": r.get("edges_total"),
                "rows_sampled": r.get("rows_sampled"),
                "rows_total": r.get("rows_total"),
                "coverage_pct": r.get("coverage_pct"),
                "nodes": [{"severity": f.severity, "check": f.check, "message": f.message}
                          for f in r["nodes"]],
                "edges": [{"severity": f.severity, "check": f.check, "message": f.message}
                          for f in r["edges"]],
            }
            if r.get("curation_report"):
                entry["curation_report"] = r["curation_report"]
            output.append(entry)
        rendered = json.dumps(output, indent=2)
        ext = "json"
    elif args.format == "md":
        rendered = format_text(results, format_md=True)
        ext = "md"
    else:
        rendered = format_text(results, format_md=False)
        ext = "txt"

    # Append the curation upgrade report (markdown) when mappings were reviewed.
    # In text mode the markdown body is appended verbatim with a separator
    # banner so the artifact is still useful to humans / upstream curators.
    if mappings_result and mappings_result.get("curation_report"):
        if args.format in ("md", "text"):
            rendered += "\n\n" + mappings_result["curation_report"]

    # Append the external KGXVal biolink validation section when requested.
    # The section is markdown; it appends to md/text reports. For json output
    # it is saved as a sibling .md artifact and its path is noted on stderr.
    kgxval_md = None
    if args.kgxval:
        print("  Reviewing merged KG with kgxval (external Biolink validator)...", file=sys.stderr)
        kgxval_md = run_kgxval_biolink_validation(MERGED_DIR)
        if kgxval_md and args.format in ("md", "text"):
            rendered += "\n\n" + kgxval_md

    # Always state the external-validation status on a merged review, including
    # when it was not requested. The kg-release gate loads "the most recent
    # artifact" and blocks on `Total ERRORs > 0`; an artifact built without
    # --kgxval was structurally identical to one built with it, so the gate could
    # not tell that BMT-derived domain/range validation had been skipped, and a
    # release would trust the weaker review without saying so.
    if args.merged and args.format in ("md", "text"):
        if not args.kgxval:
            rendered += (
                "\n\n## KGXVal biolink validation\n\n"
                "**NOT RUN** — this review was produced without `--kgxval`, so the external "
                "BMT-derived domain/range validation "
                "([monarch-initiative/kgxval](https://github.com/monarch-initiative/kgxval)) "
                "did not run. The built-in `DomainRange` check is a maintained allowlist, not "
                "the published Biolink model. Re-run with `--kgxval` before relying on this "
                "artifact as a release gate.\n"
            )
        elif kgxval_md is None:
            rendered += (
                "\n\n## KGXVal biolink validation\n\n"
                "**REQUESTED BUT DID NOT COMPLETE** — `--kgxval` was passed but the external "
                "run produced no result (missing `uv`, offline, or a tool error). Treat this "
                "artifact as if the check had not run.\n"
            )

    print(rendered)
    if kgxval_md and args.format == "json" and not args.no_save:
        kgxval_path = _save_review_artifact(kgxval_md, "merged-kgxval", ext="md")
        print(f"  Saved kgxval section to {kgxval_path}", file=sys.stderr)

    if not args.no_save:
        if args.mappings_only:
            scope = "mappings"
        elif args.mappings:
            scope = (
                f"{args.transform or ('merged' if args.merged else 'all-transforms')}"
                "+mappings"
            )
        elif args.merged:
            scope = "merged"
        elif args.transform:
            scope = args.transform
        else:
            scope = "all-transforms"
        saved = _save_review_artifact(rendered, scope, ext=ext)
        print(f"  Saved review to {saved}", file=sys.stderr)


if __name__ == "__main__":
    main()
