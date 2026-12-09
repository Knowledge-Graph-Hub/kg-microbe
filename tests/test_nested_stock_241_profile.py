"""Check the ordinary registered stock-241 roster against the preceding version."""

from types import SimpleNamespace

import pytest

from kg_microbe.transform_utils.mediadive import input_manifest
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from scripts.adhoc.rehearse_nested_material_2074 import STOCK_241, V4, canary

V5 = "18b5119f0f931cad20a355cab334a1a7c8f17cf272145ae091350607e5635305"


def test_241_is_one_additional_registered_stock():
    """Reopen both physical versions and check every older declaration after isolating the new one."""
    newer = input_manifest.registered(V5)
    entry = newer["nested_stocks"].pop()
    assert (entry["source_id"], entry["native_owner"], entry["positions"]) == (
        "mediadive.solution:241",
        "MIM:0002999",
        170,
    )
    assert entry["same_name_source_ids"] == ["mediadive.solution:241"]
    assert entry["generic_label_disposition"] == "REJECTED_LABEL"
    assert newer["artifacts"].pop(entry["role"]) == {"filename": "stock-241-intake.json", "sha256": STOCK_241}
    assert newer == input_manifest.registered(V4)


def test_241_canary_refuses_a_different_predecessor(tmp_path):
    """Reject a stand-in before reading any graph or material evidence from it."""
    (tmp_path / "source_finalization.json").write_text("{}")
    with pytest.raises(SourceFinalizationRequired, match="different finalized 777"):
        canary(SimpleNamespace(source=tmp_path, stock=241))
