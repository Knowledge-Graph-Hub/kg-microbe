"""Bind the closure calculation to the original bytes even when a source link changes during lookup."""

import hashlib

from scripts.adhoc import check_two_source_declarations_2053 as evidence


def test_nodes_link_substituted_only_during_read(tmp_path, monkeypatch):
    """Reopening the lexical name here would hide the missing original mixture declaration."""
    nodes = b"id\tname\tcategory\n"
    edges = b"subject\tpredicate\tobject\n"
    sample = {
        "mediadive_nodes": nodes + b"M\tmedia\tbiolink:NamedThing\n",
        "mediadive_edges": edges + b"M\tbiolink:subclass_of\tCHEBI:60004\n",
        "chebi_nodes": nodes + b"CHEBI:60004\tmixture\tbiolink:ChemicalEntity\n",
        "chebi_edges": edges,
    }
    paths = {}
    for role, data in sample.items():
        paths[role] = tmp_path / role
        paths[role].write_bytes(data)
    original = paths["mediadive_nodes"]
    link = tmp_path / "selected-nodes"
    link.symlink_to(original)
    paths["mediadive_nodes"] = link
    different = tmp_path / "other-nodes"
    different.write_bytes(sample["mediadive_nodes"] + sample["chebi_nodes"].split(b"\n", 1)[1])
    monkeypatch.setattr(evidence, "PINS", {k: hashlib.sha256(v).hexdigest() for k, v in sample.items()})
    capture = evidence.SourceAdmission.capture

    def swap_after_capture(self, path, **kwargs):
        if path == paths["mediadive_edges"]:
            link.unlink()
            link.symlink_to(original)
        result = capture(self, path, **kwargs)
        if path == link:
            link.unlink()
            link.symlink_to(different)
        return result

    monkeypatch.setattr(evidence.SourceAdmission, "capture", swap_after_capture)
    source = evidence.scan(paths)["by_added_graph_source"]
    assert source["mediadive"]["first_cumulative_unresolved"] == ["CHEBI:60004"]
    assert source["chebi"]["first_cumulative_unresolved"] == []
