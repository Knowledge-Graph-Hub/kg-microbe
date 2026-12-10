"""Check that the private replay binds reported edge rows to the table digest (#2161)."""

import hashlib
import runpy
from pathlib import Path


def test_edge_table_replaced_after_read(tmp_path, monkeypatch):
    """A replacement table cannot supply the digest for rows from the first table."""
    root = Path(__file__).resolve().parents[1]
    read_graph = runpy.run_path(str(root / "scripts/adhoc/replay_repeated_api_panels_20261210.py"))["read_graph"]
    edges = tmp_path / "edges.tsv"
    before = b"subject\tobject\nexample:1\texample:A\n"
    after = b"subject\tobject\nexample:2\texample:B\n"
    edges.write_bytes(before)
    replacement = tmp_path / "replacement.tsv"
    replacement.write_bytes(after)
    (tmp_path / "nodes.tsv").write_bytes(b"id\nexample:A\n")
    original_read = Path.read_bytes

    def read_then_replace(path):
        """Read the original bytes, replace the pathname and return the snapshot."""
        data = original_read(path)
        if path == edges and replacement.exists():
            replacement.replace(edges)
        return data

    monkeypatch.setattr(Path, "read_bytes", read_then_replace)
    rows, digests = read_graph(tmp_path)
    assert rows == [{"subject": "example:1", "object": "example:A"}]
    assert digests["edges.tsv"] == hashlib.sha256(before).hexdigest()
    assert edges.read_bytes() == after
