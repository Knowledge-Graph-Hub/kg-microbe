"""Guard the reviewed species/member distinction in both resolver paths (#2132)."""

import gzip
import hashlib
import json
from pathlib import Path

import pytest

from kg_microbe.transform_utils.metatraits.metatraits import MetaTraitsTransform
from kg_microbe.transform_utils.metatraits_gtdb.metatraits_gtdb import (
    SUBJECT_POLICY,
    SUBJECT_POLICY_ROLE,
    SUBJECT_POLICY_SHA256,
    MetaTraitsGTDBTransform,
)

NAME = "Mesorhizobium australicum"
MEMBER = "RS_GCF_000230995.2"
STRAIN = "NCBITaxon:754035"
SOURCE = "GTDB:s__Mesorhizobium_australicum"


def resolver(tmp_path, rows):
    """Drive the production metadata reader and resolver without unrelated trait inputs."""
    policy = (Path(__file__).resolve().parents[1] / SUBJECT_POLICY).read_bytes()
    assert hashlib.sha256(policy).hexdigest() == SUBJECT_POLICY_SHA256
    assert SUBJECT_POLICY in MetaTraitsGTDBTransform.DATA_INPUTS
    assert SUBJECT_POLICY_ROLE in MetaTraitsGTDBTransform.REQUIRED_CONSUMED_INPUTS
    transform = MetaTraitsGTDBTransform.__new__(MetaTraitsGTDBTransform)
    transform.species_subject_rules = json.loads(policy)["species"]
    transform.gtdb_preferred_ncbi = {}
    transform.accession_to_gtdb_species = {}
    transform.input_base_dir = tmp_path
    folder = tmp_path / "gtdb"
    folder.mkdir()
    with gzip.open(folder / "bac120_metadata.tsv.gz", "wt") as out:
        out.write("accession\tgtdb_taxonomy\tncbi_taxid\tncbi_species_taxid\n")
        for accession, species, taxid, parent in rows:
            out.write(f"{accession}\td__B;p__P;c__C;o__O;f__F;g__G;s__{species}\t{taxid}\t{parent}\n")
    transform._load_gtdb_to_ncbi_mapping()
    return transform


def test_reviewed_member_stays_at_source_species_in_both_resolvers(tmp_path, monkeypatch):
    """Restore exactly the same conditioned subject in a native pool worker."""
    parent = resolver(tmp_path, [(MEMBER, NAME, "754035", "536018"), ("other", "Other taxon", "754035", "536018")])
    assert parent._search_ncbitaxon_by_label(NAME) == SOURCE
    assert parent._search_ncbitaxon_by_label("Other taxon") == STRAIN
    monkeypatch.setattr(MetaTraitsTransform, "_get_shared_init_data", lambda self: {})
    monkeypatch.setattr(MetaTraitsTransform, "_init_from_shared_data", lambda self, data: None)
    worker = MetaTraitsGTDBTransform.__new__(MetaTraitsGTDBTransform)
    worker.ncbitaxon_name_to_id = {}
    worker._init_from_shared_data(parent._get_shared_init_data())
    assert worker._search_ncbitaxon_by_label(NAME) == SOURCE
    assert worker._search_ncbitaxon_by_label("Other taxon") == STRAIN


@pytest.mark.parametrize("accession,parent", [(MEMBER, ""), (MEMBER, "999"), ("changed", "536018")])
def test_changed_member_evidence_is_held(tmp_path, accession, parent):
    """Neither a changed assembly nor an unverified species parent authorizes this route."""
    transform = resolver(tmp_path, [(accession, NAME, "754035", parent)])
    with pytest.raises(ValueError, match="member/parent evidence changed"):
        transform._search_ncbitaxon_by_label(NAME)


def test_conflicting_parent_and_changed_species_pick(tmp_path):
    """Conflicting evidence blocks the member, but a different valid resolver pick survives."""
    transform = resolver(
        tmp_path,
        [(MEMBER, NAME, "754035", "536018"), ("other", NAME, "754035", "999"), ("species", NAME, "536018", "536018")],
    )
    with pytest.raises(ValueError, match="member/parent evidence changed"):
        transform._search_ncbitaxon_by_label(NAME)
    transform.gtdb_preferred_ncbi[NAME] = "NCBITaxon:536018"
    assert transform._search_ncbitaxon_by_label(NAME) == "NCBITaxon:536018"


@pytest.mark.parametrize(
    "second_name,other_id,parent",
    [
        (NAME, "9999999", "9999999"),
        ("Other species", "754035", "536018"),
        (NAME, "754035", ""),
        (NAME, "", "536018"),
    ],
)
def test_all_declarations_of_the_reviewed_accession_must_agree(tmp_path, second_name, other_id, parent):
    """Even a row outside the selected species or member must agree on its exact assembly."""
    transform = resolver(tmp_path, [(MEMBER, NAME, "754035", "536018"), (MEMBER, second_name, other_id, parent)])
    with pytest.raises(ValueError, match="member/parent evidence changed"):
        transform._search_ncbitaxon_by_label(NAME)


def test_identical_declarations_of_the_versioned_accession_are_consistent(tmp_path):
    """Multiplicity of the same identity preserves the reviewed source scope."""
    row = (MEMBER, NAME, "754035", "536018")
    transform = resolver(tmp_path, [row, row])
    assert transform._search_ncbitaxon_by_label(NAME) == SOURCE
