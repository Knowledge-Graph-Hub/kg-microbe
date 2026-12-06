"""Exercise the restricted identifier product and its independent transport checker."""

import pytest

from kg_microbe import reviewed_ingredient_identifiers as ids
from kg_microbe.ingredient_identifier_sources import decision_rows, digest, verified_record_hashes
from kg_microbe.utils.ingredient_bundle_contract import canonical_json


def release(tmp_path, edit=None):
    """Create a tiny supported and withheld pair under the exact identifier column allowlist."""
    root = tmp_path / "ids"
    root.mkdir()
    h = "0" * 64
    i, j = "mediadive.ingredient:2439", "mediadive.ingredient:11"
    owner = "MIM.ingredient:0002858"
    rows = {
        "nodes.tsv": [
            (owner, "permanent_ingredient", "UNMAPPED"),
            (i, "reviewed_provider", ""),
            (j, "reviewed_provider", ""),
        ],
        "edges.tsv": [(i, "skos:exactMatch", owner)],
        "decisions.tsv": [
            (i, "SUPPORTED", owner, 5368, h, h, h, h, "f" * 64),
            (j, "WITHHOLD", "", 5118, h, h, h, h, "f" * 64),
        ],
        "occurrences.tsv": [(i, 44, 14, 4, h, h), (j, 45, 15, 5, h, h)],
    }
    if edit:
        edit(rows)
    files = {}
    for name, data in rows.items():
        raw = ids._table(name, data)
        (root / name).write_bytes(raw)
        files[name] = digest(raw)
    counts = {"registered_owners": 1, "reviewed_sources": 2, "supported": 1, "withheld": 1, "original_occurrences": 2}
    raw = (
        canonical_json(
            {
                "profile": ids.PROFILE,
                "files": files,
                "selection_sha256": h,
                "release_sha256": h,
                "production_authorized": False,
                "counts": counts,
            }
        )
        + b"\n"
    )
    (root / "manifest.json").write_bytes(raw)
    return root, digest(raw)


def test_identifier_transport(tmp_path):
    """Read a genuine restricted schema and reject unsealed or extra files."""
    root, pin = release(tmp_path)
    assert (root / "nodes.tsv").read_text().splitlines()[0] == "id\tkind\trecord_mapping_status"
    assert ids.verify(root, pin)["original_occurrences"] == 2
    with pytest.raises(ValueError):
        ids.verify(root, "e" * 64)
    (root / "raw.tsv").write_text("unreviewed")
    with pytest.raises(ValueError):
        ids.verify(root, pin)


def test_ambiguous_manifest_is_rejected_with_its_matching_checksum(tmp_path):
    """A matching digest cannot disambiguate duplicate manifest counts."""
    root, _ = release(tmp_path)
    manifest = root / "manifest.json"
    original = manifest.read_bytes()
    raw = original.replace(b'"supported":1', b'"supported":0,"supported":1')
    assert raw != original
    manifest.write_bytes(raw)
    with pytest.raises(ValueError, match="Duplicate bundle JSON key"):
        ids.verify(root, digest(raw))


def test_ambiguous_selector_is_rejected_before_registry_access(tmp_path):
    """Reject a duplicate selector field before loading a registry or writing a product."""
    selector = tmp_path / "selection.json"
    selector.write_text('{"registry":"first","registry":"second"}', encoding="utf-8")
    output = tmp_path / "product"
    with pytest.raises(ValueError, match="Duplicate bundle JSON key"):
        ids.build(selector, output)
    assert not output.exists()


def test_original_array_position_survives_different_optional_order():
    """Verify physical positions against the complete original record even when provider ordering differs."""
    source = "mediadive.ingredient:2364"
    row = {"compound_id": 2364, "recipe_order": 2}
    locator = "mediadive.solution:1#recipe/1"
    raw = {"1": {"recipe": [row]}}
    evidence = {locator: (source, 7, row, {"original_provider_pointer": "/1/recipe/0"})}
    assert verified_record_hashes(raw, {source}, evidence) == {locator: digest(canonical_json(row))}
    with pytest.raises(ValueError):
        verified_record_hashes(raw, {source}, {"mediadive.solution:1#recipe/2": evidence[locator]})


@pytest.mark.parametrize("status", ["MAPPED", "UNMAPPED", "AMBIGUOUS", "REJECTED"])
def test_supported_transport_owner_requires_native_eligible_status(tmp_path, status):
    """Check the original source assessment's status rule, including supported UNMAPPED owners."""

    def select_status(rows):
        """Replace the selected owner's registry status without changing its ID."""
        owner, kind, _ = rows["nodes.tsv"][0]
        rows["nodes.tsv"][0] = owner, kind, status

    root, pin = release(tmp_path, select_status)
    if status in {"MAPPED", "UNMAPPED"}:
        assert ids.verify(root, pin)["supported"] == 1
    else:
        with pytest.raises(ValueError, match="Unsupported or missing registered owner"):
            ids.verify(root, pin)


def test_identifier_transport_excludes_reserved_zero_owner(tmp_path):
    """The reserved zero ID cannot become a registered record or a supported endpoint."""

    def set_zero(rows):
        """Replace the owner consistently in all three tables to isolate the ID rule."""
        previous = rows["nodes.tsv"][0][0]
        for filename in ("nodes.tsv", "edges.tsv", "decisions.tsv"):
            rows[filename] = [
                tuple("MIM.ingredient:0000000" if value == previous else value for value in row)
                for row in rows[filename]
            ]

    root, pin = release(tmp_path, set_zero)
    with pytest.raises(ValueError, match="Invalid owner"):
        ids.verify(root, pin)


@pytest.mark.parametrize(
    "edit",
    [
        lambda x: x["nodes.tsv"].append(("NCBITaxon:1", "reviewed_provider", "")),
        lambda x: x["nodes.tsv"].append(("mediadive.solution:1", "reviewed_provider", "")),
        lambda x: x["edges.tsv"].append(("mediadive.ingredient:11", "skos:exactMatch", "MIM.ingredient:0002858")),
        lambda x: x["occurrences.tsv"].append(x["occurrences.tsv"][0]),
        lambda x: x["decisions.tsv"].__setitem__(0, (*x["decisions.tsv"][0][:-1], "original provider text")),
        lambda x: x["edges.tsv"].append(("mediadive.ingredient:2439", "biolink:has_part", "MIM.ingredient:0002858")),
        lambda x: x["nodes.tsv"].append(("MIM.ingredient:0000001", "permanent_ingredient", "UNMAPPED", "free text")),
    ],
)
def test_identifier_transport_refuses_extra_relations_or_text(tmp_path, edit):
    """Even a rehashed manifest cannot introduce free text, unrelated nodes, or unapproved edges."""
    root, pin = release(tmp_path, edit)
    with pytest.raises(ValueError):
        ids.verify(root, pin)


def test_decision_projection_uses_registered_owner_and_report_hashes():
    """Withholding a selected owner emits an audit decision and no identity claim."""
    h = "0" * 64
    owner = {"mapping_status": "UNMAPPED", "path": "owner.yaml", "sha256": h}
    payload = {
        "mim_id": "MIM:0002858",
        "source_id": "mediadive.ingredient:2439",
        "source_position": 5368,
        "owner_record": "owner.yaml",
        "owner_record_sha256": h,
        "mapping_status": "UNMAPPED",
        "some_private_field": "not for export",
    }
    decision = {
        "payload": payload,
        "disposition": "SUPPORTED",
        "payload_sha256": digest(canonical_json(payload)),
        "binding": {
            "subject_id": payload["source_id"],
            "object_id": payload["mim_id"],
            "predicate_id": "skos:exactMatch",
        },
        "primary": {"reference": {"path": "p"}},
        "skeptic": {"reference": {"path": "s"}},
    }
    manifest = {"inputs": {"p": h, "s": "f" * 64}}
    evidence, edges = decision_rows([(decision, manifest, h)], {"MIM:0002858": owner})
    assert edges == [("mediadive.ingredient:2439", "skos:exactMatch", "MIM.ingredient:0002858")]
    assert "not for export" not in str(evidence)
    decision["disposition"] = "WITHHOLD"
    evidence, edges = decision_rows([(decision, manifest, h)], {"MIM:0002858": owner})
    assert not edges and evidence[0][2] == ""


def test_failed_stage_and_concurrent_empty_output(tmp_path, monkeypatch):
    """A failed check never publishes, and an independently created empty destination survives."""
    original, pin = release(tmp_path)
    products = {path.name: path.read_bytes() for path in original.iterdir()}
    dest = tmp_path / "new-graph"
    with pytest.raises(ValueError):
        ids._publish(dest, dict(products, **{"edges.tsv": b"wrong"}))
    assert not dest.exists()
    real_verify = ids.verify

    def race(stage, fingerprint):
        """Create a competing target after staging has passed and before the atomic rename."""
        result = real_verify(stage, fingerprint)
        dest.mkdir()
        return result

    with monkeypatch.context() as scoped:
        scoped.setattr(ids, "verify", race)
        with pytest.raises(FileExistsError):
            ids._publish(dest, products)
    assert list(dest.iterdir()) == []
    retry = tmp_path / "retry-graph"
    assert ids._publish(retry, products) == pin
    assert ids.verify(retry, pin)["supported"] == 1


def test_interrupted_stage_can_publish_all_members_on_same_path(tmp_path, monkeypatch):
    """A second-member I/O failure leaves the destination available for a complete retry."""
    original, pin = release(tmp_path)
    products = {name: (original / name).read_bytes() for name in (*ids.FIELDS, "manifest.json")}
    output = tmp_path / "graph"
    original_open = ids.Path.open

    def interrupt_second_member(path, mode="r", *args, **kwargs):
        """Check the first write on disk before simulating failure to open the second member."""
        if mode == "xb" and path.name == "edges.tsv":
            assert (path.parent / "nodes.tsv").read_bytes() == products["nodes.tsv"]
            assert not output.exists()
            raise OSError("Interrupted second staged member")
        return original_open(path, mode, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(ids.Path, "open", interrupt_second_member)
        with pytest.raises(OSError, match="Interrupted second staged member"):
            ids._publish(output, products)

    assert not output.exists()
    assert list(tmp_path.glob(".ingredient-ids-*")) == []
    assert ids._publish(output, products) == pin
    assert {path.name: path.read_bytes() for path in output.iterdir()} == products
    assert ids.verify(output, pin)["reviewed_sources"] == 2
