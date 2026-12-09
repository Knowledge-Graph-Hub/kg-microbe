"""Regression checks for the original graph bytes used by source-only packaging (KG #2139)."""

import pytest

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from scripts.adhoc.archive_nested_material_source_2074 import stage_admitted_graph_member


def test_stage_uses_the_already_admitted_graph(tmp_path):
    """A matching copy passes and a same-size change after admission is refused."""
    guard = SourceAdmission()
    source = tmp_path / "nodes.tsv"
    source.write_bytes(b"id\nA\n")
    original = guard.capture(source)
    staged = stage_admitted_graph_member(guard, source, tmp_path / "first.tsv")
    assert staged == {**original, "rows": 1}
    source.write_bytes(b"id\nB\n")
    with pytest.raises(SourceFinalizationRequired, match="differs from the admitted source bytes"):
        stage_admitted_graph_member(guard, source, tmp_path / "second.tsv")
