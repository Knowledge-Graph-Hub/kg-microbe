"""Select and interpret a versioned Boolean row from an official MetaTraits species TSV (#2174)."""

import gzip
import hashlib
import json
import os
import re
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

from kg_microbe.transform_utils.constants import KNOWLEDGE_LEVEL_NOT_PROVIDED, PREDICTION

FORMAT = "metatraits_species_boolean_tsv_v1"
COLUMNS = (
    "taxon_id taxon_name trait_name unit database_count total_observations consensus_value "
    "consensus_count consensus_percentage minimum median mean maximum discrete_values databases "
    "group_1 group_2 ontology_ids taxon_lineage"
).split()
# Exact provider labels whose trait assignments are made by the Traitar prediction model.
PREDICTORS = {"Traitar:proGenomes3", "Traitar:SPIREv1"}
MISSING_VERSIONS = {
    "",
    "-",
    ".",
    "na",
    "n/a",
    "nan",
    "none",
    "null",
    "unknown",
    "unversioned",
    "missing",
    "not provided",
    "not available",
}


def _pairs(cell):
    """Read the ordered source pairs, rejecting duplicate or incomplete entries."""
    pairs = {}
    for item in cell.split(";"):
        name, separator, value = item.partition("=")
        if not separator or not name or not value or name in pairs or "=" in value:
            raise ValueError("Missing or ambiguous MetaTraits source pair")
        pairs[name] = value
    return pairs


def _interpret(row, taxonomy):
    """Use the consensus and version declarations from this single physical row."""
    fields = row.rstrip("\r\n").split("\t")
    if len(fields) != len(COLUMNS) or taxonomy not in {"ncbi", "gtdb"}:
        raise ValueError("Invalid MetaTraits species row")
    data = dict(zip(COLUMNS, fields, strict=True))
    sign = data["consensus_value"]
    if data["unit"] != "boolean" or sign not in {"true", "false"}:
        raise ValueError("Selection must have an explicit Boolean consensus")
    if taxonomy == "ncbi" and not re.fullmatch(r"[1-9][0-9]*", data["taxon_id"]):
        raise ValueError("Expected a positive NCBI taxonomy identifier")
    if not all(data[field].strip() for field in ("taxon_id", "taxon_name", "trait_name")):
        raise ValueError("Incomplete source identity")
    values = {key: int(value) for key, value in _pairs(data["discrete_values"]).items()}
    total = int(data["total_observations"])
    if (
        set(values) - {"true", "false"}
        or total <= 0
        or any(n <= 0 for n in values.values())
        or sum(values.values()) != total
        or values.get(sign, 0) != int(data["consensus_count"])
        or not values.get(sign)
    ):
        raise ValueError("Source count and sign disagree")
    if values[sign] <= total - values[sign]:
        raise ValueError("Selected row has no unique Boolean majority")
    try:
        percent = Decimal(data["consensus_percentage"])
    except InvalidOperation as error:
        raise ValueError("Invalid source consensus percentage") from error
    if not percent.is_finite() or not 0 <= percent <= 100:
        raise ValueError("Invalid source consensus percentage")
    # The public TSV can round the consensus percentage to a displayed decimal.
    derived = Decimal(100 * values[sign]) / total
    decimal_places = min(0, percent.as_tuple().exponent)
    if abs(percent - derived) > Decimal(1).scaleb(decimal_places) / 2:
        raise ValueError("Consensus percentage disagrees with the source counts")
    versions = _pairs(data["databases"])
    if (
        len(versions) != int(data["database_count"])
        or len(versions) > total
        or any(value.strip().casefold() in MISSING_VERSIONS for value in versions.values())
    ):
        raise ValueError("Incomplete source versions")
    predictors = set(versions) & PREDICTORS
    # No per-database frequencies are supplied. Only homogeneous classes have exact counts.
    prediction_count = total if len(predictors) == len(versions) else (0 if not predictors else None)
    evidence = {
        "taxon_id": data["taxon_id"],
        "databases": versions,
        "observations": total,
        "sign_counts": values,
        "verified_prediction_sources": sorted(predictors),
        "verified_prediction_count": prediction_count,
        "unclassified_count": total - prediction_count if prediction_count is not None else None,
    }
    positive = percent if sign == "true" else 100 - percent
    summary = {
        "name": data["trait_name"],
        "majority_label": f"{sign}: ({percent}%)",
        "percentages": {"true": float(positive), "false": float(100 - positive)},
        "num_observations": total,
    }
    return data["taxon_name"], summary, evidence


class VersionedSummary(dict):
    """Regular transform summary derived here from the same pinned provider row."""

    def __init__(self, summary, evidence, provenance):
        """Retain source identities for ordinary within-record evidence grouping."""
        super().__init__(summary, source_evidence=evidence, source_provenance=provenance)
        self.level = (
            PREDICTION
            if evidence["verified_prediction_count"] == evidence["observations"]
            else KNOWLEDGE_LEVEL_NOT_PROVIDED
        )


def decode_record(line, knowledge_source, *, selected=False):
    """Decode a legacy summary or derive the selected summary from its literal versioned source."""
    record = json.loads(line)
    if selected != (record.get("format") == FORMAT):
        raise ValueError("Versioned evidence must use its dedicated selected-source input")
    if not selected:
        return record, None
    taxonomy = {"infores:metatraits": "ncbi", "infores:gtdb-metatraits": "gtdb"}[knowledge_source]
    provenance = record["provenance"]
    row = record["row"]
    if (
        provenance["dataset"] != f"{taxonomy}_species_summary_all.tsv"
        or not re.fullmatch(r"[0-9a-f]{64}", provenance["uncompressed_sha256"])
        or provenance["row_sha256"] != hashlib.sha256(row.encode()).hexdigest()
        or type(provenance["line"]) is not int
        or provenance["line"] < 2
    ):
        raise ValueError("Wrong source identity for the selected MetaTraits row")
    name, summary, evidence = _interpret(row, taxonomy)
    if record["evidence"] != evidence:
        raise ValueError("Source classifications disagree with the selected versioned row")
    expected_taxon = f"NCBITaxon:{evidence['taxon_id']}" if taxonomy == "ncbi" else None
    return {"tax_name": name, "summaries": [VersionedSummary(summary, evidence, provenance)]}, expected_taxon


def select_summary(source: Path, expected_sha256: str, taxonomy: str, taxon_id: str, trait: str, output_dir: Path):
    """Select exactly one row and publish its replayable input after checking all consumed TSV bytes."""
    dataset = f"{taxonomy}_species_summary_all.tsv"
    if taxonomy not in {"ncbi", "gtdb"} or source.name not in {dataset, dataset + ".gz"}:
        raise ValueError("Expected the provider's taxonomy-specific species summary filename")
    digest = hashlib.sha256()
    selected = None
    opener = gzip.open if source.suffix == ".gz" else open
    with opener(source, "rb") as stream:
        header = stream.readline()
        if header.decode().rstrip("\r\n").split("\t") != COLUMNS:
            raise ValueError("Unexpected MetaTraits species table header")
        digest.update(header)
        wanted_taxon, wanted_trait = taxon_id.encode(), trait.encode()
        for number, raw in enumerate(stream, start=2):
            digest.update(raw)
            fields = raw.split(b"\t", 3)
            if len(fields) == 4 and fields[0] == wanted_taxon and fields[2] == wanted_trait:
                if selected is not None:
                    raise ValueError("Multiple rows match the selected taxon and trait")
                selected = number, raw
    if digest.hexdigest() != expected_sha256 or selected is None:
        raise ValueError("Input digest mismatch or selected source row absent")
    number, raw = selected
    row = raw.decode()
    _, _, evidence = _interpret(row, taxonomy)
    provenance = {
        "dataset": dataset,
        "uncompressed_sha256": expected_sha256,
        "line": number,
        "row_sha256": hashlib.sha256(raw).hexdigest(),
    }
    record = {"format": FORMAT, "provenance": provenance, "evidence": evidence, "row": row}
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / f"{taxonomy}_species_boolean_selected.jsonl"
    rivals = [output_dir / f"{taxonomy}_species_summary.jsonl{extension}" for extension in ("", ".gz")]
    if taxonomy == "ncbi":
        rivals.extend(
            output_dir / name for name in ("metatraits_species_summary.jsonl", "metatraits_species_summary.jsonl.gz")
        )
    if any(path.exists() for path in rivals):
        raise ValueError("Select a directory without an existing species summary snapshot")
    with tempfile.NamedTemporaryFile("w", dir=output_dir, encoding="utf-8") as staged:
        json.dump(record, staged, ensure_ascii=False, allow_nan=False)
        staged.write("\n")
        staged.flush()
        os.link(staged.name, target)
    return target
