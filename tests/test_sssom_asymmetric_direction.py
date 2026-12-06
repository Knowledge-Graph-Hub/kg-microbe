"""
Bind the promoted supported-only MIM set and unified artifact to their review.

The reviewed native export contains two broader form claims alongside exact
assertions. The unified pair projects four directed relations through explicit
CAS/local form identities, with both original row hashes retained. Legacy
asymmetric direction remains independently covered by
``tests/test_sssom_predicate_semantics.py``; source dates do not define direction.
"""

import gzip
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from unittest import TestCase

import yaml

from kg_microbe.utils.cas import invalid_cas_identifier
from kg_microbe.utils.chemical_mapping_utils import _iter_sssom_rows, read_predicate_semantics
from scripts.refresh_reviewed_mim import load_release_pin

REPO_ROOT = Path(__file__).resolve().parents[1]
SSSOM = REPO_ROOT / "mappings" / "ingredient_mappings.sssom.tsv"
UNIFIED = REPO_ROOT / "mappings" / "kgmicrobe_unified_entity_mappings.sssom.tsv.gz"
RELEASE_PIN = REPO_ROOT / "mappings" / "mim_reviewed_release.json"
PRIOR_CLAIMS = REPO_ROOT / "tests" / "resources" / "cas_mapping_promotion" / "prior_claims.tsv"
POTATO_SCOPE = REPO_ROOT / "tests" / "resources" / "mediadive" / "potato_scope.json"
P3556_SCOPE = REPO_ROOT / "tests" / "resources" / "mediadive" / "p3556_scope.json"
MATERIAL_ALIAS_SCOPE = REPO_ROOT / "tests" / "resources" / "mediadive" / "material_aliases_1262.json"
MATERIAL_ALIAS_REVIEW = REPO_ROOT / "mappings" / "mediadive_material_grounding_review.json"
CATALASE_SCOPE = REPO_ROOT / "tests" / "resources" / "mediadive" / "catalase_scope.json"

# Byte identities accepted together in the immutable-export promotion review.
# Updating a release requires reviewing both products, not regenerating these
# expectations from whichever files happen to be present in the checkout.
SOURCE_COMMIT = "865c13d8e6be03144d555babcc4e916ba98eef68"
MANIFEST_SHA256 = "686f09628ae60a102af2e7199bf366663d1c90fd2672aa6470a65ad388423579"
SUPPORTED_SHA256 = "e170af70812d976709b9792070ecb82c7c6559dc95dd8f2f17ae72ae1f682865"
UNIFIED_SHA256 = "2f538fa6d6e3ae9f5067b0f07ced70ec2a7a6d750d092f18346daa294f642afe"
CONSERVATIVE_WRITER_SHA256 = "b4a6b9d22aff75e88fa4b1d5370a1a76128d3f8e2ea8188c3c66a235c1408071"
RELEASE_PIN_SHA256 = "70d6558cb9a0f8f014e3205cf9afd2fedcbb90ef2587550d8ccad1b594666705"
PRIOR_CLAIMS_SHA256 = "629198d090f7e45f7f17ce97a124eb9cad879b0bb066930b11ea8cf80ce15b2c"
POTATO_SCOPE_SHA256 = "b4755925efe8cde9871569b047e28c185ac56e2cba6295fca20fef2901062723"
P3556_SCOPE_SHA256 = "7c06f4e2179356ddf1d917a6938cba5e3bdf6669f42a29019b93963e4a70646c"
MATERIAL_ALIAS_SCOPE_SHA256 = "e6db6174173a12101875104c33478f1868f4454ddd296db8e46b47ab6119f126"
MATERIAL_ALIAS_REVIEW_SHA256 = "b94ecaa4935082a6ed79faddfa448ed3a1768a858a572bc63306d20f43701e03"
CATALASE_SCOPE_SHA256 = "9508981c607e26e93747c7ef8fd939d6048bbbf398dbcf17a0ca299c2886823d"
P3556_REVIEWED_LABEL = (
    "[(2R)-3-hexadecanoyloxy-2-[(9E,12E)-octadeca-9,12-dienoyl]oxy-propyl] 2-(trimethylammonio)ethyl phosphate"
)


def _sha256(path):
    """Fingerprint required tracked artifacts without loading complete files."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _metadata(path):
    """Read only the leading SSSOM YAML metadata, including gzip artifacts."""
    opener = gzip.open if path.suffix == ".gz" else open
    header = []
    with opener(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if not line.startswith("#"):
                break
            header.append(line[1:].removeprefix(" "))
    return yaml.safe_load("".join(header))


def _row_key(row):
    """Retain every field for exact full-row multiplicity comparisons."""
    return tuple(sorted(row.items()))


class VendoredSetShapeTest(TestCase):
    """Require the reviewed exact/broader native product; missing tracked data must fail."""

    @classmethod
    def setUpClass(cls):
        """Read the small supported product and the independently committed pin."""
        cls.pin = load_release_pin(REPO_ROOT)
        cls.rows = list(_iter_sssom_rows(SSSOM))
        cls.metadata = _metadata(SSSOM)

    def test_supported_bytes_match_the_review_and_committed_pin(self):
        """Prevent a stale table, floating upstream export, or unreviewed repin."""
        self.assertEqual(self.pin["source_commit"], SOURCE_COMMIT)
        self.assertEqual(self.pin["manifest_sha256"], MANIFEST_SHA256)
        self.assertEqual(self.pin["files"][SSSOM.name], SUPPORTED_SHA256)
        self.assertEqual(_sha256(SSSOM), SUPPORTED_SHA256)

    def test_only_the_1723_supported_native_assertions_are_vendored(self):
        """Retain the December supported partition and its two directed broader claims."""
        self.assertEqual(
            Counter(row["predicate_id"] for row in self.rows), {"skos:exactMatch": 1721, "skos:broadMatch": 2}
        )
        self.assertTrue(all(re.fullmatch(r"MIM:[0-9]{7}", row["subject_id"]) for row in self.rows))
        self.assertTrue(all(row["subject_label"] and row["object_id"] for row in self.rows))
        self.assertEqual(len({row["subject_id"] for row in self.rows}), 1675)
        self.assertEqual(len({row["subject_label"] for row in self.rows}), 1675)

    def test_supported_header_declares_skos_and_the_reviewed_version(self):
        """Keep explicit SKOS direction and the native supported subset date."""
        self.assertEqual(read_predicate_semantics(SSSOM), "skos")
        self.assertEqual(self.metadata["predicate_semantics"], "skos")
        self.assertEqual(self.metadata["mapping_set_version"], "2026-11-01")
        self.assertEqual(
            self.metadata["mapping_set_id"],
            "https://w3id.org/sssom/mappings/culturebotai_mim_ingredient/reviewed-supported",
        )
        self.assertEqual(self.metadata["curie_map"]["skos"], "http://www.w3.org/2004/02/skos/core#")
        self.assertEqual(
            self.metadata["curie_map"]["MIM"],
            "https://culturebotai.github.io/MediaIngredientMech/ingredient/MIM_",
        )


class PromotedMappingPairTest(TestCase):
    """Protect the reviewed pair without claiming old transform outputs are fresh."""

    def test_both_production_artifacts_are_the_reviewed_pair(self):
        """A supported-only table cannot silently accompany an old unified seed."""
        pin = load_release_pin(REPO_ROOT)
        self.assertEqual(pin["source_commit"], SOURCE_COMMIT)
        self.assertEqual(pin["manifest_sha256"], MANIFEST_SHA256)
        self.assertEqual(pin["files"][SSSOM.name], SUPPORTED_SHA256)
        self.assertEqual(_sha256(SSSOM), SUPPORTED_SHA256)
        self.assertEqual(_sha256(UNIFIED), UNIFIED_SHA256)
        self.assertEqual(_sha256(RELEASE_PIN), RELEASE_PIN_SHA256)

    def test_prior_claim_fixture_is_fixed_before_candidate_reconstruction(self):
        """Keep the original CAS33 and native lexical controls, not candidate-derived rows."""
        self.assertEqual(_sha256(PRIOR_CLAIMS), PRIOR_CLAIMS_SHA256)
        rows = list(_iter_sssom_rows(PRIOR_CLAIMS))
        invalid = [row for row in rows if any(invalid_cas_identifier(row[key]) for key in ("subject_id", "object_id"))]
        lexical = [row for row in rows if row["mapping_justification"] == "semapv:LexicalMatching"]
        native_lexical = [row for row in lexical if row["source"] == "chebi_xrefs"]
        self.assertEqual(len(rows), 123)
        self.assertEqual(len({_row_key(row) for row in rows}), 123)
        self.assertTrue(all(len(row) == 13 for row in rows))
        self.assertEqual(len(invalid), 33)
        self.assertEqual(
            Counter((row["source"], row["predicate_id"]) for row in invalid),
            {("chebi_xrefs", "skos:exactMatch"): 32, ("mediadive_compounds", "skos:closeMatch"): 1},
        )
        self.assertEqual(len(native_lexical), 90)
        self.assertEqual(len({row["object_id"] for row in native_lexical}), 32)
        self.assertEqual(
            Counter(row["predicate_id"] for row in native_lexical),
            {"skos:exactMatch": 32, "skos:closeMatch": 58},
        )
        self.assertTrue(all(row["mapping_date"] == "2026-09-04" for row in rows))

    def test_unified_header_identifies_the_pinned_review_and_conservative_writer(self):
        """Bind the new review and actual writer while retaining historical unified version."""
        metadata = _metadata(UNIFIED)
        pin = load_release_pin(REPO_ROOT)
        self.assertEqual(metadata["mapping_tool"], "kg-microbe/scripts/mim_conservative_refresh.py")
        self.assertEqual(metadata["mapping_tool_version"], "sha256:" + CONSERVATIVE_WRITER_SHA256)
        self.assertEqual(
            metadata["mapping_set_description"],
            "Conservative MIM candidate; reviewed manifest sha256:" + pin["manifest_sha256"] + ".",
        )
        # The reviewed baseline had no asymmetric rows. The four new directed
        # relations require explicit SKOS semantics; legacy fixtures stay separate.
        self.assertEqual(
            metadata["curie_map"]["MIM"], "https://culturebotai.github.io/MediaIngredientMech/ingredient/MIM_"
        )
        self.assertEqual(metadata["predicate_semantics"], "skos")
        self.assertEqual(read_predicate_semantics(UNIFIED), "skos")
        # The unified version preserves historical baseline metadata. It must not
        # be fabricated as the supported product's November 1 subset date.
        self.assertEqual(metadata["mapping_set_version"], "2026-09-06")

    def test_unified_counts_and_native_categories_match_the_reviewed_candidate(self):
        """Stream counts, CAS endpoints and exact native provenance without another full scan."""
        entities = set()
        predicates = Counter()
        native_rows = Counter()
        self.assertEqual(_sha256(CATALASE_SCOPE), CATALASE_SCOPE_SHA256)
        catalase_originals = json.loads(CATALASE_SCOPE.read_text(encoding="utf-8"))["native_mapping_rows"]
        self.assertEqual(len(catalase_originals), 4)
        expected_related = Counter(
            _row_key(dict(row, predicate_id="skos:relatedMatch", comment="native_authority_metadata_only"))
            for row in catalase_originals
        )
        observed_related = Counter()
        self.assertEqual(_sha256(POTATO_SCOPE), POTATO_SCOPE_SHA256)
        potato_claim = json.loads(POTATO_SCOPE.read_text(encoding="utf-8"))["mapping_claims"]["unified"]["row"]
        self.assertEqual(len(potato_claim), 13)
        held_potato_row = _row_key(potato_claim)
        retained_potato_claims = 0
        # Full original claims predate this candidate; only the reviewed native
        # object-label replacement is licensed on the four retained synonyms.
        self.assertEqual(_sha256(P3556_SCOPE), P3556_SCOPE_SHA256)
        p3556_fixture = json.loads(P3556_SCOPE.read_text(encoding="utf-8"))
        p3556_originals = [claim["row"] for claim in p3556_fixture["mapping_claims"] if claim["table"] == "unified"]
        self.assertEqual(len(p3556_originals), 7)
        self.assertTrue(all(len(row) == 13 and row["object_id"] == "CHEBI:86658" for row in p3556_originals))
        p3556_original_keys = {_row_key(row) for row in p3556_originals}
        self.assertEqual(len(p3556_original_keys), 7)
        p3556_structured = [row for row in p3556_originals if row["source"] == "native_ontology:chebi"]
        self.assertEqual(len(p3556_structured), 4)
        self.assertTrue(all(row["comment"] == "synonym" for row in p3556_structured))
        self.assertIn(
            P3556_REVIEWED_LABEL,
            {entry["val"] for entry in p3556_fixture["native_structure"][0]["node"]["meta"]["synonyms"]},
        )
        expected_p3556 = Counter(_row_key({**row, "object_label": P3556_REVIEWED_LABEL}) for row in p3556_structured)
        retained_p3556_originals = Counter()
        relabelled_p3556 = Counter()
        # Preserve all original fields and multiplicities for the finite
        # eleven-ID cohort: eight held pairs plus three unchanged controls.
        self.assertEqual(_sha256(MATERIAL_ALIAS_SCOPE), MATERIAL_ALIAS_SCOPE_SHA256)
        self.assertEqual(_sha256(MATERIAL_ALIAS_REVIEW), MATERIAL_ALIAS_REVIEW_SHA256)
        material_fixture = json.loads(MATERIAL_ALIAS_SCOPE.read_text(encoding="utf-8"))
        material_review = json.loads(MATERIAL_ALIAS_REVIEW.read_text(encoding="utf-8"))
        material_targets = {item["target_id"] for item in material_review["dispositions"]}
        self.assertEqual(len(material_targets), 8)
        material_controls = {"CHEBI:38161", "CHEBI:27407", "CHEBI:7070"}
        self.assertTrue(material_targets.isdisjoint(material_controls))
        material_cohort = material_targets | material_controls
        material_fields = set(material_review["baseline"]["fields"])
        self.assertEqual(len(material_fields), 13)
        material_originals = material_fixture["unified_target_rows"]
        self.assertEqual(len(material_originals), 133)
        self.assertEqual({item["row"]["object_id"] for item in material_originals}, material_cohort)
        self.assertTrue(all(set(item["row"]) == material_fields for item in material_originals))
        material_ordinals = {item["data_row_ordinal"]: item["row"] for item in material_originals}
        self.assertEqual(len(material_ordinals), 133)
        material_claims = material_review["historical_claims"]
        self.assertEqual(len(material_claims), 13)
        self.assertEqual(len({item["data_row_ordinal"] for item in material_claims}), 13)
        for claim in material_claims:
            self.assertEqual(set(claim["row"]), material_fields)
            self.assertEqual(material_ordinals[claim["data_row_ordinal"]], claim["row"])
            self.assertIn(claim["row"]["object_id"], material_targets)
            self.assertEqual(claim["row"]["predicate_id"], "skos:closeMatch")
            self.assertEqual(claim["row"]["comment"], "synonym")
        original_material_rows = Counter(_row_key(item["row"]) for item in material_originals)
        removed_material_rows = Counter(_row_key(item["row"]) for item in material_claims)
        self.assertFalse(removed_material_rows - original_material_rows)
        expected_material_rows = original_material_rows - removed_material_rows
        self.assertEqual(sum(expected_material_rows.values()), 120)
        expected_material_controls = Counter(
            _row_key(item["row"]) for item in material_originals if item["row"]["object_id"] in material_controls
        )
        self.assertEqual(sum(expected_material_controls.values()), 35)
        observed_material_rows = Counter()
        observed_material_controls = Counter()
        observed_material_declarations = Counter()
        prior_rows = list(_iter_sssom_rows(PRIOR_CLAIMS))
        prior_invalid = {
            _row_key(row)
            for row in prior_rows
            if any(invalid_cas_identifier(row[key]) for key in ("subject_id", "object_id"))
        }
        prior_lexical = {
            _row_key(row): row
            for row in prior_rows
            if row["source"] == "chebi_xrefs" and row["mapping_justification"] == "semapv:LexicalMatching"
        }
        targets = {row["object_id"] for row in prior_lexical.values()}
        # These 90 full lexical claims predate the candidate. Native evidence
        # adds only its reviewed source/date; no candidate rows seed expectations.
        expected_provenance = Counter(
            _row_key({**row, "source": "native_ontology:chebi", "mapping_date": "2026-09-24"})
            for row in prior_lexical.values()
        )
        retained_lexical = Counter()
        added_provenance = Counter()
        invalid_endpoints = Counter()
        retained_invalid = Counter()
        expected_native_rows = {
            ("MIM:0001728", "skos:exactMatch", "NCIT:C16883", "biolink:ChemicalEntity"): 1,
            ("kgm.name:mucin", "skos:exactMatch", "NCIT:C16883", "biolink:ChemicalEntity"): 1,
            ("kgm.name:mucus_glycoprotein", "skos:closeMatch", "NCIT:C16883", "biolink:ChemicalEntity"): 1,
            ("MIM:0002405", "skos:exactMatch", "NCIT:C71939", "biolink:Food"): 1,
            ("kgm.name:sugar", "skos:exactMatch", "NCIT:C71939", "biolink:Food"): 1,
        }
        rows = 0
        for row in _iter_sssom_rows(UNIFIED):
            rows += 1
            entities.add(row["object_id"])
            predicates[row["predicate_id"]] += 1
            if row["predicate_id"] == "skos:relatedMatch":
                observed_related[_row_key(row)] += 1
            if row["object_id"] in material_cohort:
                observed_material_rows[_row_key(row)] += 1
                if row["object_id"] in material_controls:
                    observed_material_controls[_row_key(row)] += 1
                if row["object_id"] in material_targets and row["comment"] == "canonical_name":
                    native = material_fixture["native_nodes"][row["object_id"]]
                    self.assertEqual(native["id"], row["object_id"])
                    self.assertEqual(row["subject_label"], native["name"])
                    self.assertEqual(row["object_label"], native["name"])
                    observed_material_declarations[row["object_id"]] += 1
            if row["object_id"] == potato_claim["object_id"] and _row_key(row) == held_potato_row:
                retained_potato_claims += 1
            if row["object_id"] == "CHEBI:86658":
                full_row = _row_key(row)
                if full_row in p3556_original_keys:
                    retained_p3556_originals[full_row] += 1
                if full_row in expected_p3556:
                    relabelled_p3556[full_row] += 1
            for key in ("subject_id", "object_id"):
                if invalid_cas_identifier(row[key]):
                    invalid_endpoints[(key, row[key])] += 1
            # Full-row counters retain duplicate multiplicity and extra fields.
            if row["object_id"] in targets or row["object_id"] == "cas:977046-75-5":
                full_row = _row_key(row)
                if full_row in prior_invalid:
                    retained_invalid[full_row] += 1
                if full_row in prior_lexical:
                    retained_lexical[full_row] += 1
                if row["object_id"] in targets and row["source"] == "native_ontology:chebi":
                    added_provenance[full_row] += 1
            if row["object_id"] in {"NCIT:C16883", "NCIT:C71939"}:
                native_rows[(row["subject_id"], row["predicate_id"], row["object_id"], row["object_category"])] += 1
        self.assertEqual(rows, 591882)
        self.assertEqual(len(entities), 120164)
        self.assertEqual(
            predicates,
            {"skos:exactMatch": 336003, "skos:closeMatch": 255871, "skos:broadMatch": 4, "skos:relatedMatch": 4},
        )
        self.assertEqual(predicates["skos:broadMatch"], 4)
        self.assertEqual(predicates["skos:narrowMatch"], 0)
        self.assertEqual(observed_related, expected_related)
        self.assertEqual(native_rows, expected_native_rows)
        self.assertFalse(invalid_endpoints)
        self.assertFalse(retained_invalid)
        self.assertEqual(retained_potato_claims, 0)
        self.assertFalse(retained_p3556_originals)
        self.assertEqual(relabelled_p3556, expected_p3556)
        self.assertEqual(observed_material_rows, expected_material_rows)
        self.assertEqual(observed_material_controls, expected_material_controls)
        self.assertEqual(observed_material_declarations, Counter({target: 1 for target in material_targets}))
        self.assertEqual(retained_lexical, Counter({key: 1 for key in prior_lexical}))
        self.assertEqual(added_provenance, expected_provenance)
