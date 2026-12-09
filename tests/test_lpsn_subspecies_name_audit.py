"""Regressions for the archived GSS rank comparison (#2099, #2100, 2026-12-09)."""

import hashlib

import pytest

from scripts.adhoc import audit_lpsn_subspecies_names_20261209 as audit

GSS = b"\xef\xbb\xbfrecord_no,genus_name,sp_epithet,subsp_epithet\r\n37844,Rosenbergiella,epipactidis,japonica\r\n"
NODES = b"id\tcategory\tname\r\nlpsn:37844\tbiolink:OrganismTaxon\tRosenbergiella epipactidis japonica\r\n"
LABEL = "Rosenbergiella epipactidis subsp. japonica"


def _sources(directory):
    """Write a BOM-prefixed native GSS and a CRLF archived table with one real taxon."""
    gss = directory / "gss.csv"
    producer = directory / "lpsn" / "nodes.tsv"
    producer.parent.mkdir()
    gss.write_bytes(GSS)
    producer.write_bytes(NODES)
    return gss, producer


def test_reports_exact_original_bytes_after_path_replacement(tmp_path, monkeypatch):
    """Replace each path after the parser sees its first row, retaining the old open handle."""
    gss, producer = _sources(tmp_path)
    real_reader = audit.csv.DictReader
    paths = iter([gss, producer])

    def swapping_reader(*args, **kwargs):
        source = next(paths)
        for row in real_reader(*args, **kwargs):
            substitute = source.with_suffix(".new")
            substitute.write_bytes(b"unrelated replacement bytes\n")
            substitute.replace(source)
            yield row

    monkeypatch.setattr(audit.csv, "DictReader", swapping_reader)
    expected, gss_hash = audit.expected_names(gss, "37844", producer)
    summary = audit.compare(producer, expected)
    assert gss_hash == hashlib.sha256(GSS).hexdigest()
    assert summary["sha256"] == hashlib.sha256(NODES).hexdigest()
    assert summary["matched_ids"] == 1 and summary["candidate"] == LABEL
    assert summary["counts"] == {"unmarked_source_name": 1}
    assert gss.read_bytes() == producer.read_bytes() == b"unrelated replacement bytes\n"


@pytest.mark.parametrize("wrong", ["Rosenbergiella epipactidis japonica", "Rosenbergiella japonica subsp. epipactidis"])
def test_independently_checks_native_marked_name(tmp_path, monkeypatch, wrong):
    """The audit refuses an unmarked or reordered candidate even when its ID and category agree."""
    gss, producer = _sources(tmp_path)
    original = audit.LPSNTransform._make_node_row

    def malformed(writer, number, row):
        result = original(writer, number, row)
        result[writer.node_header.index("name")] = wrong
        return result

    monkeypatch.setattr(audit.LPSNTransform, "_make_node_row", malformed)
    with pytest.raises(ValueError, match="37844 differs from the native marked name"):
        audit.expected_names(gss, "37844", producer)
