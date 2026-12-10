"""Merging module."""

import os
import shutil
import tarfile
import tempfile
import time
from contextlib import contextmanager
from copy import deepcopy
from functools import partial
from pathlib import Path
from typing import Dict, List, Optional

import networkx as nx  # type: ignore
import yaml

from kg_microbe.merge_utils import source_participation
from kg_microbe.merge_utils.artifact_manifest import (
    build_provenance,
    file_identity,
    write_graph_archive,
    write_loose_manifest,
)
from kg_microbe.merge_utils.invariants import check_merged_invariants, unmerged_declaration_files
from kg_microbe.merge_utils.merge_contract import validate_merge_semantics
from kg_microbe.merge_utils.progress import merge_phase
from kg_microbe.merge_utils.source_qualifications import (
    QUALIFICATION_SUFFIX,
    admitted_ingredient_selection,
    package_qualifications,
    selected_qualifications,
)
from kg_microbe.merge_utils.stats_provenance import STATS_OPERATION, annotate_graph_stats, stats_filename_from_config
from kg_microbe.utils.atomic_io import atomic_write
from kg_microbe.utils.graph_schema import validate_canonical_tsv
from kg_microbe.utils.source_finalization import verify_finalized_source_files, write_merge_validation_report


def merge(*args, reviewed_mediadive=False, **kwargs):
    """Invoke KGX with local schema and provenance-preserving graph export (#1049)."""
    config_path = args[0] if args else kwargs["merge_config"]
    config = parse_load_config(config_path)
    _validate_release_destinations(config)
    _validate_publication_paths(config, Path(config_path))
    from kg_microbe.utils.biolink_model import prepare_kgx

    prepare_kgx()
    from kgx import transformer as transformer_module
    from kgx.cli import cli_utils

    from kg_microbe.merge_utils.kgx_source import (
        ProvenancePreservingTransformer,
        RelationAwareGraphSink,
        RelationAwareGraphSource,
        RelationAwareTsvSink,
        direct_export_scope,
        merge_assertion_graphs,
        parse_source,
    )
    from kg_microbe.merge_utils.local_context import local_prefix_context, permanent_mim_scope

    original_transformer = cli_utils.Transformer
    original_parser = cli_utils.parse_source
    original_graph_merge = cli_utils.merge_all_graphs
    original_sink = transformer_module.GraphSink
    original_graph_source = transformer_module.SOURCE_MAP["graph"]
    original_tsv_sinks = {name: transformer_module.SINK_MAP[name] for name in ("tsv", "csv")}

    cli_utils.Transformer = ProvenancePreservingTransformer
    cli_utils.parse_source = partial(parse_source, reviewed_mediadive=True) if reviewed_mediadive else parse_source
    cli_utils.merge_all_graphs = merge_assertion_graphs
    transformer_module.GraphSink = RelationAwareGraphSink
    transformer_module.SOURCE_MAP["graph"] = RelationAwareGraphSource
    transformer_module.SINK_MAP.update({name: RelationAwareTsvSink for name in original_tsv_sinks})
    try:
        selected_sources = args[1] if len(args) > 1 else kwargs.get("source")
        stable_mim = permanent_mim_scope(
            selected_sources or config["merged_graph"].get("source", {}), reviewed_mediadive=reviewed_mediadive
        )
        with (
            local_prefix_context(stable_mim=stable_mim),
            direct_export_scope(parse_load_config(config_path), selected_sources),
        ):
            return cli_utils.merge(*args, **kwargs)
    finally:
        cli_utils.Transformer = original_transformer
        cli_utils.parse_source = original_parser
        cli_utils.merge_all_graphs = original_graph_merge
        transformer_module.GraphSink = original_sink
        transformer_module.SOURCE_MAP["graph"] = original_graph_source
        transformer_module.SINK_MAP.update(original_tsv_sinks)


def parse_load_config(yaml_file: str) -> Dict:
    """
    Parse load config YAML.

    :param yaml_file: A string pointing to a KGX compatible config YAML.
    :return: Dict: The config as a dictionary.
    """
    with open(yaml_file) as yamlf:
        config = yaml.safe_load(yamlf)  # , Loader=yaml.FullLoader)
    return config


def _assert_sources_exist(yaml_file: str, sources: List[str]) -> None:
    """
    Fail before parsing anything if a requested source is not in the config.

    KGX indexes the config dict directly, so an unknown key surfaces as a
    bare ``KeyError: 'foo'`` only after the run is underway. A merge is a
    long, expensive operation; a typo should not be discovered an hour in.

    :param yaml_file: Path to the KGX merge config.
    :param sources: Source keys requested on the command line.
    :raises KeyError: If any requested source is absent from the config.
    """
    with open(yaml_file, "r") as fh:
        config = yaml.safe_load(fh)
    available = set((config.get("merged_graph", {}) or {}).get("source", {}) or {})
    unknown = [s for s in sources if s not in available]
    if unknown:
        raise KeyError(f"Source(s) {sorted(unknown)} not in {yaml_file}. Available: {sorted(available)}")


def _validate_release_destinations(config: Dict) -> Dict:
    """Reject unsupported or colliding release outputs before admission, loading, or staging."""
    graph = config.get("merged_graph") if isinstance(config, dict) else None
    destinations = graph.get("destination") if isinstance(graph, dict) else None
    if not isinstance(destinations, dict) or not destinations:
        raise ValueError("merged_graph.destination must be a nonempty mapping of named TSV release destinations")
    claimed = {}
    for name, destination in destinations.items():
        prefix = f"Merge destination {name!r}"
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{prefix}: destination name must be a nonempty string")
        if not isinstance(destination, dict):
            raise ValueError(f"{prefix}: expected a mapping with format, filename, and optional compression")
        if destination.get("format") != "tsv":
            raise ValueError(f"{prefix}: unsupported format {destination.get('format')!r}; releases require 'tsv'")
        compression = destination.get("compression")
        if compression is not None and compression != "tar.gz":
            raise ValueError(f"{prefix}: unsupported compression {compression!r}; use null/omitted or 'tar.gz'")
        filename = destination.get("filename")
        if (
            not isinstance(filename, str)
            or not filename.strip()
            # Path removes terminal dots, unlike raw basename-plus-suffix
            # construction. Require an actual basename at every boundary.
            or filename.rsplit("/", 1)[-1] in {"", "."}
            or any(control in filename for control in "\x00\t\r\n")
        ):
            raise ValueError(f"{prefix}: filename must be a nonempty relative graph basename, not {filename!r}")
        base = Path(filename)
        if base.is_absolute() or ".." in base.parts or not base.name:
            raise ValueError(f"{prefix}: filename must stay inside output_directory: {filename!r}")
        # Include private loose transport paths even for compressed releases.
        # An output file must never also be another destination's directory.
        # Case-folded comparison makes the contract safe on default macOS and
        # other case-insensitive filesystems, not just on Linux CI.
        suffixes = (
            "_nodes.tsv",
            "_edges.tsv",
            "_reference_resolution.tsv",
            "_manifest.json",
            source_participation.SUFFIX,
            ".tar.gz",
            QUALIFICATION_SUFFIX,
        )
        for suffix in suffixes:
            artifact = Path(f"{base}{suffix}".casefold())
            for previous, owner in claimed.items():
                if artifact == previous or artifact in previous.parents or previous in artifact.parents:
                    raise ValueError(f"{prefix}: output path {artifact} conflicts with destination {owner!r}")
            claimed[artifact] = name
    validate_merge_semantics(config)
    return destinations


def load_and_merge(
    yaml_file: str,
    processes: int = 1,
    sources: Optional[List[str]] = None,
    *,
    required_mediadive_ingredient: Optional[str] = None,
    ingredient_release_gate: Optional[str] = None,
) -> nx.MultiDiGraph:
    """
    Load and merge sources defined in the config YAML.

    ``sources`` restricts the merge to a subset of the config's sources.
    KGX holds every source's graph in the parent process at once —
    ``kgx.cli.cli_utils.merge`` collects them all before calling
    ``merge_all_graphs`` — so peak memory scales with the whole set, not
    with the largest member. Merging in stages is the only way to keep a
    very large source (PREGO: 44.7M edges) from coexisting with all the
    others.

    :param yaml_file: A string pointing to a KGX compatible config YAML.
    :param processes: Number of processes to use. Each concurrent process
        holds its own source graph, so raising this raises peak memory.
    :param sources: Optional subset of source keys to merge. None merges all.
    :return: The pre-serialization KGX in-memory graph. Serialization projection
        affects the published TSV/archive, not this returned object; use its
        manifest for final byte identity and row counts. No post-merge semantic
        repairs are permitted. Sources must be explicitly finalized first.
    :raises KeyError: If a requested source is absent from the config.
    :raises ValueError: If any release destination is unsupported, malformed, or colliding.
    """
    config = parse_load_config(yaml_file)
    _validate_release_destinations(config)
    _validate_publication_paths(config, Path(yaml_file))
    if sources:
        _assert_sources_exist(yaml_file, sources)
    candidate_source = None
    download_pair = None
    if ingredient_release_gate is not None:
        from kg_microbe.ingredient_release_acceptance import assess, validate_selection
        from kg_microbe.utils.ingredient_bundle_contract import canonical_json

        candidate_source = validate_selection(config, Path(yaml_file), sources)
        report, _ = assess(Path(ingredient_release_gate), expected_source=candidate_source)
        download_pair = report.get("mim_download_pair")
        pending = set(report["blockers"]) - {"final_archive_ingredient_occurrences_unverified"}
        if pending:
            raise ValueError("Production ingredient acceptance blocked: " + ", ".join(sorted(pending)))
    admission = _assert_sources_finalized(yaml_file, sources)
    if admission is not None:
        # Admission can be expensive. Do not validate destinations from one
        # configuration epoch and publish paths from another admitted epoch.
        admission.verify(metadata_only=True)
        if parse_load_config(yaml_file) != config:
            raise ValueError("Merge configuration changed during source admission; retry with one configuration")
        admission.verify(metadata_only=True)
        _validate_publication_paths(
            config,
            Path(yaml_file),
            protected_paths=(
                *getattr(admission, "identities", {}),
                *getattr(admission, "absent", ()),
                *getattr(admission, "trees", {}),
            ),
        )
    selected_paths = [
        _source_filename_at_original_location(value, Path(yaml_file).resolve().parent)
        for name, source in config["merged_graph"].get("source", {}).items()
        if not sources or name in sources
        for value in (
            [source["input"]["filename"]]
            if isinstance(source["input"]["filename"], str)
            else source["input"]["filename"]
        )
    ]
    qualifications = selected_qualifications(admission, selected_paths)
    from kg_microbe.ingredient_review_profiles import PROFILES

    ingredient_profile, _ = admitted_ingredient_selection(qualifications)
    namespace_options = {"reviewed_mediadive": True} if ingredient_profile in PROFILES else {}
    participating = source_participation.graph_inputs(
        config,
        Path(yaml_file),
        sources,
        admission,
        lambda filename: _source_filename_at_original_location(filename, Path(yaml_file).resolve().parent),
    )
    if required_mediadive_ingredient is not None:
        from kg_microbe.transform_utils.mediadive.reviewed_ingredient import require_selection

        require_selection(required_mediadive_ingredient, qualifications)
    registry = getattr(admission, "mim_registry_build", None)
    selected_names = config["merged_graph"].get("source", {}) if not sources else sources
    if (
        "mim_registry" in selected_names
        or any(Path(value).parent.name == "mim_registry" for value in selected_paths)
        or registry
    ):
        from kg_microbe.transform_utils.mim_registry.mim_registry import merge_build

        registry = merge_build(config, admission, selected_paths, _validate_publication_paths(config, Path(yaml_file)))
    # KGX writes the destination before post-processing starts. Never give it
    # a published pathname: a later required failure must preserve the old
    # artifact, not merely propagate after KGX has already overwritten it.
    with _staged_merge_configuration(yaml_file) as (staged_config, staged_output, final_output, stats_outputs):
        merged_graph = merge(
            str(staged_config), source=list(sources) if sources else None, processes=processes, **namespace_options
        )
        # Pin ALL first-write pairs before any report runs, including reports
        # for an earlier destination. Packaging already hashes bytes as it
        # writes; compare those hashes rather than add another terminal scan.
        staged_destinations = parse_load_config(str(staged_config))["merged_graph"]["destination"]
        with merge_phase("serialization-identity", unit="files") as progress:
            identities = {}
            for destination in staged_destinations.values():
                for suffix in ("_nodes.tsv", "_edges.tsv"):
                    path = staged_output / f"{destination['filename']}{suffix}"
                    identities[path] = file_identity(path)
                    progress.advance(1)
        failed_stats = _cleanup_merged_outputs(
            str(staged_config),
            original_yaml_file=yaml_file,
            published_output_dir=final_output,
            expected_graph_members=identities,
            native_declarations=getattr(admission, "gold_native_declarations", None),
            source_qualifications=qualifications,
            **({"admitted_graph_inputs": participating} if participating is not None else {}),
            **({"registry_receipt": registry.receipt} if registry else {}),
            **({"ingredient_download_pair": download_pair} if download_pair is not None else {}),
        )
        if admission is not None:
            admission.verify()
        if registry:
            registry.verify_archive(staged_output)
            admission.verify()
        if ingredient_release_gate is not None:
            for destination in staged_destinations.values():
                report, _ = assess(
                    Path(ingredient_release_gate),
                    expected_source=candidate_source,
                    archive=staged_output / (destination["filename"] + ".tar.gz"),
                    staged_build_manifest=(
                        staged_output / (destination["filename"] + source_participation.SUFFIX),
                        final_output / (destination["filename"] + source_participation.SUFFIX),
                    ),
                )
                if canonical_json(report.get("mim_download_pair")) != canonical_json(download_pair):
                    raise ValueError("MIM download pair changed during ingredient release acceptance")
                if not report["production_ready"]:
                    raise ValueError("Incomplete production ingredient archive: " + ", ".join(report["blockers"]))
        written = _publish_staged_outputs(staged_output, final_output, stats_outputs, failed_stats)
        _warn_about_stale_siblings(final_output, written)
    return merged_graph


def _merged_input_files(config) -> List[Path]:
    """Return the graph files a parsed merge configuration reads, as written in it."""
    files = []
    for source in (config.get("merged_graph", {}).get("source") or {}).values():
        values = (source.get("input") or {}).get("filename") or []
        files.extend(Path(value) for value in ([values] if isinstance(values, str) else values))
    return files


def _assert_sources_finalized(yaml_file, sources=None):
    """Require prepared graph bytes by default, independent of their directory or current working path."""
    from kg_microbe.merge_utils.source_admission import SourceAdmission

    admission = SourceAdmission()
    admission.capture(yaml_file)
    config = parse_load_config(yaml_file)
    allow = config.get("configuration", {}).get("allow_unfinalized_sources", False)
    if not isinstance(allow, bool):
        raise ValueError("configuration.allow_unfinalized_sources must be a boolean")
    if allow:
        print("[merge-validation] WARNING: DIAGNOSTIC OPT-OUT allow_unfinalized_sources=true; not a finalized release")
        admission.verify(metadata_only=True)
        return admission
    filenames = []
    for name, source in (config.get("merged_graph", {}).get("source") or {}).items():
        if sources and name not in sources:
            continue
        inputs = source.get("input") or {}
        values = inputs.get("filename") or []
        values = [values] if isinstance(values, str) else values
        for value in values:
            lexical = Path(value)
            if not lexical.is_absolute() and not lexical.exists():
                lexical = Path(yaml_file).resolve().parent / lexical
            admission.bind_path(lexical)
            filenames.append(
                admission.capture_resolution(
                    _source_filename_at_original_location, value, Path(yaml_file).resolve().parent
                )
            )
    verify_finalized_source_files(filenames)
    from kg_microbe.merge_utils.source_freshness import verify_source_freshness

    return verify_source_freshness(filenames, admission=admission)


def _source_filename_at_original_location(filename: str, config_dir: Path) -> str:
    """Preserve KGX's existing-path-first, config-directory-second source resolution."""
    path = Path(filename)
    if path.is_absolute() or path.exists():
        return str(path.resolve())
    return str((config_dir / path).resolve())


def _validate_publication_paths(config: Dict, config_file: Path, *, protected_paths=()) -> Path:
    """Never publish a report or graph over admitted inputs, configuration, or another output."""
    config_file = config_file.absolute()
    configured = config.get("configuration", {}).get("output_directory")
    configured_output = Path(configured or "output")
    final_output = (
        configured_output
        if configured_output.is_absolute() or not configured
        else config_file.parent / configured_output
    ).resolve()
    protected = [config_file.resolve(), *(Path(path).resolve() for path in protected_paths)]
    graph = config["merged_graph"]
    for source in graph.get("source", {}).values():
        values = source["input"].get("filename", [])
        values = [values] if isinstance(values, str) else values
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            raise ValueError("Source input filename must be a string or list of strings")
        protected.extend(Path(_source_filename_at_original_location(value, config_file.parent)) for value in values)
    outputs = []
    for destination in graph["destination"].values():
        for suffix in (
            "_nodes.tsv",
            "_edges.tsv",
            "_reference_resolution.tsv",
            "_manifest.json",
            source_participation.SUFFIX,
            ".tar.gz",
            QUALIFICATION_SUFFIX,
        ):
            outputs.append((final_output / f"{destination['filename']}{suffix}").resolve())
    stats = [Path(operation["args"]["filename"]).resolve() for operation in graph.get("operations", [])]

    def overlaps(first, second):
        """Recognize equality and file/directory conflicts across supported platforms."""
        # Match the destination contract's portability to case-insensitive filesystems.
        left, right = Path(str(first).casefold()), Path(str(second).casefold())
        return left == right or left in right.parents or right in left.parents

    for output in (*outputs, *stats):
        for source in protected:
            if overlaps(output, source):
                raise ValueError(f"Merge publication path {output} conflicts with input/configuration {source}")
    for position, path in enumerate(stats):
        for other in (*outputs, *stats[:position]):
            if overlaps(path, other):
                raise ValueError(f"Statistics publication path {path} conflicts with another output {other}")
    return final_output


@contextmanager
def _staged_merge_configuration(yaml_file: str):
    """Redirect file publication into a unique same-filesystem workspace without editing user YAML."""
    config_file = Path(yaml_file).absolute()
    config = deepcopy(parse_load_config(str(config_file)))
    _validate_release_destinations(config)
    final_output = _validate_publication_paths(config, config_file)
    final_output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{final_output.name}.merge-", dir=final_output.parent) as temporary:
        staging = Path(temporary)
        staged_output = staging / "graph"
        staged_output.mkdir()
        config.setdefault("configuration", {})["output_directory"] = str(staged_output)
        graph = config.get("merged_graph", {})
        for source in (graph.get("source") or {}).values():
            inputs = source.get("input") or {}
            filenames = inputs.get("filename")
            if filenames:
                inputs["filename"] = [
                    _source_filename_at_original_location(filename, config_file.parent)
                    for filename in ([filenames] if isinstance(filenames, str) else filenames)
                ]
        for destination in (graph.get("destination") or {}).values():
            filename = destination.get("filename")
            if not filename:
                continue
            base = Path(filename[0] if isinstance(filename, list) else filename)
            if base.is_absolute() or ".." in base.parts:
                raise ValueError(f"Merge destination filename must stay inside output_directory: {filename}")
            (staged_output / base).parent.mkdir(parents=True, exist_ok=True)
            # Only the release packager creates the archive, after graph-wide
            # validation, stats and provenance preparation. The public config
            # remains unchanged and supplies its requested packaging below.
            if destination.get("format") == "tsv" and destination.get("compression") == "tar.gz":
                destination["compression"] = None

        # KGX graph-operation filenames are interpreted relative to the process
        # cwd, not the config directory. Preserve that location on publication.
        stats_outputs = {}
        operation_lists = [graph.get("operations") or []]
        operation_lists.extend(source.get("operations") or [] for source in (graph.get("source") or {}).values())
        for operations in operation_lists:
            for operation in operations:
                if operation.get("name") != STATS_OPERATION:
                    continue
                args = operation.get("args") or {}
                if not args.get("filename"):
                    continue
                published = Path(args["filename"]).resolve()
                staged = stats_outputs.setdefault(published, staging / "stats" / f"{len(stats_outputs)}.yaml")
                staged.parent.mkdir(exist_ok=True)
                args["filename"] = str(staged)
        staged_config = staging / "merge.yaml"
        with staged_config.open("w", encoding="utf-8", newline="\n") as stream:
            yaml.safe_dump(config, stream, sort_keys=False)
        yield staged_config, staged_output, final_output, stats_outputs


def _publish_staged_outputs(
    staged_output: Path, final_output: Path, stats_outputs: Dict, failed_stats: Optional[set] = None
) -> set:
    """Publish completed files only after all required preparation; renames are per-file, not a transaction."""
    staged_files = sorted(path for path in staged_output.rglob("*") if path.is_file())
    for path in staged_files:
        if path.is_symlink():
            raise ValueError(f"Staged graph output must be a regular file, not a symlink: {path}")
    # Optional stats can live on another filesystem; their small atomic copy
    # is separate from graph publication and never puts an archive at risk.
    for published, staged in stats_outputs.items():
        if staged.is_file() and staged not in (failed_stats or set()):
            try:
                with staged.open("rb") as source, atomic_write(published, "wb") as target:
                    shutil.copyfileobj(source, target)
            except OSError as exc:
                print(f"[merge-stats] publication skipped: {exc}")
    written = set()
    # Ship archive/manifest markers last. This does not claim cross-file
    # atomicity for loose pairs or several independent destinations.
    staged_files.sort(
        key=lambda path: (
            path.name.endswith(source_participation.SUFFIX),
            path.name.endswith((".tar.gz", "_manifest.json")),
        )
    )
    for staged in staged_files:
        published = final_output / staged.relative_to(staged_output)
        published.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged, published)
        written.add(published)
    return written


def _repo_root() -> Path:
    """Return the checkout root; merge configs and stats paths are relative to it."""
    return Path(__file__).resolve().parents[2]


def _cleanup_merged_outputs(
    yaml_file: str,
    original_yaml_file: Optional[str] = None,
    published_output_dir: Optional[Path] = None,
    expected_graph_members: Optional[Dict] = None,
    native_declarations=None,
    source_qualifications=(),
    admitted_graph_inputs=None,
    registry_receipt=None,
    ingredient_download_pair=None,
) -> set:
    r"""
    Validate canonical KGX serialization and package the result without rewriting it.

    The serializer emits canonical columns and literal LF text on its first
    write. Schema/provenance drift fails here instead of being migrated after
    merge. Source finalization owns audited legacy compatibility.

    Identity, category and ontology-reference decisions happen in source
    finalization, before KGX. This function never consults live raw ontology
    authorities or repairs biological assertions. Required validation and
    manifest failures propagate before staged publication; optional reports
    and statistics retain their isolated failure behavior.

    Handles both the uncompressed TSV pair and the tar.gz archive. Returns
    optional stats paths whose annotation failed, so staging can withhold
    those files without suppressing a valid graph publication.
    """
    config = parse_load_config(yaml_file)
    destinations = _validate_release_destinations(config)
    provenance_config = Path(original_yaml_file or yaml_file)
    output_dir = Path(config.get("configuration", {}).get("output_directory", "data/merged"))
    requested_destinations = (
        _validate_release_destinations(parse_load_config(original_yaml_file)) if original_yaml_file else destinations
    )

    # Accumulated across every supported destination: "did this run write it"
    # is a property of the whole run. Warning per-destination made each one
    # report the others' fresh output as stale (#848).
    written: set = set()
    failed_stats: set = set()
    pending_packages = []
    from kg_microbe.merge_utils.source_qualifications import admitted_ingredient_selection

    ingredient_profile, ingredient_manifest_sha = admitted_ingredient_selection(source_qualifications)

    for destination_name, dest in destinations.items():
        compression = requested_destinations.get(destination_name, dest).get("compression")
        base = dest.get("filename")
        if not base:
            continue
        nodes_file = output_dir / f"{base}_nodes.tsv"
        edges_file = output_dir / f"{base}_edges.tsv"
        reference_report = output_dir / f"{base}_reference_resolution.tsv"
        archive = output_dir / f"{base}.tar.gz"

        # Compatibility for callers passing an already archived graph. Public
        # load_and_merge always requests loose private TSVs and never enters
        # this branch. Even compatibility callers must pass all validators.
        if compression == "tar.gz" and archive.is_file() and not (nodes_file.is_file() and edges_file.is_file()):
            if original_yaml_file:
                raise ValueError("Canonical staged TSVs missing; unexpected pre-validation archive")
            print(f"[merge-validation] reading existing {archive.name}; no TSV rewrites")
            with tarfile.open(archive, "r:gz") as tar:
                # Read only the requested graph pair. In particular do not
                # unpack a generic manifest.json over another destination's
                # manifest, or trust arbitrary paths/links from an old archive.
                for graph_file in (nodes_file, edges_file):
                    member = tar.getmember(graph_file.name)
                    if not member.isfile():
                        raise ValueError(f"Graph member must be a regular file: {member.name}")
                    with tar.extractfile(member) as source, atomic_write(graph_file, "wb") as target:
                        shutil.copyfileobj(source, target)

        if not nodes_file.is_file() or not edges_file.is_file():
            raise FileNotFoundError(f"Merge destination is missing its TSV pair: {nodes_file}, {edges_file}")
        expected_members = {
            path.name: expected_graph_members[path] if expected_graph_members is not None else file_identity(path)
            for path in (nodes_file, edges_file)
        }
        if edges_file.is_file():
            # Semantic decisions belong to source finalization (#1082).
            # Merge checks the result without consulting live raw authorities
            # or remapping categories, identities or original assertions.
            # The required report includes schema/provenance validation; do
            # not add a second redundant full-file contract scan here.
            with merge_phase("validation") as progress:
                native_options = {} if native_declarations is None else {"native_declarations": native_declarations}
                validation_counts = write_merge_validation_report(
                    nodes_file, edges_file, reference_report, **native_options
                )
                progress.advance(validation_counts.get("nodes", 0) + validation_counts.get("edges", 0))
            print(f"[merge-validation] {base}: {validation_counts}; no semantic rewrites", flush=True)
            # Checked here rather than in each transform: a transform can only
            # police the edges it writes, and kgmicrobe.strain is a namespace
            # several sources mint into (#896).
            #
            # Optional diagnostics must not decide whether the artifact ships
            # (#914). Required normalization/manifest/publication failures,
            # unlike this report, propagate to the caller (#1075).
            try:
                check_merged_invariants(
                    edges_file,
                    output_dir,
                    nodes_file=nodes_file,
                    native_declarations=native_declarations,
                    unmerged_declarations=unmerged_declaration_files(_merged_input_files(config)),
                )
            except Exception as exc:  # noqa: BLE001
                print(f"[merge-invariants] check skipped: {exc}")
            # The stats file KGX wrote says nothing about what produced it and
            # cannot name a METPO predicate (#1013, #993). Annotate it here,
            # while the loose edges file exists. Same isolation as above: a
            # bookkeeping failure must not stop the archive from shipping.
            stats_name = stats_filename_from_config(config)
            if stats_name:
                try:
                    annotate_graph_stats(
                        Path(stats_name),
                        edges_file,
                        provenance_config,
                        _repo_root(),
                        edges_archive=(published_output_dir or output_dir) / archive.relative_to(output_dir)
                        if compression == "tar.gz"
                        else None,
                        published_edges_file=(published_output_dir or output_dir) / edges_file.relative_to(output_dir),
                        finalized_nodes_file=nodes_file,
                    )
                    print(f"[merge-stats] {stats_name}: provenance and raw predicate counts written")
                except Exception as exc:  # noqa: BLE001
                    print(f"[merge-stats] annotation skipped: {exc}")
                    # Keep the failed staged file private, rather than publish
                    # pre-normalization stats as a description of this graph.
                    failed_stats.add(Path(stats_name))

        if not nodes_file.is_file() or not edges_file.is_file():
            raise FileNotFoundError(f"Post-serialization graph member missing: {nodes_file}, {edges_file}")
        if nodes_file.is_file() and edges_file.is_file():
            stats_name = stats_filename_from_config(config)
            provenance = build_provenance(
                provenance_config, _repo_root(), ignore=(Path(stats_name),) if stats_name else ()
            )
            diagnostic = config.get("configuration", {}).get("allow_unfinalized_sources", False)
            provenance["source_finalization"] = {"required": not diagnostic, "diagnostic_opt_out": diagnostic}
            if admitted_graph_inputs is not None:
                provenance["admitted_graph_inputs"] = admitted_graph_inputs
            qualification_files, qualification_identities, qualifications = package_qualifications(
                source_qualifications, output_dir, base
            )
            if qualifications:
                provenance["source_qualifications"] = qualifications
            if registry_receipt is not None:
                provenance["mim_registry"] = registry_receipt
            if ingredient_download_pair is not None:
                provenance["mim_download_pair"] = ingredient_download_pair
            expected_members.update(qualification_identities)
            pending_packages.append(
                (
                    base,
                    compression,
                    nodes_file,
                    edges_file,
                    reference_report,
                    archive,
                    provenance,
                    expected_members,
                    qualification_files,
                )
            )
            written.update(qualification_files)

        written |= {nodes_file, edges_file, reference_report, archive}

    # Finish EVERY report before packaging ANY destination. Otherwise a later
    # optional callback could edit an earlier loose pair after its manifest
    # had already passed the first-write comparison.
    for (
        base,
        compression,
        nodes_file,
        edges_file,
        reference_report,
        archive,
        provenance,
        expected_members,
        qualification_files,
    ) in pending_packages:
        if compression == "tar.gz":
            with merge_phase("packaging", unit="members") as progress:
                _rewrite_tarball(
                    archive,
                    [nodes_file, edges_file, reference_report, *qualification_files],
                    provenance=provenance,
                    expected_members=expected_members,
                )
                if ingredient_profile:
                    from kg_microbe.transform_utils.mediadive.reviewed_ingredient import verify_archive

                    verify_archive(archive, base, ingredient_profile, ingredient_manifest_sha)
                if admitted_graph_inputs is not None:
                    receipt = output_dir / (base + source_participation.SUFFIX)
                    source_participation.write_receipt(receipt, archive, admitted_graph_inputs)
                    written.add(receipt)
                progress.advance(3 + len(qualification_files))
            nodes_file.unlink(missing_ok=True)
            edges_file.unlink(missing_ok=True)
        else:
            manifest_file = output_dir / f"{base}_manifest.json"
            with merge_phase("manifest", unit="members") as progress:
                write_loose_manifest(
                    manifest_file,
                    [nodes_file, edges_file, reference_report, *qualification_files],
                    provenance,
                    expected_members=expected_members,
                )
                if ingredient_profile:
                    from kg_microbe.transform_utils.mediadive.reviewed_ingredient import verify_loose

                    verify_loose(manifest_file, base, ingredient_profile, ingredient_manifest_sha)
                progress.advance(3 + len(qualification_files))
            written.add(manifest_file)

    _warn_about_stale_siblings(output_dir, written)
    return failed_stats


def _warn_about_stale_siblings(output_dir: Path, written: set) -> None:
    """
    Report merged artifacts in the output directory that this run did not write.

    ``data/merged/`` is where consumers look, and it accumulates. A reviewer of
    #826 read ``merged-kg_default_{nodes,edges}.tsv`` — seven months old, 1.2 GB,
    sitting beside the current tarball — and reported the graph as 1.51M/6.13M
    against the tarball's 2.85M/14.66M, then flagged the difference as an
    unexplained discrepancy. Both numbers were right about different files, and
    nothing but the mtime said which was current (#828).

    Warns rather than deletes. These are large, untracked, and may be someone's
    deliberate copy; silently removing a gigabyte of another person's output is
    not a merge step's call to make.

    :param output_dir: The merge output directory.
    :param written: Paths this run produced, which are never reported.
    """
    if not output_dir.is_dir():
        return
    stale = sorted(
        p for p in output_dir.glob("merged-kg*") if p.is_file() and p not in written and not p.name.endswith(".yaml")
    )
    if not stale:
        return
    print(
        f"[merge-cleanup] {len(stale)} older merged artifact(s) remain in {output_dir}/ "
        "and were NOT written by this run — anything reading them gets the previous graph:"
    )
    for path in stale:
        size_mb = path.stat().st_size / 1_048_576
        age_days = (time.time() - path.stat().st_mtime) / 86400.0
        print(f"[merge-cleanup]   {path.name}  ({size_mb:,.0f} MB, {age_days:.0f} days old)")
    print("[merge-cleanup] Remove them once you are sure nothing depends on them.")


def _normalize_nodes_tsv(path: Path) -> None:
    """Compatibility name: validate only; source finalization owns normalization."""
    validate_canonical_tsv(path, is_node=True)


def _normalize_edges_tsv(path: Path) -> None:
    """Compatibility name: reject legacy fields instead of silently promoting provenance."""
    validate_canonical_tsv(path, is_node=False)


def _rewrite_tarball(
    archive: Path, files: List[Path], provenance: Optional[Dict] = None, *, expected_members: Optional[Dict] = None
) -> None:
    """Atomically archive validated TSVs once with a portable manifest (#1075)."""
    write_graph_archive(archive, files, provenance, expected_members=expected_members)
