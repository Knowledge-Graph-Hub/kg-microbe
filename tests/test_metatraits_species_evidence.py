"""Exercise version-bound Boolean selections across both normal trait writers (#2174)."""

import gzip
import hashlib
import json

import pytest
from click.testing import CliRunner

from kg_microbe.run import main
from kg_microbe.transform_utils.metatraits.metatraits import MetaTraitsTransform
from kg_microbe.transform_utils.metatraits.species_evidence import COLUMNS, decode_record, select_summary
from kg_microbe.transform_utils.metatraits_gtdb.metatraits_gtdb import MetaTraitsGTDBTransform
from tests.test_metatraits_indeterminate import NEGATIVE, POSITIVE, _input, _record, _run, _transform

PRED = "Traitar:proGenomes3=release-A"
UNKNOWN = "CultureDB=release-B"


def _table(tmp_path, taxonomy, sign="true", models=PRED, repeat=False, **changes):
    """Write a public-format signed source row and return its actual uncompressed digest."""
    name = _record()["tax_name"]
    trait = _record()["summaries"][0]["name"]
    fields = dict.fromkeys(COLUMNS, "NA")
    fields.update(
        taxon_id="1462",
        taxon_name=name,
        trait_name=trait,
        unit="boolean",
        database_count=str(len(models.split(";"))),
        total_observations="4",
        consensus_value=sign,
        consensus_count="3",
        consensus_percentage="75.0",
        discrete_values=("true=3;false=1" if sign == "true" else "true=1;false=3"),
        databases=models,
    )
    fields.update(changes)
    row = "\t".join(fields[k] for k in COLUMNS) + "\n"
    content = ("\t".join(COLUMNS) + "\n" + row * (2 if repeat else 1)).encode()
    path = tmp_path / f"{taxonomy}_species_summary_all.tsv.gz"
    path.write_bytes(gzip.compress(content))
    return path, hashlib.sha256(content).hexdigest(), fields


@pytest.mark.parametrize("taxonomy,transform_type", [("ncbi", MetaTraitsTransform), ("gtdb", MetaTraitsGTDBTransform)])
@pytest.mark.parametrize("mode", ["worker", "serial"])
@pytest.mark.parametrize("sign,predicate,pct", [("true", POSITIVE, "75.0"), ("false", NEGATIVE, "25.0")])
@pytest.mark.parametrize(
    "models,level,count",
    [(PRED, "prediction", 4), (UNKNOWN, "not_provided", 0), (PRED + ";" + UNKNOWN, "not_provided", None)],
)
def test_physical_selection_and_native_writer(
    tmp_path, monkeypatch, taxonomy, transform_type, mode, sign, predicate, pct, models, level, count
):
    """Propagate only the classification of this exact source row through both native writers."""
    path, digest, fields = _table(tmp_path, taxonomy, sign, models)
    raw = tmp_path / "raw"
    result = CliRunner().invoke(
        main,
        [
            "select-metatraits-boolean",
            "--source",
            str(path),
            "--sha256",
            digest,
            "--taxonomy",
            taxonomy,
            "--taxon-id",
            "1462",
            "--trait",
            fields["trait_name"],
            "-o",
            str(raw),
        ],
    )
    assert result.exit_code == 0, result.output
    target = raw / f"{taxonomy}_species_boolean_selected.jsonl"
    captured = json.loads(target.read_bytes())
    assert captured["provenance"]["uncompressed_sha256"] == digest
    assert captured["provenance"]["row_sha256"] == hashlib.sha256(captured["row"].encode()).hexdigest()
    assert captured["evidence"]["verified_prediction_count"] == count
    assert captured["evidence"]["databases"] == dict(item.split("=") for item in models.split(";"))
    transform, _ = _transform(tmp_path, monkeypatch, transform_type)
    transform._selected_species_boolean = True
    [edge] = _run(transform, mode, [target], tmp_path)
    assert (edge["predicate"], edge["has_percentage"], edge["knowledge_level"], edge["agent_type"]) == (
        predicate,
        pct,
        level,
        "automated_agent",
    )


@pytest.mark.parametrize(
    "variant",
    [
        "wrong digest",
        "duplicate",
        "wrong taxonomy",
        "wrong field",
        "bad counts",
        "missing version",
        "duplicate source",
        "ambiguous sign",
    ],
)
def test_selector_rejects_unbound_rows(tmp_path, variant):
    """Refuse invalid or ambiguous input before publishing a prepared record."""
    changes = {
        "bad counts": {"total_observations": "9"},
        "missing version": {"databases": "Traitar:SPIREv1=NA"},
        "duplicate source": {"databases": PRED + ";" + PRED},
        "ambiguous sign": {"consensus_value": "false", "consensus_count": "1", "consensus_percentage": "25"},
    }
    path, digest, fields = _table(tmp_path, "ncbi", repeat=variant == "duplicate", **changes.get(variant, {}))
    with pytest.raises(ValueError):
        select_summary(
            path,
            "0" * 64 if variant == "wrong digest" else digest,
            "gtdb" if variant == "wrong taxonomy" else "ncbi",
            "1462",
            "absent" if variant == "wrong field" else fields["trait_name"],
            tmp_path / "raw",
        )
    assert not (tmp_path / "raw").exists()


def test_consumer_checks_literal_source_and_protects_old_snapshot(tmp_path):
    """Reject a changed source line, evidence count, wrong taxonomy and pre-existing destination."""
    path, digest, fields = _table(tmp_path, "ncbi")
    target = select_summary(path, digest, "ncbi", "1462", fields["trait_name"], tmp_path)
    raw = target.read_bytes()
    entry = json.loads(raw)
    with pytest.raises(ValueError):
        decode_record(raw, "infores:gtdb-metatraits", selected=True)
    for change in ({"row": entry["row"] + " "}, {"evidence": {**entry["evidence"], "verified_prediction_count": 1}}):
        with pytest.raises(ValueError):
            decode_record(json.dumps({**entry, **change}), "infores:metatraits", selected=True)
    with pytest.raises(FileExistsError):
        select_summary(path, digest, "ncbi", "1462", fields["trait_name"], tmp_path)
    assert target.read_bytes() == raw


@pytest.mark.parametrize("mode", ["worker", "serial"])
def test_legacy_declared_hint_is_not_a_versioned_source(tmp_path, monkeypatch, mode):
    """An unversioned summary's arbitrary annotations cannot change the emitted knowledge level."""
    transform, _ = _transform(tmp_path, monkeypatch, MetaTraitsTransform)
    record = _record()
    record["summaries"][0].update(
        majority_label="true: (80%)", percentages={"true": 80}, level="prediction", is_ai=True, databases={PRED: 4}
    )
    [edge] = _run(transform, mode, [_input(tmp_path, record)], tmp_path)
    assert edge["knowledge_level"] == "not_provided"


@pytest.mark.parametrize("mode", ["serial", "worker"])
def test_versioned_ncbi_id_must_match_resolved_subject(tmp_path, monkeypatch, mode):
    """Do not attach a version-specific source to a different same-name taxon."""
    path, digest, fields = _table(tmp_path, "ncbi", taxon_id="99999")
    selected = select_summary(path, digest, "ncbi", "99999", fields["trait_name"], tmp_path / "raw")
    transform, _ = _transform(tmp_path, monkeypatch, MetaTraitsTransform)
    transform._selected_species_boolean = True
    with pytest.raises(ValueError, match="Resolved taxon"):
        _run(transform, mode, [selected], tmp_path)


@pytest.mark.parametrize("version", ["   ", " null ", "n/a", "NONE", "Unknown", "Unversioned", "-"])
def test_actual_selector_rejects_missing_predictor_version(tmp_path, version):
    """A named prediction source without a version cannot publish a selected record."""
    path, digest, fields = _table(tmp_path, "ncbi", databases="Traitar:proGenomes3=" + version)
    result = CliRunner().invoke(
        main,
        [
            "select-metatraits-boolean",
            "--source",
            str(path),
            "--sha256",
            digest,
            "--taxonomy",
            "ncbi",
            "--taxon-id",
            "1462",
            "--trait",
            fields["trait_name"],
            "-o",
            str(tmp_path / "raw"),
        ],
    )
    assert result.exit_code != 0 and "Incomplete source versions" in result.output
    assert not (tmp_path / "raw").exists()


def test_positive_percent_exponent_cannot_hide_disagreement_with_counts(tmp_path):
    """A declared 100 percent cannot validate an actual three-of-four majority."""
    path, digest, fields = _table(tmp_path, "ncbi", consensus_percentage="1e2")
    with pytest.raises(ValueError, match="percentage disagrees"):
        select_summary(path, digest, "ncbi", "1462", fields["trait_name"], tmp_path / "raw")
