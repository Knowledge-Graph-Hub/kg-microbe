"""Physical packaging tests for the disjoint native water cohorts. All source records are synthetic."""

import copy
import io
import json
import tarfile

import pytest

from kg_microbe.merge_utils import artifact_manifest
from kg_microbe.merge_utils.artifact_manifest import file_identity, write_graph_archive, write_loose_manifest
from kg_microbe.merge_utils.source_qualifications import package_qualifications
from kg_microbe.transform_utils.mediadive import reviewed_ingredient as jcm
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256
from kg_microbe.utils.source_finalization import SourceFinalizationRequired


@pytest.fixture(scope="module")
def synthetic_products():
    """Build two independent native-shaped products over one complete source population."""
    row = {"compound_id": 4, "test": "synthetic"}
    row_sha = content_sha256(canonical_json(row))
    earlier = []
    later = []
    for i in range(3958):
        record = {
            "coordinate": f"mediadive.solution:1#recipe/{i + 1}",
            "source_row_sha256": row_sha,
            "source_context_sha256": content_sha256(str(i).encode()),
            "medium_detail_copies": 1,
        }
        for selected, result in ((i < 118, earlier), (118 <= i < 123, later)):
            result.append(
                {
                    **record,
                    "disposition": "SUPPORTED" if selected else "OPEN",
                    "scope": "SELECTED" if selected else "OPEN",
                    "owner_id": water.NATIVE_OWNER if selected else None,
                }
            )
    inputs = {name: {"sha256": content_sha256(name.encode())} for name in water.ORIGINAL_ROLES}
    inputs["owner"] = {"sha256": water.OWNER_SHA}
    products = []
    for cohort in (earlier, later):
        data = canonical_json(
            {
                "source_id": water.SOURCE,
                "owner_id": water.NATIVE_OWNER,
                "source_inputs": inputs,
                "final_mapping": {"test": "held"},
                "coverage": cohort,
            }
        )
        claims = [
            {**entry, "source_id": water.SOURCE, "graph_id": water.OWNER, "scope": "listed_source_coordinate"}
            for entry in cohort
            if entry["disposition"] == "SUPPORTED"
        ]
        products.append((data, content_sha256(canonical_json(claims))))
    return row, products


@pytest.fixture
def source(tmp_path, monkeypatch, synthetic_products):
    """Pin distinct physical source bodies, independent native decisions and the endpoint audit."""
    row, products = synthetic_products
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    record = {
        "source": "mediadive",
        "participation": "graph_input",
        "reviewed_ingredient_profile": water.COMBINED_PROFILE,
        "generation": {},
        "summary": {"association_coverage_complete": True},
    }
    for (body, claims), (field, prefix) in zip(
        products,
        (("water_coordinate_coverage", ""), ("additional_water_coordinate_coverage", "ADDITIONAL_")),
        strict=True,
    ):
        path = inputs / (field + ".json")
        path.write_bytes(body)
        record[field] = {"path": str(path), **file_identity(path)}
        monkeypatch.setattr(water, prefix + "COVERAGE_SHA", content_sha256(body))
        monkeypatch.setattr(water, prefix + "CLAIMS_SHA", claims)
    ledger = inputs / "stock.tsv"
    ledger.write_text("source_assertion_id\tcomplete_source_row_sha256\n")
    monkeypatch.setitem(jcm.FILES, jcm.LEDGER_ROLE, ledger)
    monkeypatch.setitem(jcm.PINS, jcm.LEDGER_ROLE, file_identity(ledger)["sha256"])
    audit = inputs / "audit.tsv"
    audit.write_text("endpoint\tstate\nsynthetic\tnonempty\n")
    record["audit"] = {"path": str(audit), **file_identity(audit)}
    return record, row


@pytest.mark.parametrize("fault", ["missing", "swapped", "substitute", "downgrade"])
def test_package_rejects_wrong_source_set_before_creating_any_member(tmp_path, source, fault):
    """A bad source selection must not leave partial qualification files in the destination."""
    record, _ = source
    out = tmp_path / "out"
    out.mkdir()
    if fault == "missing":
        del record["additional_water_coordinate_coverage"]
    elif fault == "swapped":
        record["water_coordinate_coverage"], record["additional_water_coordinate_coverage"] = (
            record["additional_water_coordinate_coverage"],
            record["water_coordinate_coverage"],
        )
    elif fault == "substitute":
        record["additional_water_coordinate_coverage"]["path"] = record["water_coordinate_coverage"]["path"]
    else:
        record["reviewed_ingredient_profile"] = water.PROFILE
    with pytest.raises(SourceFinalizationRequired):
        package_qualifications([record], out, "kg")
    assert list(out.iterdir()) == []


@pytest.mark.parametrize("compressed", [True, False])
def test_composed_physical_archive_and_scope_rejections(tmp_path, source, synthetic_products, compressed, monkeypatch):
    """Reopen both certified bodies and refuse a changed, unselected or misattributed archive."""
    record, row = source
    _, products = synthetic_products
    out = tmp_path / "graph"
    out.mkdir()
    members, expected_members, portable = package_qualifications([record], out, "kg")
    selected = portable[0]["reviewed_ingredient"]
    for index, key in enumerate(("coordinates", "additional_coordinates")):
        descriptor = selected[key]
        body, claims_sha = products[index]
        name = descriptor["file"]
        assert (out / name).read_bytes() == body
        assert descriptor == {"file": name, "sha256": content_sha256(body), "consumer_claims_sha256": claims_sha}
        assert expected_members[name] == file_identity(out / name)
    assert selected["coordinates"]["file"] != selected["additional_coordinates"]["file"]

    nodes = out / "kg_nodes.tsv"
    nodes.write_text(f"id\tname\n{jcm.OWNER}\t{jcm.NAME}\n{water.OWNER}\t{water.NAME}\n")
    edges = out / "kg_edges.tsv"
    graph = ["subject\tpredicate\tobject\tsource_assertion_id\tsource_record\n"]
    for i in range(3958):
        target = water.OWNER if i < 123 else water.SOURCE
        graph.append(
            f"mediadive.solution:1\tbiolink:has_part\t{target}\tmediadive.solution:1#recipe/{i + 1}\t"
            + canonical_json(row).decode()
            + "\n"
        )
    edges.write_text("".join(graph))
    files = [*members, nodes, edges]
    provenance = {
        "source_finalization": {"required": True, "diagnostic_opt_out": False},
        "source_qualifications": portable,
    }
    dest = out / ("graph.tar.gz" if compressed else "kg_manifest.json")
    write, verify = (
        (write_graph_archive, jcm.verify_archive) if compressed else (write_loose_manifest, jcm.verify_loose)
    )
    write(dest, files, provenance)
    verify(dest, "kg", water.COMBINED_PROFILE)
    with pytest.raises(SourceFinalizationRequired):
        verify(dest, "kg", water.PROFILE)

    native_manifest = artifact_manifest._manifest
    for name in (nodes.name, edges.name, selected["ledger"]):
        for field in ("sha256", "bytes"):

            def stale_identity(members, provenance, name=name, field=field):
                """Change one declared member identity while retaining the original physical bytes."""
                doc = native_manifest(members, provenance)
                identity = doc["members"][name]
                identity[field] = "0" * 64 if field == "sha256" else identity[field] + 1
                return doc

            with monkeypatch.context() as patch:
                patch.setattr(artifact_manifest, "_manifest", stale_identity)
                write(dest, files, provenance)
            with pytest.raises(SourceFinalizationRequired, match="physical member identity differs: " + name):
                verify(dest, "kg", water.COMBINED_PROFILE)

    for fault in (
        "swapped-claims",
        "swapped-bodies",
        "missing-descriptor",
        "missing-member",
        "undeclared-member",
        "wrong-graph",
    ):
        modified = copy.deepcopy(provenance)
        descriptor = modified["source_qualifications"][0]["reviewed_ingredient"]
        shipping = list(files)
        extra = out / "kg_mim_water_unreviewed_coverage.json"
        missing = out / selected["additional_coordinates"]["file"]
        if fault == "swapped-claims":
            descriptor["additional_coordinates"]["consumer_claims_sha256"] = descriptor["coordinates"][
                "consumer_claims_sha256"
            ]
        elif fault == "swapped-bodies":
            (out / selected["coordinates"]["file"]).write_bytes(products[1][0])
            missing.write_bytes(products[0][0])
        elif fault == "missing-descriptor":
            del descriptor["additional_coordinates"]
        elif fault == "missing-member":
            shipping.remove(missing)
        elif fault == "undeclared-member":
            extra.write_bytes(b"{}")
            shipping.append(extra)
        else:
            edges.write_text(
                "".join(graph).replace(
                    water.OWNER + "\tmediadive.solution:1#recipe/119\t",
                    water.SOURCE + "\tmediadive.solution:1#recipe/119\t",
                )
            )
        write(dest, shipping, modified)
        with pytest.raises(SourceFinalizationRequired):
            verify(dest, "kg", water.COMBINED_PROFILE)
        if extra.exists():
            extra.unlink()
        if fault == "swapped-bodies":
            (out / selected["coordinates"]["file"]).write_bytes(products[0][0])
            missing.write_bytes(products[1][0])

    edges.write_text("".join(graph))
    write(dest, files, provenance)
    if compressed:
        malformed = out / "duplicate.tar.gz"
        with tarfile.open(dest, "r:gz") as original, tarfile.open(malformed, "w:gz") as duplicate:
            for info in original.getmembers():
                raw = original.extractfile(info).read()
                duplicate.addfile(info, io.BytesIO(raw))
                if info.name == selected["additional_coordinates"]["file"]:
                    duplicate.addfile(info, io.BytesIO(raw))
        with pytest.raises(SourceFinalizationRequired, match="duplicate"):
            verify(malformed, "kg", water.COMBINED_PROFILE)
    else:
        doc = json.loads(dest.read_bytes())
        doc["members"][selected["additional_coordinates"]["file"]]["bytes"] += 1
        dest.write_text(json.dumps(doc))
        with pytest.raises(SourceFinalizationRequired, match="identity"):
            verify(dest, "kg", water.COMBINED_PROFILE)
