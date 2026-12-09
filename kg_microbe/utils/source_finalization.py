"""Explicit, audited source normalization before source fingerprints and KGX merge (#1082)."""

import csv
import errno
import hashlib
import inspect
import json
import os
import shutil
import stat
import sys
import tempfile
from collections import Counter
from contextlib import ExitStack, contextmanager
from copy import copy
from pathlib import Path

from kg_microbe.transform_utils.constants import (
    CATEGORY_COLUMN,
    DESCRIPTION_COLUMN,
    GOLD,
    ID_COLUMN,
    NAME_COLUMN,
    OBJECT_COLUMN,
    ONTOLOGIES,
    PREDICATE_COLUMN,
    PRIMARY_KNOWLEDGE_SOURCE_COLUMN,
    PUBLICATIONS_COLUMN,
    RELATION_COLUMN,
    SOURCE_ASSERTION_ID_COLUMN,
    SUBJECT_COLUMN,
)
from kg_microbe.utils.atomic_io import atomic_write
from kg_microbe.utils.graph_canonicalization import canonical_node_category, compact_identifier
from kg_microbe.utils.graph_schema import canonical_header, validate_canonical_tsv
from kg_microbe.utils.ontology_metadata import (
    annotation_property_ids,
    is_chebi_metadata_identifier,
    metadata_identifier,
)
from kg_microbe.utils.optional_consumed_inputs import has_optional_inputs
from kg_microbe.utils.producer_audits import verify_producer_audits, verify_recorded_producer_audits
from kg_microbe.utils.provenance import primary_source_and_publications, serialize_knowledge_sources
from kg_microbe.utils.transform_fingerprint import (
    SHARED_DATA_INPUTS,
    code_fingerprint,
    declared_data_inputs,
    resolve_data_input,
    shared_code_fingerprint,
)
from kg_microbe.utils.tsv_io import tsv_dict_writer

FINALIZATION_FILE = "source_finalization.json"
FINALIZATION_VERSION = 2
_TEXT_COLUMNS = {NAME_COLUMN, DESCRIPTION_COLUMN}
_AUDIT_COLUMNS = ["file", "line", "original_row_json", "normalized_row_json"]


class SourceFinalizationRequired(ValueError):
    """A graph contains noncanonical source data which merge must not repair."""


def graph_rows(path, *, quoting=csv.QUOTE_NONE):
    """Read the explicitly selected TSV dialect, preserving literal KGX quotes."""
    with Path(path).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t", quoting=quoting)
        if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise SourceFinalizationRequired(f"{path}: missing or duplicate TSV header")
        for line, row in enumerate(reader, 2):
            if None in row or None in row.values():
                raise SourceFinalizationRequired(f"{path}:{line}: malformed TSV field count")
            yield row


def _writer(stream, header):
    """Write literal KGX fields; controls must already have an explicit representation."""
    return tsv_dict_writer(stream, fieldnames=header, quoting=csv.QUOTE_NONE, quotechar=None)


def _sha256(path):
    """Hash authority bytes with bounded memory."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _verify_input_snapshot(name, snapshot):
    """Compare current bytes with the original producer-read identity, never restamp it."""
    path = Path(snapshot["path"])
    if not path.is_file() or _sha256(path) != snapshot["sha256"]:
        raise SourceFinalizationRequired(f"Consumed input {name!r} changed or missing: {path}; rerun the producer")


def _verify_ncbi_raw_root(transform, binding):
    """Keep the caller's raw root tied to the target selected before authority consumption."""
    locator, directory = binding
    if Path(transform.input_base_dir).absolute() != locator or locator.resolve() != directory:
        raise SourceFinalizationRequired("Selected NCBI raw-root locator changed")


def verify_consumed_inputs(transform, *, native_output_dir=None, raw_input_binding=None):
    """Require every declared producer read and verify its immutable path/digest snapshot."""
    verifier = getattr(transform, "verify_declared_dependencies", None)
    if verifier is not None:
        verifier()
    if getattr(transform, "_consumed_input_error", None) is not None:
        raise SourceFinalizationRequired(
            f"Consumed-input read failed: {transform._consumed_input_error}; rerun the producer"
        )
    snapshots = getattr(transform, "consumed_input_snapshots", {})
    missing = set(getattr(type(transform), "REQUIRED_CONSUMED_INPUTS", ())) - snapshots.keys()
    if missing:
        raise SourceFinalizationRequired(f"Required consumed inputs were not read: {', '.join(sorted(missing))}")
    for name, snapshot in snapshots.items():
        if name == "ncbi_taxonomy_authority":
            if raw_input_binding is not None:
                _verify_ncbi_raw_root(transform, raw_input_binding)
            selected = Path(transform.input_base_dir) / "taxdump.tar.gz"
            if selected.resolve() != Path(snapshot["path"]):
                raise SourceFinalizationRequired("Selected NCBI authority locator changed")
        _verify_input_snapshot(name, snapshot)
    restriction_guard = getattr(transform, "_go_imported_restriction_guard", None)
    if restriction_guard is not None:
        restriction_guard.verify_bindings(snapshots)
        restriction_guard.verify_output(native_output_dir if native_output_dir is not None else transform.output_dir)
    ncit_guard = getattr(transform, "_ncit_eight_category_guard", None)
    if ncit_guard is not None:
        ncit_guard.verify(
            snapshots, output_dir=native_output_dir if native_output_dir is not None else transform.output_dir
        )
    finite_envo_po_guard = getattr(transform, "_finite_envo_po_category_guard", None)
    if finite_envo_po_guard is not None:
        finite_envo_po_guard.verify(snapshots, output_dir=native_output_dir)
    mesh_guard = getattr(transform, "_mesh_finite_category_guard", None)
    if mesh_guard is not None:
        mesh_guard.verify(
            snapshots, output_dir=native_output_dir if native_output_dir is not None else transform.output_dir
        )
    gold_guard = getattr(transform, "_gold_declaration_guard", None)
    if gold_guard is not None:
        gold_guard.verify(
            output_dir=native_output_dir if native_output_dir is not None else transform.output_dir,
            metadata_only=True,
        )
    if has_optional_inputs(type(transform)):
        from kg_microbe.utils.optional_consumed_inputs import verify_optional_inputs

        verify_optional_inputs(
            type(transform),
            transform.optional_consumed_inputs,
            snapshots,
            admission=transform._optional_input_admission,
            input_dir=transform.input_base_dir,
        )
    native_verifier = getattr(transform, "verify_native_inputs", None)
    if native_verifier is not None:
        native_verifier(byte_verified=True, output_dir=native_output_dir)
    if raw_input_binding is not None and "ncbi_taxonomy_authority" in snapshots:
        _verify_ncbi_raw_root(transform, raw_input_binding)


def _clone_parser_file(source, directory, filename):
    """Clone this open regular file into a private directory on Darwin when its filesystem permits it."""
    if sys.platform != "darwin":
        return False
    import ctypes

    native = getattr(ctypes.CDLL(None, use_errno=True), "fclonefileat", None)
    if native is None:
        return False
    native.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
    native.restype = ctypes.c_int
    # CLONE_NOOWNERCOPY. The caller owns the private destination and its access mode.
    if native(source.fileno(), directory, os.fsencode(filename), 0x0002) == 0:
        return True
    code = ctypes.get_errno()
    if code in {errno.ENOSYS, errno.EXDEV, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOTTY}:
        return False
    raise OSError(code, os.strerror(code), filename)


def _file_state(info):
    """Retain the identity and mutation clocks of a selected file or directory."""
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _snapshot_digest(stream):
    """Hash the held descriptor without depending on a mutable pathname or its parser offset."""
    stream.seek(0)
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    stream.seek(0)
    return digest.hexdigest()


@contextmanager
def snapshot_consumed_input(transform, name, path, *, binary=False):
    """Yield the same private, byte-verified parser input through a clone or a bounded streaming copy."""
    locator = Path(path).absolute()
    if not isinstance(name, str) or not name:
        raise ValueError("A consumed input requires a nonempty logical name")
    try:
        path = locator.resolve(strict=True)
        with ExitStack() as stack:
            scratch = stack.enter_context(tempfile.TemporaryDirectory(prefix=".consumed-", dir=transform.output_dir))
            directory = Path(scratch).absolute()
            snapshot = directory / "parser-input"
            dir_fd = None
            if os.open in os.supports_dir_fd:
                dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                stack.callback(os.close, dir_fd)

            def open_original(selected, flags):
                """Open the selected source with nonblocking and no-follow flags where supported."""
                return os.open(selected, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

            def open_private(selected, flags):
                """Open the private snapshot relative to its held directory when available."""
                return os.open(
                    selected if dir_fd is None else snapshot.name,
                    flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
                    0o600,
                    dir_fd=dir_fd,
                )

            source = stack.enter_context(open(path, "rb", opener=open_original))
            original = os.fstat(source.fileno())
            if not stat.S_ISREG(original.st_mode) or not os.path.samestat(original, path.lstat()):
                raise SourceFinalizationRequired(f"Consumed input {name!r} is not the selected regular file")
            if dir_fd is None or not _clone_parser_file(source, dir_fd, snapshot.name):
                if shutil.disk_usage(directory).free < original.st_size:
                    raise OSError(errno.ENOSPC, "insufficient space for private consumed-input copy", str(directory))
                with open(snapshot, "xb", opener=open_private) as writer:
                    shutil.copyfileobj(source, writer, 1024 * 1024)
            private = stack.enter_context(open(snapshot, "rb", opener=open_private))
            info = os.fstat(private.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or os.path.samestat(original, info):
                raise SourceFinalizationRequired(f"Consumed input {name!r} lacks an independent private inode")
            if hasattr(os, "fchmod"):
                os.fchmod(private.fileno(), 0o400)
            original_state = _file_state(original)
            private_state = _file_state(os.fstat(private.fileno()))
            directory_state = _file_state(os.fstat(dir_fd) if dir_fd is not None else directory.stat())
            digest = _snapshot_digest(source)

            def verify():
                """Recheck the held descriptors and live paths after hashing the parser input."""
                private_digest = _snapshot_digest(private)
                try:
                    current = (
                        private_digest == digest
                        and _file_state(os.fstat(private.fileno())) == private_state
                        and _file_state(os.fstat(source.fileno())) == original_state
                        and _file_state(directory.lstat()) == directory_state
                        and _file_state(snapshot.lstat()) == private_state
                        and _file_state(path.lstat()) == original_state
                        and locator.resolve(strict=True) == path
                    )
                except (FileNotFoundError, NotADirectoryError):
                    current = False
                if not current:
                    raise SourceFinalizationRequired(f"Consumed input {name!r} changed or missing: {path}")

            verify()
            expected = {"path": str(path), "sha256": digest}
            previous = transform._consumed_input_snapshots.get(name)
            if previous is not None and previous != expected:
                raise SourceFinalizationRequired(f"Consumed input {name!r} changed within one producer run: {path}")
            transform._consumed_input_snapshots[name] = expected
            options = {} if binary else {"encoding": "utf-8", "newline": ""}
            with open(snapshot, "rb" if binary else "r", opener=open_private, **options) as reader:
                if _file_state(os.fstat(reader.fileno())) != private_state:
                    raise SourceFinalizationRequired(f"Consumed input {name!r} parser reopened another file")
                yield reader
            if _snapshot_digest(source) != digest:
                raise SourceFinalizationRequired(f"Consumed input {name!r} changed or missing: {path}")
            verify()
    except BaseException as exc:
        # A caller that catches a parse failure must not later certify partial
        # consumption. Only an explicit new producer run resets this failure.
        transform._consumed_input_error = str(exc)
        raise


def _registered_producer(report):
    """Resolve producer declarations from registered code, not a mutable source label alone."""
    from kg_microbe.transform import DATA_SOURCES, LazyTransform

    # A mutable source label must not erase the requirements of the code that
    # produced the bundle. Match registered code directories without eagerly
    # importing every transform (including optional ones).
    producer = DATA_SOURCES.get(report.get("source"))
    code_directory = report.get("producer_code", {}).get("directory")
    if code_directory:
        root = Path(__file__).resolve().parents[2]
        for candidate in DATA_SOURCES.values():
            if isinstance(candidate, LazyTransform):
                module = candidate.dotted_path.rsplit(".", 1)[0]
                directory = root.joinpath(*module.split(".")[:-1])
            else:
                source_file = inspect.getsourcefile(candidate)
                directory = Path(source_file).parent if source_file else None
            if directory is not None and directory.resolve() == Path(code_directory).resolve():
                producer = candidate
                break
    if isinstance(producer, LazyTransform):
        producer = producer.transform_class
    return producer


def _bundle_has_ncbi(node_paths, edge_paths):
    """Derive authority demand from actual source endpoints, including named declarations."""
    return any(row[ID_COLUMN].startswith("NCBITaxon:") for path in node_paths for row in graph_rows(path)) or any(
        row[column].startswith("NCBITaxon:")
        for path in edge_paths
        for row in graph_rows(path)
        for column in (SUBJECT_COLUMN, OBJECT_COLUMN)
    )


def _verify_recorded_consumed_inputs(report, *, report_path=None, admission=None):
    """Enforce current registered producer requirements and their persisted input identities."""
    producer = _registered_producer(report)
    verify_recorded_producer_audits(producer, report, report_path, admission)
    if getattr(producer, "discovered_data_inputs", None) is not None:
        root = Path(__file__).resolve().parents[2]
        if report.get("declared_data_inputs") != list(declared_data_inputs(producer, root)):
            raise SourceFinalizationRequired("Discovered producer input inventory changed; rerun the producer")
    native_verifier = getattr(producer, "verify_recorded_native_inputs", None)
    if (native_verifier is not None or has_optional_inputs(producer)) and admission is None:
        from kg_microbe.merge_utils.source_admission import SourceAdmission

        admission = SourceAdmission()
    required = set(getattr(producer, "REQUIRED_CONSUMED_INPUTS", ()))
    if report_path is not None:
        directory = Path(report_path).parent
        audit_name = Path(report_path).name.removesuffix(FINALIZATION_FILE) + "source_reference_resolution.tsv"
        if audit_name not in report.get("audit_members", {}):
            raise SourceFinalizationRequired("Missing mandatory external-reference audit identity")
        node_paths = [directory / name for name in report.get("members", {}) if name.endswith("nodes.tsv")]
        edge_paths = [directory / name for name in report.get("members", {}) if name.endswith("edges.tsv")]
        try:
            ncbi_present = _bundle_has_ncbi(node_paths, edge_paths)
            if not ncbi_present:
                # Excluded anonymous references may leave no NCBI output endpoint;
                # their retained original dispositions still demand the authority.
                ncbi_present = any(
                    row.get("authority") == "taxdump.tar.gz"
                    for row in graph_rows(directory / audit_name, quoting=csv.QUOTE_MINIMAL)
                )
        except OSError as exc:
            raise SourceFinalizationRequired("Missing or unreadable NCBI authority-demand evidence") from exc
        if ncbi_present:
            required.add("ncbi_taxonomy_authority")
    snapshots = report.get("consumed_inputs", {})
    if not isinstance(snapshots, dict) or not required <= snapshots.keys():
        raise SourceFinalizationRequired("Missing required consumed-input snapshots; rerun the producer")
    inputs = {item["path"]: item["sha256"] for item in report.get("inputs", ())}
    for name, snapshot in snapshots.items():
        if (
            not isinstance(name, str)
            or not isinstance(snapshot, dict)
            or set(snapshot) != {"path", "sha256"}
            or not isinstance(snapshot["path"], str)
            or not isinstance(snapshot["sha256"], str)
            or inputs.get(snapshot["path"]) != snapshot["sha256"]
        ):
            raise SourceFinalizationRequired(f"Invalid consumed-input snapshot {name!r}; rerun the producer")
        if name == "ncbi_taxonomy_authority":
            if admission is None:
                from kg_microbe.merge_utils.source_admission import SourceAdmission

                admission = SourceAdmission()
            raw_locator = report.get("raw_input_locator")
            raw_directory = report.get("raw_input_directory")
            if (
                not isinstance(raw_locator, str)
                or not Path(raw_locator).is_absolute()
                or not isinstance(raw_directory, str)
                or not Path(raw_directory).is_absolute()
                or not Path(raw_locator).is_dir()
                or str(admission.bind_path(raw_locator)) != raw_directory
            ):
                raise SourceFinalizationRequired("Missing or changed selected NCBI authority directory")
            selected = Path(raw_locator) / "taxdump.tar.gz"
            if admission.bind_path(selected) != Path(snapshot["path"]):
                raise SourceFinalizationRequired("Selected NCBI authority locator changed")
        if admission is None:
            _verify_input_snapshot(name, snapshot)
        elif admission.capture(snapshot["path"])["sha256"] != snapshot["sha256"]:
            raise SourceFinalizationRequired(f"Consumed input {name!r} changed; rerun the producer")
    if native_verifier is not None:
        native_verifier(report, report_path, admission=admission)
    from kg_microbe.utils.go_imported_restrictions import verify_recorded_restriction_inputs

    if report_path is not None:
        admission = verify_recorded_restriction_inputs(report, report_path, admission=admission)
        from kg_microbe.utils.ncit_eight_categories import verify_recorded_inputs as verify_ncit_categories

        admission = verify_ncit_categories(report, report_path, admission=admission)
        from kg_microbe.utils.finite_envo_po_categories import verify_recorded_inputs as verify_envo_po_categories

        admission = verify_envo_po_categories(report, report_path, admission=admission)
        from kg_microbe.utils.mesh_finite_categories import verify_recorded_inputs as verify_mesh_categories

        admission = verify_mesh_categories(report, report_path, admission=admission)
        from kg_microbe.transform_utils.gold.taxon_dispositions import verify_recorded_gold_declarations

        admission = verify_recorded_gold_declarations(report, report_path, admission=admission)
    from kg_microbe.utils.optional_consumed_inputs import verify_recorded_optional_inputs

    verify_recorded_optional_inputs(producer, report, report_path=report_path, admission=admission)
    return admission


def validate_identifier(identifier):
    """Reject known noncanonical representations without guessing unknown URI identities."""
    if compact_identifier(identifier) != identifier:
        raise SourceFinalizationRequired(f"Noncanonical identifier {identifier!r}; rerun source finalization")


def validate_node_representation(identifier, category):
    """Enforce representation invariants without loading raw ontology authorities at merge."""
    validate_identifier(identifier)
    categories = set(category.split("|")) if isinstance(category, str) else set(category or ())
    if identifier.startswith(("FOODON:", "PATO:")) and "biolink:OntologyClass" in categories:
        raise SourceFinalizationRequired(f"Unfinalized imported category for {identifier}: {category}")


def validate_graph_bundle(
    node_paths, edge_paths, *, require_closure=False, require_contract=False, native_declarations=None
):
    """Check already finalized records; never remap identities, categories or assertions."""
    nodes, counts = set(), Counter()
    if native_declarations is not None:
        native_declarations.verify(metadata_only=True)
    if require_contract:
        for paths, is_node in ((node_paths, True), (edge_paths, False)):
            for path in paths:
                try:
                    validate_canonical_tsv(path, is_node=is_node)
                except ValueError as error:
                    raise SourceFinalizationRequired(str(error)) from error
    for path in node_paths:
        for row in graph_rows(path):
            validate_node_representation(row[ID_COLUMN], row.get(CATEGORY_COLUMN, ""))
            if require_closure and row[ID_COLUMN].startswith(
                ("NCBITaxon:", "GO:", "CHEBI:", "MICRO:", "OBI:", "gold:")
            ):
                if not row.get(NAME_COLUMN) and row.get(CATEGORY_COLUMN, "") in ("", "biolink:NamedThing"):
                    proof = native_declarations.declaration_for(row[ID_COLUMN]) if native_declarations else None
                    if proof is None or not proof.matches(row, merged=True):
                        raise SourceFinalizationRequired(f"{path}: unresolved authoritative endpoint {row[ID_COLUMN]}")
                    counts["audited_native_nameless_nodes"] += 1
            nodes.add(row[ID_COLUMN])
            counts["nodes"] += 1
    for path in edge_paths:
        for row in graph_rows(path):
            for column in (SUBJECT_COLUMN, PREDICATE_COLUMN, OBJECT_COLUMN):
                validate_identifier(row[column])
            relation = row.get(RELATION_COLUMN, "")
            if "|" in relation:
                raise SourceFinalizationRequired(f"{path}: non-scalar relation {relation!r}")
            validate_identifier(relation)
            if require_closure:
                for column in (SUBJECT_COLUMN, OBJECT_COLUMN):
                    if row[column] not in nodes:
                        raise SourceFinalizationRequired(f"{path}: undeclared endpoint {row[column]}")
            counts["edges"] += 1
    if native_declarations is not None:
        native_declarations.verify(metadata_only=True)
    return dict(counts)


def _producer_lines(stream, source):
    """Reject NUL before CSV parsing, consistently across Python versions and source dialects."""
    for line in stream:
        if "\x00" in line:
            raise SourceFinalizationRequired(f"{source}: forbidden NUL byte in producer TSV")
        yield line


def _producer_rows(source, quoting, *, required_fields=()):
    """Coalesce only nonconflicting duplicate fields while preserving positional audit evidence."""
    with source.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(_producer_lines(stream, source), delimiter="\t", quoting=quoting)
        header = next(reader, [])
        if not header or any(not column for column in header):
            raise SourceFinalizationRequired(f"{source}: missing TSV header")
        if not set(required_fields).issubset(header):
            raise SourceFinalizationRequired(f"{source}: missing required producer TSV fields: {required_fields}")
        duplicates = len(header) != len(set(header))
        for line, values in enumerate(reader, 2):
            if len(values) != len(header):
                raise SourceFinalizationRequired(f"{source}:{line}: malformed TSV field count")
            row = {}
            for column, value in zip(header, values, strict=True):
                if row.get(column) and value and row[column] != value:
                    raise SourceFinalizationRequired(f"{source}:{line}: Conflicting duplicate column {column}")
                row[column] = row.get(column) or value
            evidence = {"original_header": header, "original_values": values} if duplicates else row
            yield line, row, evidence


def _producer_reference_rows(source, fields, *, quoting):
    """Discover references with producer syntax while leaving positional audit generation unchanged."""
    for _, row, _ in _producer_rows(Path(source), quoting, required_fields=fields):
        yield {"row": row}


def _normalize_source_provenance(row):
    """Migrate only explicit unambiguous attribution before a source can be finalized."""
    primary, publications = primary_source_and_publications(
        row.get(PRIMARY_KNOWLEDGE_SOURCE_COLUMN), row.get(PUBLICATIONS_COLUMN)
    )
    legacy, legacy_evidence = primary_source_and_publications(row.get("knowledge_source"))
    if primary and legacy and primary != legacy:
        raise SourceFinalizationRequired("Conflicting primary_knowledge_source and knowledge_source providers")
    row[PRIMARY_KNOWLEDGE_SOURCE_COLUMN] = primary or legacy
    if not row[PRIMARY_KNOWLEDGE_SOURCE_COLUMN]:
        raise SourceFinalizationRequired("Missing primary knowledge source; producer must declare its provider")
    if PUBLICATIONS_COLUMN in row or publications or legacy_evidence:
        row[PUBLICATIONS_COLUMN] = serialize_knowledge_sources(publications, legacy_evidence)
    row.pop("knowledge_source", None)
    if row.get("key"):
        raise SourceFinalizationRequired("Unexpected nonempty source key; explicitly name its assertion extension")
    row.pop("key", None)
    if row.get(ID_COLUMN):
        if row.get(SOURCE_ASSERTION_ID_COLUMN) and row[SOURCE_ASSERTION_ID_COLUMN] != row[ID_COLUMN]:
            raise SourceFinalizationRequired("Conflicting id and source_assertion_id")
        row[SOURCE_ASSERTION_ID_COLUMN] = row[ID_COLUMN]
    row.pop(ID_COLUMN, None)


def _stage_representation(
    source,
    destination,
    is_node,
    quoting,
    foodon_path,
    audit,
    used_inputs,
    metadata_candidates,
    category_authority=None,
):
    """Normalize producer syntax explicitly, retaining every changed source row in an audit."""
    with source.open(encoding="utf-8", newline="") as stream:
        original_header = next(csv.reader(_producer_lines(stream, source), delimiter="\t", quoting=quoting), [])
    header = original_header
    if not is_node:
        header = [column for column in header if column not in {ID_COLUMN, "key", "knowledge_source"}]
        if ID_COLUMN in original_header:
            header.append(SOURCE_ASSERTION_ID_COLUMN)
        # Legacy provider cells can carry evidence; declare its destination in advance.
        if PRIMARY_KNOWLEDGE_SOURCE_COLUMN in original_header or "knowledge_source" in original_header:
            header.append(PUBLICATIONS_COLUMN)
    header = canonical_header(header, is_node)
    with destination.open("w", encoding="utf-8", newline="") as stream:
        writer = _writer(stream, header)
        writer.writeheader()
        for line, original, original_evidence in _producer_rows(source, quoting):
            # Validate before provider tokenization can strip a control-bearing
            # legacy value. Text descriptions retain their existing audited policy.
            for column, value in original.items():
                if "\x00" in value:
                    raise SourceFinalizationRequired(f"{source}:{line}: {column} contains a forbidden NUL byte")
                if column not in _TEXT_COLUMNS and any(control in value for control in "\t\r\n"):
                    raise SourceFinalizationRequired(f"{source}:{line}: {column} has unencoded control characters")
            row = dict(original)
            if not is_node:
                try:
                    _normalize_source_provenance(row)
                except ValueError as error:
                    raise SourceFinalizationRequired(f"{source}:{line}: {error}") from error
            row = {column: row.get(column, "") for column in header}
            columns = (ID_COLUMN,) if is_node else (SUBJECT_COLUMN, PREDICATE_COLUMN, OBJECT_COLUMN)
            for column in columns:
                row[column] = compact_identifier(row[column])
            # Collect only entity endpoints, never legitimate annotation
            # relation/synonym/xref fields. No additional graph-wide pass is
            # needed when no source route emits a ChEBI metadata identifier.
            for column in (ID_COLUMN,) if is_node else (SUBJECT_COLUMN, OBJECT_COLUMN):
                if is_chebi_metadata_identifier(row[column]):
                    metadata_candidates.add(metadata_identifier(row[column]))
            if is_node:
                identifier = row[ID_COLUMN]
                if identifier.startswith("FOODON:") or identifier in {"COB:0000022", "PO:0000003", "OBO:COB_0000022"}:
                    if not foodon_path.is_file():
                        raise FileNotFoundError(f"Required FOODON category authority is missing: {foodon_path}")
                    used_inputs.add(foodon_path)
                if category_authority is None:
                    row[CATEGORY_COLUMN] = canonical_node_category(
                        identifier, row[CATEGORY_COLUMN], foodon_path=foodon_path
                    )
                else:
                    category_authority.normalize(row)
            elif RELATION_COLUMN in row:
                relations = {compact_identifier(value) for value in row[RELATION_COLUMN].split("|") if value}
                if len(relations) > 1:
                    raise SourceFinalizationRequired(
                        f"{source}:{line}: ambiguous source relation {row[RELATION_COLUMN]!r}"
                    )
                row[RELATION_COLUMN] = next(iter(relations), "")
            for column, value in row.items():
                if any(control in value for control in "\t\r\n"):
                    if column not in _TEXT_COLUMNS:
                        raise SourceFinalizationRequired(f"{source}:{line}: {column} has unencoded control characters")
                    row[column] = " ".join(value.split())
            if original_evidence is not original or any(
                row.get(column, "") != value for column, value in original.items()
            ):
                audit.writerow(
                    {
                        "file": source.name,
                        "line": line,
                        "original_row_json": json.dumps(original_evidence, sort_keys=True),
                        "normalized_row_json": json.dumps(row, sort_keys=True),
                    }
                )
            writer.writerow(row)


def _exclude_imported_metadata(transform, node_paths, edge_paths, candidates, report_path, used_inputs):
    """Stop importer/fallback metadata nodes upstream, with exact selected authority and row audits."""
    import ijson

    annotations = set()
    native_entities = {}
    authority = Path(transform.input_base_dir) / "chebi.json"
    authority_sha256 = ""
    if candidates:
        # Missing or malformed infrastructure is an error, not permission to
        # publish unclassified metadata. Snapshot consumption binds this
        # authority before parsing and rechecks it before final publication.
        with transform.consume_input("source_metadata_chebi", authority) as stream:
            seen = False

            def declarations():
                """Stream authority declarations while retaining the required nonempty-input check."""
                nonlocal seen
                for node in ijson.items(stream.buffer, "graphs.item.nodes.item"):
                    seen = True
                    yield node

            annotations = annotation_property_ids(declarations()) & candidates
            if not seen:
                raise SourceFinalizationRequired(f"No node declarations in ChEBI metadata authority: {authority}")
        used_inputs.add(authority)
        authority_sha256 = transform.consumed_input_snapshots["source_metadata_chebi"]["sha256"]

    def annotations_for_member(path):
        """Preserve only explicit semantic declarations in a native member's consumed authority."""
        from kg_microbe.transform_utils.ontologies.ontologies_transform import OntologiesTransform
        from kg_microbe.utils.ontology_metadata import metadata_declaration_ids

        if not isinstance(transform, OntologiesTransform):
            return annotations
        name = path.name.removesuffix("_nodes.tsv").removesuffix("_edges.tsv")
        consumed_name = f"ontology_metadata_{name}"
        if consumed_name not in native_entities:
            expected = transform.consumed_input_snapshots.get(consumed_name)
            if expected is None:
                raise SourceFinalizationRequired(f"Native metadata authority was not consumed: {consumed_name}")
            native_path = Path(expected["path"])
            # Reuse the original logical snapshot name so changed bytes are
            # rejected, never certified as a new finalizer authority epoch.
            with transform.consume_input(consumed_name, native_path) as stream:
                _, entities = metadata_declaration_ids(ijson.items(stream.buffer, "graphs.item.nodes.item"))
            native_entities[consumed_name] = entities
            used_inputs.add(native_path)
        # Absence/untyped reader stubs confer no protection. Retain the ChEBI
        # fallback guard for metadata that native normalization did not see.
        return annotations - native_entities[consumed_name]

    columns = ["file", "line", "reason", "authority", "authority_sha256", "original_row_json"]
    counts = {"nodes": 0, "edges": 0}
    with report_path.open("w", encoding="utf-8", newline="") as report:
        audit = tsv_dict_writer(report, fieldnames=columns)
        audit.writeheader()
        if not annotations:
            return counts
        for paths, fields, kind in (
            (node_paths, (ID_COLUMN,), "nodes"),
            (edge_paths, (SUBJECT_COLUMN, OBJECT_COLUMN), "edges"),
        ):
            for path in paths:
                member_annotations = annotations_for_member(path)
                if not member_annotations:
                    continue
                with path.open(encoding="utf-8", newline="") as source:
                    header = next(csv.reader(source, delimiter="\t", quoting=csv.QUOTE_NONE))
                with atomic_write(path, encoding="utf-8", newline="") as destination:
                    writer = _writer(destination, header)
                    writer.writeheader()
                    for line, row in enumerate(graph_rows(path), 2):
                        if any(metadata_identifier(row[field]) in member_annotations for field in fields):
                            counts[kind] += 1
                            audit.writerow(
                                {
                                    "file": path.name,
                                    "line": line,
                                    "reason": "declared_annotation_property"
                                    if kind == "nodes"
                                    else "annotation_only_endpoint",
                                    "authority": str(authority.resolve()),
                                    "authority_sha256": authority_sha256,
                                    "original_row_json": json.dumps(row, sort_keys=True),
                                }
                            )
                        else:
                            writer.writerow(row)
    return counts


def _order_finalized_schema(path, is_node):
    """Order extension headers after shared authority steps add their evidence columns."""
    with path.open(encoding="utf-8", newline="") as stream:
        header = next(csv.reader(stream, delimiter="\t", quoting=csv.QUOTE_NONE))
    ordered = canonical_header(header, is_node)
    if header == ordered:
        return
    with atomic_write(path, encoding="utf-8", newline="") as stream:
        writer = _writer(stream, ordered)
        writer.writeheader()
        for row in graph_rows(path):
            writer.writerow(row)


def _dependency_declarations(transform, used_inputs):
    """
    Recognize explicit ontology declarations; a cross-source reference is not an anonymous stub.

    Reading the ontologies output is a dependency on it, so only a source that
    lists it in ``TRANSFORM_INPUTS`` reads it. Reading whatever sat beside the
    output made the same code and inputs produce different bytes depending on
    what else had been built (#1511).

    Whether that output is complete is judged where runs and publication
    happen, not here. ``kg transform`` refuses to start a declaring source
    without a completed ontologies output. The source's marker records the
    upstream it saw, and the merge and ``kgm-freshness-check`` reject output
    built without a completed one (#1554, #1564, #1565).
    """
    if ONTOLOGIES not in getattr(type(transform), "TRANSFORM_INPUTS", ()):
        return set()
    ontology_dir = Path(transform.output_base_dir) / ONTOLOGIES
    binder = getattr(transform, "bind_ontology_dependency_declarations", None)
    if binder is not None:
        from kg_microbe.utils.ontology_dependency_declarations import OntologyDependencyDeclarations

        dependency = OntologyDependencyDeclarations(ontology_dir)
        binder(dependency)
        used_inputs.update(dependency.input_paths)
        return dependency.declarations
    found = set()
    quoting = csv.QUOTE_NONE if (ontology_dir / FINALIZATION_FILE).is_file() else csv.QUOTE_MINIMAL
    for path in _ontology_node_files(ontology_dir):
        used_inputs.add(path)
        for row in graph_rows(path, quoting=quoting):
            if row.get(NAME_COLUMN):
                found.add(row[ID_COLUMN])
    return found


def _ontology_node_files(ontology_dir):
    """
    Return the ontology node files whose declarations a dependent source may count.

    With a whole-source record, those are the node files it lists, which are
    what the merge gate validates; a node file left beside them is not read
    (#1568). Without one, which fixtures and older outputs have, every node file.
    """
    try:
        with (ontology_dir / FINALIZATION_FILE).open(encoding="utf-8") as stream:
            members = json.load(stream).get("members") or {}
    except (OSError, ValueError, AttributeError):
        return sorted(ontology_dir.glob("*nodes.tsv"))
    paths = (ontology_dir / name for name in sorted(members) if name.endswith("nodes.tsv"))
    return [path for path in paths if path.is_file()]


def _bind_finalization_members(transform, names):
    """Tell a producer sharing its output directory which graph files this record covers."""
    binder = getattr(transform, "bind_finalization_members", None)
    if binder is not None:
        binder(names)


def _repeat_finalization(transform, file_prefix):
    """Reuse exact already-finalized bytes without overwriting the original disposition evidence."""
    output_dir = Path(transform.output_dir)
    report_path = output_dir / f"{file_prefix}{FINALIZATION_FILE}"
    if not report_path.is_file():
        return None
    with report_path.open(encoding="utf-8") as stream:
        report = json.load(stream)
    if report.get("version") != FINALIZATION_VERSION:
        raise SourceFinalizationRequired(
            "Source-finalization contract changed; rerun the producer and finalize(fresh_run=True)"
        )
    if report.get("raw_input_directory") != str(Path(transform.input_base_dir).resolve()):
        raise SourceFinalizationRequired(
            "Selected raw input directory changed; rerun the producer and finalize(fresh_run=True)"
        )
    for name, expected in report.get("members", {}).items():
        path = output_dir / name
        if not path.is_file() or {"bytes": path.stat().st_size, "sha256": _sha256(path)} != expected:
            return None
    if not report.get("members"):
        return None
    verify_finalized_source_files([output_dir / name for name in report["members"]])
    snapshots = report.get("consumed_inputs", {})
    previous = getattr(transform, "consumed_input_snapshots", {})
    if previous and previous != snapshots:
        raise SourceFinalizationRequired(
            "Consumed inputs differ from finalized run; rerun and finalize(fresh_run=True)"
        )
    transform._consumed_input_snapshots = {name: dict(snapshot) for name, snapshot in snapshots.items()}
    producer_audits = report.get("producer_audit_members", {})
    previous_audits = getattr(transform, "producer_audit_snapshots", {})
    if previous_audits and previous_audits != producer_audits:
        raise SourceFinalizationRequired("Producer audit identities differ from finalized run; rerun the producer")
    transform._producer_audit_snapshots = {name: dict(identity) for name, identity in producer_audits.items()}
    transform._producer_audit_directory = str(output_dir.resolve()) if producer_audits else None
    verify_producer_audits(transform)
    if has_optional_inputs(type(transform)):
        previous_optional = transform.optional_consumed_inputs
        recorded_optional = report.get("optional_consumed_inputs")
        if previous_optional["inputs"] and previous_optional != recorded_optional:
            raise SourceFinalizationRequired("Optional input state differs from finalized run; rerun the producer")
        transform._optional_input_states = {name: dict(state) for name, state in recorded_optional["inputs"].items()}
    dependency_binder = getattr(transform, "bind_ontology_dependency_declarations", None)
    if dependency_binder is not None:
        from kg_microbe.utils.ontology_dependency_declarations import OntologyDependencyDeclarations

        dependency_contract = report.get("ontology_dependency_declarations")
        if not isinstance(dependency_contract, dict):
            raise SourceFinalizationRequired(
                "Missing original ontology dependency declaration proof; rerun the producer"
            )
        dependency_binder(
            OntologyDependencyDeclarations(
                output_dir.parent / ONTOLOGIES,
                recorded=dependency_contract,
                recorded_inputs=report.get("inputs"),
            )
        )
    if getattr(transform, "verify_native_inputs", None) is not None:
        transform.producer_native_inputs = report.get("producer_native_inputs")
    _bind_finalization_members(transform, report["members"])
    from kg_microbe.utils.ncit_eight_categories import restore_recorded_guard as restore_ncit_category_guard

    restore_ncit_category_guard(transform, report, report_path)
    verify_consumed_inputs(transform)
    from kg_microbe.utils.finite_envo_po_categories import restore_recorded_guard as restore_envo_po_guard

    restore_envo_po_guard(transform, report, report_path)
    verify_consumed_inputs(transform)
    from kg_microbe.utils.mesh_finite_categories import restore_recorded_guard as restore_mesh_category_guard

    restore_mesh_category_guard(transform, report, report_path)
    verify_consumed_inputs(transform)
    from kg_microbe.transform_utils.gold.taxon_dispositions import restore_gold_declarations

    restore_gold_declarations(transform, report, report_path)
    verify_consumed_inputs(transform)
    transform.finalization_inputs = tuple(item["path"] for item in report.get("inputs", []))
    return report


def _publish_finalization(transform, prepared):
    """Publish one validated staging area, with its exact-byte completion record last."""
    staging, report_path, used_inputs, report = prepared
    raw_input_binding = None
    if "ncbi_taxonomy_authority" in report["consumed_inputs"]:
        raw_input_binding = (Path(report["raw_input_locator"]), Path(report["raw_input_directory"]))
    verify_consumed_inputs(transform, native_output_dir=staging, raw_input_binding=raw_input_binding)
    verify_producer_audits(transform)
    verify_producer_audits(transform, output_dir=staging)
    if raw_input_binding is not None:
        _verify_ncbi_raw_root(transform, raw_input_binding)
    for path in sorted(staging.iterdir(), key=lambda path: (path == report_path, path.name)):
        os.replace(path, Path(transform.output_dir) / path.name)
    transform.finalization_inputs = tuple(str(path.resolve()) for path in sorted(used_inputs))
    return report


def finalize_source(transform, *, file_prefix="", fresh_run=False):
    """Finalize an explicit source bundle, preserving prior audit evidence on exact repeat calls."""
    if not fresh_run:
        previous = _repeat_finalization(transform, file_prefix)
        if previous is not None:
            return previous
    with _stage_source(transform, file_prefix=file_prefix, inherit_audit=not fresh_run) as prepared:
        return _publish_finalization(transform, prepared)


def finalize_selected_sources(transform, output_dirs, *, fresh_run=False):
    """Validate all explicitly selected dataset bundles before publishing any finalizer changes."""
    selected = [Path(path) for path in output_dirs]
    if not selected or len(selected) != len(set(selected)):
        raise SourceFinalizationRequired("Dataset finalization requires a nonempty, distinct output selection")
    reports, pending, used = {}, [], set()
    with ExitStack() as stack:
        for output_dir in selected:
            view = copy(transform)
            view.output_dir = output_dir
            previous = None if fresh_run else _repeat_finalization(view, "")
            if previous is not None:
                reports[str(output_dir)] = previous
                used.update(view.finalization_inputs)
            else:
                pending.append((view, stack.enter_context(_stage_source(view, inherit_audit=not fresh_run))))
        for view, prepared in pending:
            reports[str(view.output_dir)] = _publish_finalization(view, prepared)
            used.update(view.finalization_inputs)
    transform.finalization_inputs = tuple(sorted(used))
    return {"datasets": reports}


@contextmanager
def _stage_source(transform, *, file_prefix="", inherit_audit=False):
    """
    Stage and validate a produced source bundle, then publish it before its success marker.

    Producer ``run`` output may already be visible. This hook provides an
    all-validation-before-publication boundary for its own changes, not a
    cross-file filesystem transaction or rollback of the producer's writes.
    No ontology adapter is opened inside producer workers.
    """
    output_dir, raw_dir = Path(transform.output_dir), Path(transform.input_base_dir)
    # Freeze the root independently of its archive: distinct roots may point
    # to the same taxdump, so archive identity alone cannot bind this choice.
    raw_input_binding = (raw_dir.absolute(), raw_dir.resolve())
    node_paths = sorted(output_dir.glob(f"{file_prefix or '*'}nodes.tsv"))
    edge_paths = sorted(output_dir.glob(f"{file_prefix or '*'}edges.tsv"))
    if not node_paths or not edge_paths:
        raise SourceFinalizationRequired(f"{output_dir}: source finalization requires node and edge TSV files")
    repo_root = Path(__file__).resolve().parents[2]
    _bind_finalization_members(transform, (path.name for path in (*node_paths, *edge_paths)))
    verify_consumed_inputs(transform, raw_input_binding=raw_input_binding)
    producer_audits = verify_producer_audits(transform)
    consumed = getattr(transform, "consumed_input_snapshots", {})
    used_inputs = {
        resolve_data_input(repo_root, declaration, raw_dir)
        for declaration in (*declared_data_inputs(type(transform), repo_root), *SHARED_DATA_INPUTS)
    }
    used_inputs.update(Path(snapshot["path"]) for snapshot in consumed.values())
    from kg_microbe.utils.source_category_authority import SourceCategoryAuthority

    def category_opener(path):
        """Bind selected category authorities to producer-consumed immutable bytes."""
        authority_path = Path(path)
        suffix = "_owl" if authority_path.suffix == ".owl" else ""
        return snapshot_consumed_input(transform, f"category_authority_{authority_path.stem}{suffix}", path)

    from kg_microbe.transform_utils.gold.taxon_dispositions import gold_reference_requests, load_gold_declarations

    gold_requests = gold_reference_requests(
        node_paths,
        edge_paths,
        own_gold=transform.source_name == GOLD,
        quoting=getattr(transform, "TSV_QUOTING", csv.QUOTE_MINIMAL),
        row_reader=_producer_reference_rows,
    )
    gold_guard = load_gold_declarations(transform, gold_requests)
    gold_guard.bind_members(node_paths, edge_paths)
    category_authority = SourceCategoryAuthority(raw_dir, opener=category_opener, gold_declarations=gold_guard)
    transform._ncit_eight_category_guard = category_authority.ncit_eight
    category_authority.ncit_eight.bind_members(path.name for path in node_paths)
    transform._finite_envo_po_category_guard = category_authority._finite_envo_po
    category_authority._finite_envo_po.bind_output_members(path.name for path in node_paths)
    transform._mesh_finite_category_guard = category_authority.mesh_finite
    category_authority.mesh_finite.bind_node_members(node_paths)
    with tempfile.TemporaryDirectory(prefix=".finalize-", dir=output_dir) as temporary:
        staging = Path(temporary)
        for name in producer_audits:
            shutil.copyfile(output_dir / name, staging / name)
        verify_producer_audits(transform)
        verify_producer_audits(transform, output_dir=staging)
        staged_nodes = [staging / path.name for path in node_paths]
        staged_edges = [staging / path.name for path in edge_paths]
        audit_path = staging / f"{file_prefix}source_canonicalization.tsv"
        metadata_candidates = set()
        with audit_path.open("w", encoding="utf-8", newline="") as stream:
            audit = tsv_dict_writer(stream, fieldnames=_AUDIT_COLUMNS)
            audit.writeheader()
            for sources, destinations, is_node in ((node_paths, staged_nodes, True), (edge_paths, staged_edges, False)):
                for source, destination in zip(sources, destinations, strict=True):
                    _stage_representation(
                        source,
                        destination,
                        is_node,
                        getattr(transform, "TSV_QUOTING", csv.QUOTE_MINIMAL),
                        raw_dir / "foodon.json",
                        audit,
                        used_inputs,
                        metadata_candidates,
                        category_authority=category_authority,
                    )
        used_inputs.update(category_authority.source_paths)
        metadata_report = staging / f"{file_prefix}source_metadata_exclusions.tsv"
        metadata_summary = _exclude_imported_metadata(
            transform, staged_nodes, staged_edges, metadata_candidates, metadata_report, used_inputs
        )
        go_present = any(row[ID_COLUMN].startswith("GO:") for path in staged_nodes for row in graph_rows(path))
        if not go_present:
            go_present = any(
                row[column].startswith("GO:")
                for path in staged_edges
                for row in graph_rows(path)
                for column in (SUBJECT_COLUMN, OBJECT_COLUMN)
            )
        from kg_microbe.utils.go_authority import load_go_authority, normalize_go_bundle

        summaries = {"metadata": metadata_summary}
        authority = None
        if go_present:
            authority = load_go_authority(raw_dir)
            used_inputs.add(Path(authority.authority_path))
            used_inputs.update(Path(path) for path in authority.source_paths)
        go_report = staging / f"{file_prefix}go_reference_resolution.tsv"
        prior_go_report = output_dir / go_report.name
        if inherit_audit and prior_go_report.is_file():
            shutil.copyfile(prior_go_report, go_report)
        from kg_microbe.merge_utils.external_node_closure import resolve_external_reference_bundle

        external_report = staging / f"{file_prefix}source_reference_resolution.tsv"
        known_declarations = _dependency_declarations(transform, used_inputs)
        ncbi_present = _bundle_has_ncbi(staged_nodes, staged_edges)
        with ExitStack() as authority_stack:
            taxdump_path = None
            if ncbi_present:
                _verify_ncbi_raw_root(transform, raw_input_binding)
                # Parse the same immutable bytes whose identity the finalizer
                # records, never a changed authority followed by a late digest.
                stream = authority_stack.enter_context(
                    snapshot_consumed_input(
                        transform, "ncbi_taxonomy_authority", raw_dir / "taxdump.tar.gz", binary=True
                    )
                )
                taxdump_path = Path(stream.name)
            summaries["external"] = resolve_external_reference_bundle(
                staged_nodes,
                staged_edges,
                raw_dir,
                external_report,
                discover_references=True,
                include_go=False,
                strict=True,
                quoting=csv.QUOTE_NONE,
                known_declarations=known_declarations,
                consumed_authorities=used_inputs,
                gold_declarations=gold_guard,
                normalize_declared_ncbi=ncbi_present,
                taxdump_path=taxdump_path,
            )
        if ncbi_present:
            _verify_ncbi_raw_root(transform, raw_input_binding)
        for row in graph_rows(external_report, quoting=csv.QUOTE_MINIMAL):
            if row["authority"]:
                used_inputs.add(raw_dir / row["authority"])
        # GO's audit checkpoints describe the final bundle, not intermediate
        # bytes which external declaration/enrichment subsequently changes.
        # External reference declaration/enrichment can introduce new node rows.
        # Apply the same source-owned policy after closure, before fingerprinting;
        # merge never runs this resolver or modifies a finalized category.
        with audit_path.open("a", encoding="utf-8", newline="") as stream:
            audit = tsv_dict_writer(stream, fieldnames=_AUDIT_COLUMNS)
            for path in staged_nodes:
                projected = path.with_suffix(".category.tsv")
                _stage_representation(
                    path,
                    projected,
                    True,
                    csv.QUOTE_NONE,
                    raw_dir / "foodon.json",
                    audit,
                    used_inputs,
                    metadata_candidates,
                    category_authority=category_authority,
                )
                os.replace(projected, path)
        used_inputs.update(category_authority.source_paths)
        # GO records whole-bundle checkpoints. No category/label change may
        # follow this point or the recorded output identity would be stale.
        from kg_microbe.utils.go_imported_restrictions import (
            INVENTORY_KEY,
            ORIGINAL_INPUT_DIRECTORY,
            ImportedGoRestrictionGuard,
        )

        restriction_guard = ImportedGoRestrictionGuard(
            authority,
            consume_input=transform.consume_input,
            normalization_input_dir=output_dir / ORIGINAL_INPUT_DIRECTORY,
        )
        transform._go_imported_restriction_guard = restriction_guard
        summaries["go"] = normalize_go_bundle(
            staged_nodes, staged_edges, authority, go_report, restriction_guard=restriction_guard
        )
        restriction_inventory = restriction_guard.bind_audit(go_report)
        used_inputs.update(Path(identity["path"]) for identity in restriction_guard.identities.values())
        for paths, is_node in ((staged_nodes, True), (staged_edges, False)):
            for path in paths:
                _order_finalized_schema(path, is_node)
        summaries["rows"] = validate_graph_bundle(staged_nodes, staged_edges, require_contract=True)
        verify_consumed_inputs(transform, native_output_dir=staging, raw_input_binding=raw_input_binding)
        verify_producer_audits(transform)
        verify_producer_audits(transform, output_dir=staging)
        consumed = getattr(transform, "consumed_input_snapshots", {})
        used_inputs.update(Path(snapshot["path"]) for snapshot in consumed.values())
        consumed_hashes = {snapshot["path"]: snapshot["sha256"] for snapshot in consumed.values()}
        report = {
            "version": FINALIZATION_VERSION,
            "source": transform.source_name,
            "raw_input_directory": str(raw_input_binding[1]),
            "tsv_quoting": "none",
            "summaries": summaries,
            INVENTORY_KEY: restriction_inventory,
            "ncit_eight_category_authority": category_authority.ncit_eight.contract(),
            "finite_envo_po_category_authority": category_authority._finite_envo_po.contract(),
            "mesh_finite_category_authority": category_authority.mesh_finite.contract(),
            "gold_reference_declarations": gold_guard.contract(),
            "finalizer_code": shared_code_fingerprint(repo_root),
            "members": {
                path.name: {"bytes": path.stat().st_size, "sha256": _sha256(path)}
                for path in [*staged_nodes, *staged_edges]
            },
            "audit_members": {
                path.name: {"bytes": path.stat().st_size, "sha256": _sha256(path)}
                for path in (
                    audit_path,
                    external_report,
                    go_report,
                    metadata_report,
                    *(staging / name for name in producer_audits),
                )
            },
            "producer_audit_members": producer_audits,
            "consumed_inputs": consumed,
            "declared_data_inputs": list(declared_data_inputs(type(transform), repo_root)),
            "inputs": [
                {
                    "path": str(path.resolve()),
                    "sha256": consumed_hashes[str(path.resolve())]
                    if str(path.resolve()) in consumed_hashes
                    else _sha256(path),
                }
                for path in sorted(used_inputs)
            ],
        }
        dependency = getattr(transform, "ontology_dependency_declarations", None)
        if dependency is not None:
            report["ontology_dependency_declarations"] = dependency.contract
        if getattr(transform, "verify_native_inputs", None) is not None:
            report["producer_native_inputs"] = transform.producer_native_inputs
        if has_optional_inputs(type(transform)):
            report["optional_consumed_inputs"] = transform.optional_consumed_inputs
        if "ncbi_taxonomy_authority" in consumed or getattr(type(transform), "OPTIONAL_RAW_CONSUMED_INPUTS", ()):
            report["raw_input_locator"] = str(raw_input_binding[0])
        try:
            producer_file = inspect.getsourcefile(type(transform))
        except TypeError:
            producer_file = None
        if producer_file and Path(producer_file).is_relative_to(repo_root / "kg_microbe" / "transform_utils"):
            code_dir = Path(producer_file).resolve().parent
            # Base Transform and fixture objects do not identify a producer
            # package; never recurse through stdlib or a whole checkout while
            # trying to infer their code provenance.
            if code_dir != repo_root / "kg_microbe" / "transform_utils":
                report["producer_code"] = {
                    "directory": str(code_dir),
                    "fingerprint": code_fingerprint(code_dir, repo_root, getattr(type(transform), "CODE_INPUTS", ())),
                }
        report_path = staging / f"{file_prefix}{FINALIZATION_FILE}"
        with report_path.open("w", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, sort_keys=True)
            stream.write("\n")
        yield staging, report_path, used_inputs, report


def _valid_digest(value):
    """Recognize persisted SHA-256 identities without reading any referenced file."""
    return isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def _valid_member_identities(value):
    """Require local member names with explicit byte-count and digest identities."""
    return (
        isinstance(value, dict)
        and bool(value)
        and all(
            isinstance(name, str)
            and bool(name)
            and Path(name).name == name
            and name not in {".", ".."}
            and isinstance(identity, dict)
            and set(identity) == {"bytes", "sha256"}
            and type(identity["bytes"]) is int
            and identity["bytes"] >= 0
            and _valid_digest(identity["sha256"])
            for name, identity in value.items()
        )
    )


def _valid_input_identity(value):
    """Require an explicit input path and immutable digest before candidate selection."""
    return (
        isinstance(value, dict)
        and set(value) == {"path", "sha256"}
        and isinstance(value["path"], str)
        and bool(value["path"])
        and _valid_digest(value["sha256"])
    )


def _validate_finalization_record_shape(report, report_path):
    """Fail closed on malformed old or current records; staleness is assessed per candidate later."""
    valid = (
        isinstance(report, dict)
        and type(report.get("version")) is int
        and isinstance(report.get("source"), str)
        and bool(report["source"])
        and isinstance(report.get("raw_input_directory"), str)
        and bool(report["raw_input_directory"])
        and _valid_digest(report.get("finalizer_code"))
        and _valid_member_identities(report.get("members"))
        and _valid_member_identities(report.get("audit_members"))
        and isinstance(report.get("inputs"), list)
        and all(_valid_input_identity(item) for item in report["inputs"])
        and isinstance(report.get("consumed_inputs", {}), dict)
        and all(
            isinstance(name, str) and bool(name) and _valid_input_identity(item)
            for name, item in report.get("consumed_inputs", {}).items()
        )
    )
    producer = report.get("producer_code") if isinstance(report, dict) else None
    if producer is not None:
        valid = valid and (
            isinstance(producer, dict)
            and isinstance(producer.get("directory"), str)
            and bool(producer["directory"])
            and _valid_digest(producer.get("fingerprint"))
        )
    if not valid:
        raise SourceFinalizationRequired(f"Malformed source finalization record: {report_path}; rerun kg transform")


def verify_finalized_source_files(paths):
    """Require exact prepared graph bytes and unchanged authority inputs before public merge."""
    records, authority_hashes, record_errors = {}, {}, {}
    record_admissions, accepted_admissions = {}, {}
    repo_root = Path(__file__).resolve().parents[2]
    current_finalizer = shared_code_fingerprint(repo_root)
    for filename in paths:
        path = Path(filename)
        if not path.is_file():
            raise SourceFinalizationRequired(f"Missing configured graph input: {path}")
        directory = path.parent
        if directory not in records:
            records[directory] = []
            for report_path in sorted(directory.glob(f"*{FINALIZATION_FILE}")):
                try:
                    with report_path.open(encoding="utf-8") as stream:
                        report = json.load(stream)
                except (OSError, ValueError) as exc:
                    raise SourceFinalizationRequired(f"Unreadable source finalization record: {report_path}") from exc
                _validate_finalization_record_shape(report, report_path)
                # A full v2 producer rerun does not delete older scoped v1
                # receipts. Retain those files as evidence, but never use
                # them to admit a graph under the current source contract.
                # Malformed records above and unfamiliar versions below
                # remain hard failures, not silently ignored candidates.
                if report["version"] == 1:
                    continue
                if report.get("version") != FINALIZATION_VERSION:
                    raise SourceFinalizationRequired(f"Unsupported source finalization record: {report_path}")
                records[directory].append((report_path, report))
        candidates = [(name, report) for name, report in records[directory] if path.name in report.get("members", {})]
        actual = {"bytes": path.stat().st_size, "sha256": _sha256(path)}
        candidates = [(name, report) for name, report in candidates if report["members"][path.name] == actual]
        if not candidates:
            raise SourceFinalizationRequired(f"{path}: absent/stale finalization record; rerun kg transform")
        # A valid later full-ontology record can supersede an older scoped
        # record even if the graph bytes are identical. Never select a stale
        # narrower record before checking each candidate's actual authorities.
        for record_path, report in sorted(candidates, key=lambda item: len(item[1]["members"])):
            if record_path not in record_errors:
                error = None
                if report.get("finalizer_code") != current_finalizer:
                    error = "source-finalization code changed; rerun kg transform"
                producer = report.get("producer_code")
                code_inputs = getattr(_registered_producer(report), "CODE_INPUTS", ()) if producer else ()
                if producer and producer["fingerprint"] != code_fingerprint(
                    Path(producer["directory"]), repo_root, code_inputs
                ):
                    error = "producer code changed; rerun kg transform"
                try:
                    record_admissions[record_path] = _verify_recorded_consumed_inputs(report, report_path=record_path)
                except SourceFinalizationRequired as exc:
                    error = str(exc)
                for authority in report.get("inputs", []):
                    authority_path = Path(authority["path"])
                    if authority_path not in authority_hashes:
                        authority_hashes[authority_path] = _sha256(authority_path) if authority_path.is_file() else None
                    if authority_hashes[authority_path] != authority["sha256"]:
                        error = f"consumed authority changed or missing: {authority_path}"
                audits = report.get("audit_members", {})
                if not audits:
                    error = "missing mandatory audit-member identities; rerun kg transform"
                for name, expected in audits.items():
                    audit_path = record_path.parent / name
                    if (
                        not audit_path.is_file()
                        or {"bytes": audit_path.stat().st_size, "sha256": _sha256(audit_path)} != expected
                    ):
                        error = f"mandatory audit report changed or missing: {audit_path}"
                record_errors[record_path] = error
            if record_errors[record_path] is None:
                if record_admissions.get(record_path) is not None:
                    accepted_admissions[record_path] = record_admissions[record_path]
                break
        else:
            raise SourceFinalizationRequired(f"{record_path}: {record_errors[record_path]}")
    for admission in accepted_admissions.values():
        admission.verify(metadata_only=True)


def write_merge_validation_report(node_path, edge_path, report_path, *, native_declarations=None):
    """Validate a merged pair without semantic edits; keep the legacy audit member name explicit."""
    counts = validate_graph_bundle(
        [node_path], [edge_path], require_closure=True, require_contract=True, native_declarations=native_declarations
    )
    with atomic_write(report_path, encoding="utf-8", newline="") as stream:
        writer = tsv_dict_writer(
            stream, fieldnames=["check", "status", "nodes", "edges", "audited_native_nameless_nodes"]
        )
        writer.writeheader()
        writer.writerow(
            {
                "check": "canonical_representation_and_endpoint_closure_no_semantic_rewrites",
                "status": "pass",
                "audited_native_nameless_nodes": 0,
                **counts,
            }
        )
    return counts
