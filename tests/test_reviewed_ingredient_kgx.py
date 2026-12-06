"""Exercise the portable identifier KGX publisher through the real, local KGM reader."""

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from kg_microbe import reviewed_ingredient_kgx as kgx
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from tests.test_pr_gates import git
from tests.test_reviewed_ingredient_identifiers import release


def projection():
    """Represent one external relation, one provider claim and a separately registered, externally unmapped owner."""
    owners = {"MIM.ingredient:0000001", "MIM.ingredient:0000002"}
    triple = ("MIM.ingredient:0000001", "skos:broadMatch", "mesh:D000001")
    fields = dict(
        subject=triple[0],
        predicate=triple[1],
        object=triple[2],
        relation=triple[1],
        primary_knowledge_source="infores:mediaingredientmech",
        knowledge_level="knowledge_assertion",
        agent_type="not_provided",
    )
    fields[kgx.ASSERTION_JSON] = json.dumps(
        {"decision": {"row_sha256": "d" * 64}, "free_text": "unprojected source annotation"}
    )
    native = SimpleNamespace(
        nodes={}, edges={triple: fields, ("MIM.assertion:placeholder", "biolink:related_to", triple[0]): {}}
    )
    external = {triple: "d" * 64}
    provider = {("mediadive.ingredient:12345", "skos:exactMatch", "MIM.ingredient:0000002")}
    return native, owners, external, provider


def test_identifier_kgx_loose_and_archived_readback(tmp_path, monkeypatch):
    """The true KGX parser restores every endpoint, including an owner with no external assertion."""
    schema = Path(__file__).parent / "resources/biolink_4_4_6"
    monkeypatch.setenv("KG_MICROBE_BIOLINK_MODEL", str(schema / "biolink-model.yaml"))
    monkeypatch.setenv("KG_MICROBE_BIOLINK_PREDICATE_MAP", str(schema / "predicate_mapping.yaml"))
    members, ids, edges = kgx.graph_tables(*projection())
    assert (
        len(ids) == 4
        and len(edges) == 2
        and b"unprojected" not in members["edges.tsv"]
        and b"MIM.assertion" not in members["nodes.tsv"]
    )
    archive = tmp_path / "ingredient-ids.zip"
    kgx.archive_graph(archive, members, ids, edges, SourceAdmission())
    kgx.archive_graph(archive, members, ids, edges, SourceAdmission(), verify=True)
    with pytest.raises(FileExistsError):
        kgx.archive_graph(archive, members, ids, edges, SourceAdmission())
    with zipfile.ZipFile(archive, "a") as z:
        z.writestr("unreviewed.tsv", b"unexpected")
    with pytest.raises(ValueError, match="inventory"):
        kgx.archive_graph(archive, members, ids, edges, SourceAdmission(), verify=True)


def test_identifier_kgx_refuses_changed_inputs_and_unreviewed_owners(tmp_path):
    """A digest mismatch, missing native edge or unregistered provider target prevents publication."""
    native, owners, external, provider = projection()
    with pytest.raises(ValueError, match="active graph"):
        kgx.graph_tables(native, owners, {}, provider)
    with pytest.raises(ValueError, match="assertion"):
        kgx.graph_tables(native, owners, dict.fromkeys(external, "bad"), provider)
    with pytest.raises(ValueError, match="unregistered"):
        kgx.graph_tables(
            native, owners, external, {("mediadive.ingredient:12345", "skos:exactMatch", "MIM.ingredient:0000999")}
        )
    members, ids, edges = kgx.graph_tables(native, owners, external, provider)
    with pytest.raises(ValueError, match="membership"):
        kgx.archive_graph(tmp_path / "invalid.zip", members, set(), edges, SourceAdmission())
    assert not (tmp_path / "invalid.zip").exists()


def second_profile(tmp_path, *, subjects=("20", "21"), offset=100):
    """Build a disjoint test profile using the maintained portable identifier producer's exact table format."""
    parent = tmp_path / "second"
    parent.mkdir()
    replacements = dict(
        zip(
            ("mediadive.ingredient:2439", "mediadive.ingredient:11"),
            ("mediadive.ingredient:" + s for s in subjects),
            strict=True,
        )
    )

    def change(rows):
        """Change test provider IDs and physical observation rows without altering the common owner."""
        for name, table in rows.items():
            rows[name] = [(replacements.get(row[0], row[0]), *row[1:]) for row in table]
        rows["occurrences.tsv"] = [
            (source, position, node, edge + offset, original, hashed)
            for source, position, node, edge, original, hashed in rows["occurrences.tsv"]
        ]

    return release(parent, change)


def test_multiple_profiles_package_decisions_and_archive(tmp_path, monkeypatch):
    """Supported and withheld provider decisions from two independently sealed scopes survive archive readback."""
    first, pin1 = release(tmp_path)
    second, pin2 = second_profile(tmp_path)
    monkeypatch.setattr(kgx, "provider_catalog", lambda *_: (pin1, {pin1, pin2}))
    owner = "MIM.ingredient:0002858"
    native, _, external, _ = projection()
    external_owner = next(iter(external))[0]
    owner_pin = "9" * 64
    release_pin = "0" * 64
    zip_path = tmp_path / "registry.zip"
    raw_registry = {
        "manifest.json": kgx._json({"release_manifest_sha256": release_pin}),
        "registered-ingredients.tsv": kgx._table(
            ("kgm_id", "record_mapping_status", "owner_record_sha256"),
            (dict(kgm_id=owner, record_mapping_status="UNMAPPED", owner_record_sha256=owner_pin),),
        ),
        "external-mappings.tsv": kgx._table(
            ("subject_id", "predicate_id", "object_id", "sssom_row_sha256"),
            (
                dict(subject_id=owner, predicate_id=p, object_id=o, sssom_row_sha256=h)
                for (_, p, o), h in external.items()
            ),
        ),
        "mapping-decisions.tsv": b"decisions\n",
        "legacy-to-permanent.tsv": b"migration\n",
    }
    with zipfile.ZipFile(zip_path, "x") as archive:
        for name, raw in raw_registry.items():
            archive.writestr(name, raw)
    monkeypatch.setattr(kgx, "REGISTRY_PIN", kgx.digest(zip_path.read_bytes()))
    original = next(triple for triple in native.edges if triple[0] == external_owner)
    row = native.edges.pop(original)
    row["subject"] = owner
    native.edges[(owner, *original[1:])] = row
    monkeypatch.setattr(kgx, "RegistryGraph", lambda *_: native)
    monkeypatch.setattr(
        kgx,
        "load_registry_release",
        lambda _: (
            SimpleNamespace(supported_metadata={"curie_map": {**kgx.COMPLETE_CONTEXT, "MIM": kgx.STABLE_PREFIX}}),
            {"MIM:0002858": {"mapping_status": "UNMAPPED", "sha256": owner_pin}},
            {"release_sha256": release_pin, "native_micro_declarations": {}},
            {},
        ),
    )
    schema = Path(__file__).parent / "resources/biolink_4_4_6"
    monkeypatch.setenv("KG_MICROBE_BIOLINK_MODEL", str(schema / "biolink-model.yaml"))
    monkeypatch.setenv("KG_MICROBE_BIOLINK_PREDICATE_MAP", str(schema / "predicate_mapping.yaml"))
    result = kgx.expected_inputs(None, zip_path, [second, first])
    members, ids, triples, _ = result
    assert members == kgx.expected_inputs(None, zip_path, [first, second])[0]
    manifest = json.loads(members["manifest.json"])
    assert manifest["provider_manifests_sha256"] == sorted((pin1, pin2))
    assert manifest["counts"] == dict(
        nodes=6,
        edges=3,
        registered_owners=1,
        active_external=1,
        reviewed_provider_links=2,
        reviewed_provider_decisions=4,
        withheld_provider_decisions=2,
        original_provider_occurrences=4,
    )
    for held in ("mediadive.ingredient:11", "mediadive.ingredient:21"):
        assert held in ids and all(held not in triple for triple in triples)
    for directory, pin in ((first, pin1), (second, pin2)):
        for file in directory.iterdir():
            assert members[f"providers/{pin}/{file.name}"] == file.read_bytes()
    assert all(members[f"registry/{name}"] == raw for name, raw in raw_registry.items())
    archive = tmp_path / "combined.zip"
    kgx.archive_graph(archive, *result)
    kgx.archive_graph(archive, *kgx.expected_inputs(None, zip_path, [first, second]), verify=True)
    original_members = kgx.expected_inputs(None, zip_path, first)[0]
    assert set(original_members) == {"nodes.tsv", "edges.tsv", "prefix-map.json", "manifest.json"}
    assert json.loads(original_members["manifest.json"])["provider_manifest_sha256"] == pin1
    assert (
        kgx.selected_context(archive, kgx.CONTEXT, kgx.COMPLETE_CONTEXT, SourceAdmission(), verify=True) == kgx.CONTEXT
    )
    complete = kgx.expected_inputs(None, zip_path, [first, second], complete_prefixes=True)
    assert json.loads(complete[0]["manifest.json"])["profile"] == "kg-microbe-reviewed-identifier-kgx/v3"
    assert all(
        complete[0][name] == raw for name, raw in members.items() if name not in {"prefix-map.json", "manifest.json"}
    )
    current = tmp_path / "current.zip"
    kgx.archive_graph(current, *complete, context=kgx.COMPLETE_CONTEXT)
    assert (
        kgx.selected_context(current, kgx.CONTEXT, kgx.COMPLETE_CONTEXT, SourceAdmission(), verify=True)
        == kgx.COMPLETE_CONTEXT
    )


def test_archive_size_checked_before_opening_member(tmp_path, monkeypatch):
    """Reject an ordinary differently sized prefix file without asking the ZIP reader for its content."""
    path = tmp_path / "map.zip"
    with zipfile.ZipFile(path, "x") as output:
        output.writestr("prefix-map.json", b"{}\n")

    def unexpected_open(*args, **kwargs):
        """Record a failure if member data is requested before checking the expected length."""
        pytest.fail("Unexpected member read")

    monkeypatch.setattr(zipfile.ZipFile, "open", unexpected_open)
    with pytest.raises(ValueError, match="prefix-map size"):
        kgx.selected_context(path, kgx.CONTEXT, kgx.COMPLETE_CONTEXT, SourceAdmission(), verify=True)


def test_verified_archive_path_survives_until_final_audit(tmp_path, monkeypatch):
    """A standard file replacement during content validation invalidates a verification receipt."""
    archive = tmp_path / "archive.zip"
    members, ids, edges = kgx.graph_tables(*projection())
    with zipfile.ZipFile(archive, "x") as output:
        for name, raw in members.items():
            output.writestr(name, raw)
    twin = tmp_path / "copy.zip"
    twin.write_bytes(archive.read_bytes())

    def replace_verified_file(*args, **kwargs):
        """Use a second ordinary copy of the same bytes to exercise opened-file identity."""
        twin.replace(archive)

    monkeypatch.setattr(kgx, "verify_kgx", replace_verified_file)
    with pytest.raises(SourceFinalizationRequired, match="file changed"):
        kgx.archive_graph(archive, members, ids, edges, SourceAdmission(), verify=True)


@pytest.mark.parametrize(
    "subjects,offset,match",
    [
        (("20", "2439"), 100, "conflicting provider decision"),
        (("20", "21"), 0, "observation occurs in several reviews"),
    ],
)
def test_refuse_related_scopes_and_wrong_registry(tmp_path, subjects, offset, match):
    """Disagreeing dispositions, reused physical rows, changed releases and unknown manifests fail closed."""
    first, pin1 = release(tmp_path)
    second, pin2 = second_profile(tmp_path, subjects=subjects, offset=offset)
    approved = {pin1, pin2}
    statuses = {"MIM.ingredient:0002858": "UNMAPPED"}
    with pytest.raises(ValueError, match=match):
        kgx.provider_products([first, second], statuses, "0" * 64, SourceAdmission(), approved)
    with pytest.raises(ValueError, match="repeated provider"):
        kgx.provider_products([first, first], statuses, "0" * 64, SourceAdmission(), approved)
    with pytest.raises(ValueError, match="owner states"):
        kgx.provider_products([first], {}, "0" * 64, SourceAdmission(), approved)
    with pytest.raises(ValueError, match="different reviewed releases"):
        kgx.provider_products([first], statuses, "9" * 64, SourceAdmission(), approved)
    with pytest.raises(ValueError, match="Unenrolled"):
        kgx.provider_products([second], statuses, "0" * 64, SourceAdmission(), {pin1})


def test_catalog_binds_committed_data_and_authority(tmp_path, monkeypatch):
    """Extend an enrolled set in Git and reject drift, duplicated hashes and an incorrect December release."""
    source = Path(kgx.__file__).resolve().parents[1] / kgx.PROVIDER_CATALOG
    published = json.loads(source.read_bytes())
    catalog = tmp_path / kgx.PROVIDER_CATALOG
    catalog.parent.mkdir(parents=True)
    catalog.write_bytes(source.read_bytes())
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Local test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "config", "commit.gpgsign", "false")
    git(tmp_path, "config", "core.hooksPath", str(tmp_path / "no-hooks"))

    def commit():
        """Record the test catalog as a new immutable Git revision."""
        git(tmp_path, "add", kgx.PROVIDER_CATALOG)
        git(tmp_path, "commit", "-qm", "Review test catalog")

    commit()
    monkeypatch.setattr(kgx, "__file__", str(tmp_path / "kg_microbe/test_module.py"))
    release_pin = published["release_sha256"]
    original = published["original_manifest_sha256"]
    extra = published["additional_manifests_sha256"]
    # These two released inputs must continue to build their original archive formats after later additions.
    assert original == "914951889945e1900b2433d9e36f1fd5008f22aab4da9b78677b88baf8c80207"
    assert "2708ada2aef169b265bf737737ec0abafa8acdb1975a7e3af7b28d6f4a47e4c7" in extra
    audit = SourceAdmission()
    assert kgx.provider_catalog(release_pin, audit) == (original, {original, *extra})
    published["additional_manifests_sha256"] = [*extra, "7" * 64]
    catalog.write_text(json.dumps(published))
    with pytest.raises(ValueError, match="Changed versioned provider catalog"):
        kgx.provider_catalog(release_pin, SourceAdmission())
    commit()
    with pytest.raises(SourceFinalizationRequired, match="resolution changed"):
        audit.verify()
    assert kgx.provider_catalog(release_pin, SourceAdmission()) == (original, {original, *extra, "7" * 64})
    with pytest.raises(ValueError, match="scope or release"):
        kgx.provider_catalog("0" * 64, SourceAdmission())
    published["additional_manifests_sha256"] = [original]
    catalog.write_text(json.dumps(published))
    commit()
    with pytest.raises(ValueError, match="duplicated provider catalog"):
        kgx.provider_catalog(release_pin, SourceAdmission())
