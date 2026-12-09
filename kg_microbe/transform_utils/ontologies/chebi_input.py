"""Bind the actual ChEBI category database and source OWL to the selected ordinary ontology run."""

from contextlib import contextmanager
from pathlib import Path

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.utils.source_finalization import SourceFinalizationRequired, graph_rows

DB_ROLE = "chebi_category_semsql"
OWL_ROLE = "chebi_category_owl"


def selected_owl(raw):
    """Prefer the archive refreshed by the downloader, with the plain OWL as fallback."""
    archive = raw / "chebi.owl.gz"
    plain = raw / "chebi.owl"
    return plain if plain.is_file() and not archive.is_file() else archive


def _raw_directory(transform):
    """Return the producer's selected lexical raw directory."""
    return Path(transform.input_base_dir).absolute()


def _admit_owl(transform):
    """Keep the first source resolution and physical OWL observation for this producer."""
    guard = getattr(transform, "_chebi_category_admission", None)
    if guard is None:
        guard = transform._chebi_category_admission = SourceAdmission()
        guard.bind_path(guard.capture_resolution(_raw_directory, transform))
    guard.verify(metadata_only=True)
    owl = guard.capture_resolution(selected_owl, _raw_directory(transform))
    return guard, owl, guard.capture(owl, optional=True)


def bind_graph_source(transform, source):
    """Observe an explicit graph OWL before conversion or reuse of its derived JSON."""
    guard, _, _ = _admit_owl(transform)
    guard.capture(source)


def registered_filename(transform, filename):
    """Select the ChEBI graph source using the same precedence as its category lookup."""
    if filename == "chebi.owl.gz":
        _, owl, _ = _admit_owl(transform)
        return owl.name
    return filename


def _bind_standalone_database(db, guard):
    """Reject SQLite sidecars outside the digest of the category database."""
    for name in {db.absolute(), db.resolve()}:
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = Path(str(name) + suffix)
            if sidecar.exists() or guard.capture(sidecar, optional=True) is not None:
                raise SourceFinalizationRequired(f"ChEBI category SQLite sidecar exists: {sidecar}")


@contextmanager
def selected_adapter(transform):
    """Resolve once for this run, guarding the chosen files through every category lookup."""
    from oaklib import get_adapter

    from kg_microbe.utils import ontology_utils as ontology

    raw = Path(transform.input_base_dir).absolute()
    guard, owl, owl_pin = _admit_owl(transform)
    if owl_pin is None:
        raise SourceFinalizationRequired(f"Selected ChEBI category OWL is missing: {owl}")
    db = raw / "chebi.db"
    # The existing builder needs the plain source name even when it will decompress the selected archive.
    with ontology._adapter_lock("chebi"):
        if not ontology._ensure_chebi_db(str(db), source_path=raw / "chebi.owl"):
            raise ontology.OntologyDbUnavailableError(f"No usable ChEBI SemSQL DB at {db}")
        db_pin = guard.capture(db)
        _bind_standalone_database(db, guard)
        ontology.assert_chebi_version_alignment(str(db), source_path=owl)
        adapter = get_adapter(f"sqlite:{db}")
    guard.verify(metadata_only=True)
    snapshots = {
        DB_ROLE: {"path": str(db.resolve()), "sha256": db_pin["sha256"]},
        OWL_ROLE: {"path": str(owl.resolve()), "sha256": owl_pin["sha256"]},
    }
    for role, snapshot in snapshots.items():
        if transform.consumed_input_snapshots.get(role, snapshot) != snapshot:
            raise SourceFinalizationRequired("Selected ChEBI category authority changed during the run")
    yield adapter
    guard.verify(metadata_only=True)
    transform._consumed_input_snapshots.update(snapshots)


def verify_bindings(raw, snapshots, directory, members, admission=None):
    """Verify source precedence and require both category inputs for ordinary chemical graph rows."""
    if not {DB_ROLE, OWL_ROLE}.intersection(snapshots):
        if "chebi_nodes.tsv" not in members:
            return
        if not any(row["id"].startswith("CHEBI:") for row in graph_rows(Path(directory) / "chebi_nodes.tsv")):
            return
    raw = Path(raw)
    guard = admission or SourceAdmission()
    owl = guard.capture_resolution(selected_owl, raw)
    for role, path in ((DB_ROLE, raw / "chebi.db"), (OWL_ROLE, owl)):
        if snapshots.get(role, {}).get("path") != str(guard.bind_path(path)):
            raise SourceFinalizationRequired("Missing or different selected ChEBI category input: " + role)
    _bind_standalone_database(raw / "chebi.db", guard)
