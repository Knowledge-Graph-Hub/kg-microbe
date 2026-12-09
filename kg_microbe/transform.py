"""Transform module."""

import inspect
import traceback
from functools import cached_property
from importlib import import_module
from pathlib import Path
from typing import Any, Iterable, List, Optional

from kg_microbe.transform_utils.constants import (
    BACDIVE,
    BACTOTRAITS,
    BAKTA,
    COG,
    GOLD,
    GTDB,
    KEGG,
    LPSN_API_SOURCE,
    LPSN_SOURCE,
    MADIN_ETAL,
    MEDIADIVE,
    METATRAITS,
    METATRAITS_GTDB,
    MICROBEDECODER,
    MIM_INGREDIENTS,
    ONTOLOGIES,
    ONTOLOGIES_STUBS,
    PREGO,
    RHEAMAPPINGS,
)
from kg_microbe.utils.transform_fingerprint import (
    FINGERPRINT_FILE,
    declared_data_inputs,
    read_fingerprint,
    resolve_data_input,
    write_fingerprint,
)


class LazyTransform:
    """Resolve one transform class only when it is used."""

    def __init__(self, dotted_path: str) -> None:
        """Store the import path without importing its module."""
        self.dotted_path = dotted_path

    @cached_property
    def transform_class(self):
        """Import and return the registered transform class."""
        module_name, class_name = self.dotted_path.rsplit(".", 1)
        return getattr(import_module(module_name), class_name)

    def __call__(self, *args: Any, **kwargs: Any):
        """Construct the underlying transform class."""
        return self.transform_class(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        """
        Expose class attributes, treating unavailable modules as absent metadata.

        Registry inspection uses normal ``getattr(proxy, name, default)``
        semantics. Converting an import failure to ``AttributeError`` lets that
        default work in a partial/offline environment, while ``__call__`` still
        raises the original import error when the transform is actually run.
        """
        try:
            transform_class = self.transform_class
        except ImportError as error:
            raise AttributeError(f"{self.dotted_path} is unavailable") from error
        return getattr(transform_class, name)


DATA_SOURCES = {
    MIM_INGREDIENTS: LazyTransform(
        "kg_microbe.transform_utils.mim_ingredients.mim_ingredients.MIMIngredientsTransform"
    ),
    "mim_registry": LazyTransform("kg_microbe.transform_utils.mim_registry.mim_registry.MIMRegistryTransform"),
    # "DrugCentralTransform": DrugCentralTransform,
    # "OrphanetTransform": OrphanetTransform,
    # "OMIMTransform": OMIMTransform,
    # "ReactomeTransform": ReactomeTransform,
    # "GOCAMTransform": GOCAMTransform,
    # "TCRDTransform": TCRDTransform,
    # "ProteinAtlasTransform": ProteinAtlasTransform,
    # "STRINGTransform": STRINGTransform,
    ONTOLOGIES: LazyTransform("kg_microbe.transform_utils.ontologies.ontologies_transform.OntologiesTransform"),
    # Run ontologies_stubs after ontologies so the SemSQL DBs are present and
    # so the stub-node TSVs land in data/transformed/ontologies_stubs/ before
    # the merge step picks them up.
    ONTOLOGIES_STUBS: LazyTransform(
        "kg_microbe.transform_utils.ontologies_stubs.ontologies_stubs_transform.OntologiesStubsTransform"
    ),
    BACDIVE: LazyTransform("kg_microbe.transform_utils.bacdive.bacdive.BacDiveTransform"),
    BAKTA: LazyTransform("kg_microbe.transform_utils.bakta.bakta.BaktaTransform"),
    COG: LazyTransform("kg_microbe.transform_utils.cog.cog.COGTransform"),
    GTDB: LazyTransform("kg_microbe.transform_utils.gtdb.gtdb.GTDBTransform"),
    KEGG: LazyTransform("kg_microbe.transform_utils.kegg.kegg.KEGGTransform"),
    LPSN_SOURCE: LazyTransform("kg_microbe.transform_utils.lpsn.lpsn.LPSNTransform"),
    LPSN_API_SOURCE: LazyTransform("kg_microbe.transform_utils.lpsn_api.lpsn_api.LPSNAPITransform"),
    MEDIADIVE: LazyTransform("kg_microbe.transform_utils.mediadive.mediadive.MediaDiveTransform"),
    MADIN_ETAL: LazyTransform("kg_microbe.transform_utils.madin_etal.madin_etal.MadinEtAlTransform"),
    METATRAITS: LazyTransform("kg_microbe.transform_utils.metatraits.metatraits.MetaTraitsTransform"),
    METATRAITS_GTDB: LazyTransform(
        "kg_microbe.transform_utils.metatraits_gtdb.metatraits_gtdb.MetaTraitsGTDBTransform"
    ),
    RHEAMAPPINGS: LazyTransform("kg_microbe.transform_utils.rhea_mappings.rhea_mappings.RheaMappingsTransform"),
    BACTOTRAITS: LazyTransform("kg_microbe.transform_utils.bactotraits.bactotraits.BactoTraitsTransform"),
    # Run gold after ontologies: it reads ncbitaxon_nodes.tsv to apply the
    # NCBITaxon trim, so GOLD cannot reintroduce excluded branches. Set
    # GOLD_APPLY_TAXON_TRIM=false to ingest unfiltered.
    GOLD: LazyTransform("kg_microbe.transform_utils.gold.gold.GOLDTransform"),
    MICROBEDECODER: LazyTransform("kg_microbe.transform_utils.microbedecoder.microbedecoder.MicrobeDecoderTransform"),
    PREGO: LazyTransform("kg_microbe.transform_utils.prego.prego.PregoTransform"),
    # UNIPROT_HUMAN: UniprotHumanTransform,
    # CTD: CTDTransform,
    # DISBIOME: DisbiomeTransform,
    # WALLEN_ETAL: WallenEtAlTransform,
    # UNIPROT_FUNCTIONAL_MICROBES: UniprotFunctionalMicrobesTransform,
}

# Candidate sources require an explicit source selection and reviewed input pin.
# Registering their producer for merge freshness must not activate them in the
# default production batch.
EXPLICIT_ONLY_SOURCES = frozenset({MIM_INGREDIENTS, "mim_registry"})


class TransformBatchError(RuntimeError):
    """
    One or more sources in a batch failed; raised after the others ran.

    Carries ``failed`` (source -> exception) and ``skipped`` (source -> the
    upstream sources it declares in ``TRANSFORM_INPUTS`` that failed first),
    and renders both, so the exit is non-zero and the summary is unmissable.
    """

    def __init__(self, failed: dict, skipped: dict):
        """Render the per-source outcome into the message."""
        self.failed = failed
        self.skipped = skipped
        lines = [f"{len(failed)} transform(s) failed" + (f", {len(skipped)} skipped" if skipped else "")]
        for source, exc in failed.items():
            lines.append(f"  failed:  {source}: {type(exc).__name__}: {exc}")
        for source, upstream in skipped.items():
            lines.append(f"  skipped: {source}: upstream {', '.join(upstream)} did not complete")
        super().__init__("\n".join(lines))


def _ontology_map() -> dict:
    """Return ONTOLOGIES_MAP, imported lazily so ``kg --help`` stays light."""
    from kg_microbe.transform_utils.ontologies.ontologies_transform import ONTOLOGIES_MAP

    return ONTOLOGIES_MAP


def _missing_declared_inputs(sources: List[str], repo_root: Path, input_dir: Optional[Path] = None) -> List[str]:
    """
    Return ``"source: path"`` for every declared input absent from its effective location.

    Checked before any source runs (#685): a missing prerequisite should fail
    in seconds, not after the hours of upstream work that precede it in the
    batch. Raw authorities declared under ``data/raw`` follow the CLI input
    directory; curated mappings remain repository-relative.
    """
    missing = []
    for source in sources:
        cls = DATA_SOURCES.get(source)
        for rel in declared_data_inputs(cls, repo_root) if cls is not None else ():
            path = resolve_data_input(repo_root, rel, input_dir)
            if not path.exists():
                missing.append(f"{source}: {rel}" + (f" ({path})" if input_dir is not None else ""))
    return missing


def _absent_optional_inputs(sources: List[str], input_dir: Optional[Path] = None) -> dict:
    """Return ``{source: reason}`` for each selected optional source that has nothing to transform."""
    absent = {}
    for source in sources:
        check = getattr(DATA_SOURCES.get(source), "missing_optional_input", None)
        try:
            reason = check(input_dir) if check is not None else None
        except OSError:
            # Cannot tell (an unreadable raw directory, a file where a
            # directory belongs): run the source, so the error fails it in
            # isolation rather than stopping the whole batch here.
            continue
        if isinstance(reason, str) and reason:
            absent[source] = reason
    return absent


def _not_applicable(sources: List[str], absent_optional: dict) -> dict:
    """
    Return ``{source: reason}`` for every selected source with nothing to build.

    That is each optional source with no input and, transitively and in any
    order, whatever declares one of those in ``TRANSFORM_INPUTS``. Computed
    before preflight, so these are neither held to their inputs nor run
    against upstream output that does not exist.
    """
    roots = {source: {source} for source in absent_optional}
    reasons = {source: f"optional source has no input ({reason})" for source, reason in absent_optional.items()}
    changed = True
    while changed:
        changed = False
        for source in sources:
            if source in reasons:
                continue
            upstream = [u for u in getattr(DATA_SOURCES.get(source), "TRANSFORM_INPUTS", ()) if u in reasons]
            if upstream:
                roots[source] = set().union(*(roots[u] for u in upstream))
                reasons[source] = (
                    f"needs {', '.join(upstream)}; optional {', '.join(sorted(roots[source]))} has no input"
                )
                changed = True
    return reasons


def _withdraw_success_claim(source: str, output_dir: Optional[Path]) -> bool:
    """
    Remove a skipped source's earlier fingerprint, as running it would have; return whether one existed.

    The merge admits a source only with a current producer fingerprint, and a
    run removes it before the producer starts. A skip has to as well, or output
    built from raw data that is no longer there is merged as if this run had
    produced it. By path: constructing the transform would create its output
    directory. Assumes the output directory is named after the source, as it is
    for every optional source (PREGO's ``prego_habitat`` is not).
    """
    base = output_dir if output_dir is not None else getattr(DATA_SOURCES.get(source), "DEFAULT_OUTPUT_DIR", None)
    if base is None:
        return False
    marker = Path(base) / source / FINGERPRINT_FILE
    if not marker.is_file():
        return False
    marker.unlink()
    return True


def _missing_prerequisites(sources: List[str], input_dir: Optional[Path] = None) -> List[str]:
    """
    Return ``"source: message"`` for every external prerequisite a selected source needs but cannot find.

    A single ontology runs under the ontologies source, so it gets that source's check,
    for the pinned files its own run reads (#1528, #1534). When the whole ontologies
    source is selected too, its full check covers the single ones. Each source named
    more than once is checked once (#1548), and a problem several selected sources
    report (a file two ontologies read, or ``ncit.db``, which ontologies and
    ontologies_stubs both check) is reported once, under the first.
    """
    whole = ONTOLOGIES in sources
    missing, reported = [], set()
    for source in dict.fromkeys(sources):
        if source not in DATA_SOURCES and whole:
            continue
        owner = source if source in DATA_SOURCES else ONTOLOGIES
        check = getattr(DATA_SOURCES.get(owner), "missing_prerequisites", None)
        if check is None:
            problems = ()
        elif owner == source:
            problems = check(input_dir)
        else:
            problems = check(input_dir, ontology=source)
        if isinstance(problems, str):
            # Iterating it would report one problem per character.
            raise TypeError(f"{source}.missing_prerequisites must return messages, not a string")
        for problem in problems:
            if problem not in reported:
                reported.add(problem)
                missing.append(f"{source}: {problem}")
    return missing


def _upstream_marker(source: str, upstream: str, output_dir: Optional[Path]) -> Optional[Path]:
    """Return where finalization and the merge look for an upstream's marker: beside the source's own output."""
    base = output_dir if output_dir is not None else getattr(DATA_SOURCES.get(source), "DEFAULT_OUTPUT_DIR", None)
    return None if base is None else Path(base) / upstream / FINGERPRINT_FILE


def _missing_upstream_outputs(
    runnable: List[str], selected: List[str], output_dir: Optional[Path], ran: Iterable[str] = ()
) -> List[str]:
    """
    Return ``"source: message"`` for each declared upstream that this run neither builds nor finds built.

    A source reads the outputs it lists in ``TRANSFORM_INPUTS``, and source
    finalization reads the ontologies output's declarations for a source that
    lists it (#1511). Without a completed one, which is what the upstream's
    marker records, the source would build on nothing or on part of it and
    claim success. So refuse before anything runs (#1554). An upstream
    selected in the same run runs first and is checked again just before the
    source starts. A single ontology removes the ontologies marker, so it
    counts as removing that output unless ``ontologies`` runs after it (#1564).
    Only a marker the freshness check and the merge can read counts (#1568).

    :param ran: Sources that already ran in this batch, so a missing marker
        is blamed on the upstream that failed to record it.
    """
    withdrawn = {ONTOLOGIES} if any(name not in DATA_SOURCES for name in selected) else set()
    missing = []
    for source in runnable:
        for upstream in getattr(DATA_SOURCES.get(source), "TRANSFORM_INPUTS", ()):
            if upstream in selected:
                continue
            if upstream in withdrawn:
                missing.append(
                    f"{source}: needs a completed {upstream} output, but a single ontology selected in this run "
                    f"removes its marker; select {upstream} too, so it is rebuilt first"
                )
                continue
            marker = _upstream_marker(source, upstream, output_dir)
            if marker is None or read_fingerprint(marker.parent) is not None:
                continue
            if upstream in ran:
                missing.append(
                    f"{source}: {upstream} ran earlier in this batch but recorded no usable completion marker "
                    f"at {marker} (see its log above); rerun `kg transform -s {upstream}`"
                )
            else:
                missing.append(
                    f"{source}: needs a completed {upstream} output, which it declares in TRANSFORM_INPUTS, "
                    f"but {marker} is absent or unreadable; run `kg transform -s {upstream}` first, or select both"
                )
    return missing


def _run_one(
    source: str,
    input_dir: Optional[Path],
    output_dir: Optional[Path],
    show_status: bool,
    *,
    reviewed_mediadive_ingredient: Optional[str] = None,
    reviewed_mediadive_coordinate_coverage: Optional[str] = None,
    reviewed_mediadive_additional_coordinate_coverage: Optional[str] = None,
    reviewed_mediadive_iron_coverage: Optional[str] = None,
    reviewed_mediadive_iron_release: Optional[str] = None,
    reviewed_mediadive_material_coverage: Optional[str] = None,
    reviewed_ingredient_manifest: Optional[str] = None,
) -> None:
    """Run one registered source, or one ontology by name, and report what it wrote."""
    if source in DATA_SOURCES:
        t = DATA_SOURCES[source](input_dir, output_dir)
        if reviewed_mediadive_ingredient is not None:
            t.reviewed_ingredient_profile = reviewed_mediadive_ingredient
            t.reviewed_coordinate_path = reviewed_mediadive_coordinate_coverage
            t.reviewed_additional_coordinate_path = reviewed_mediadive_additional_coordinate_coverage
            t.reviewed_iron_coordinate_path = reviewed_mediadive_iron_coverage
            t.reviewed_iron_release_path = reviewed_mediadive_iron_release
            t.reviewed_material_coordinate_path = reviewed_mediadive_material_coverage
            t.reviewed_ingredient_manifest_path = reviewed_ingredient_manifest
        _invalidate_fingerprint(t)
        t.run(show_status=show_status)
        _finalize_output(t)
        written = _describe_output(t, source)
        # After the outputs, so a run that dies partway leaves no marker
        # claiming its output matches the current inputs. Central here rather
        # than in each transform: every source gets it, and none can forget.
        _record_fingerprint(t, source)
        print(f"[transform] {source}: done — {written}", flush=True)
        return

    # A single ontology (#690). OntologiesTransform.run(data_file) has always
    # scoped to one file; the CLI branch meant to reach it tested a source
    # name against ONTOLOGIES_MAP, whose keys never overlapped DATA_SOURCES.
    t = DATA_SOURCES[ONTOLOGIES](input_dir, output_dir)
    _invalidate_fingerprint(t)
    t.run(_ontology_map()[source], show_status=show_status)
    _finalize_output(t, file_prefix=f"{source}_")
    written = _describe_output(t, source, file_prefix=f"{source}_")
    # Deliberately no fingerprint: the marker covers the whole ontologies
    # directory, and one refreshed ontology does not make the other thirteen
    # current. The previous whole-directory marker has been invalidated.
    print(
        f"[transform] {source}: done — {written} (single ontology; the ontologies marker stays withdrawn "
        "until a full `kg transform -s ontologies`)",
        flush=True,
    )


def _invalidate_fingerprint(transform_obj):
    """Remove only the prior success claim before a producer can change its graph."""
    output_dir = getattr(transform_obj, "output_dir", None)
    if output_dir is not None:
        (Path(output_dir) / FINGERPRINT_FILE).unlink(missing_ok=True)


def _finalize_output(transform_obj, *, file_prefix=""):
    """Use the explicit source contract; registry test doubles may have no graph output."""
    finalizer = getattr(transform_obj, "finalize", None)
    if finalizer is not None:
        finalizer(file_prefix=file_prefix, fresh_run=True)


def transform(
    input_dir: Optional[Path],
    output_dir: Optional[Path],
    sources: List[str] = None,
    show_status: bool = True,
    reviewed_mediadive_ingredient: Optional[str] = None,
    reviewed_mediadive_coordinate_coverage: Optional[str] = None,
    reviewed_mediadive_additional_coordinate_coverage: Optional[str] = None,
    reviewed_mediadive_iron_coverage: Optional[str] = None,
    reviewed_mediadive_iron_release: Optional[str] = None,
    reviewed_mediadive_material_coverage: Optional[str] = None,
    reviewed_ingredient_manifest: Optional[str] = None,
) -> None:
    """
    Transform based on resource and class declared in DATA_SOURCES.

    Call scripts in kg_microbe/transform/[source name]/ to
    transform each source into a graph format that
    KGX can ingest directly, in either TSV or JSON format:
    https://github.com/biolink/kgx/blob/master/data-preparation.md

    :param input_dir: A string pointing to the directory to import data from.
    :param output_dir: A string pointing to the directory to output data to.
    :param sources: A list of sources to transform. A registered source name,
        or one ontology name from ``ONTOLOGIES_MAP`` (``ec``, ``chebi``, ...)
        to refresh that ontology alone (#690).
    :raises ValueError: If a requested source is not registered in DATA_SOURCES.
    :raises FileNotFoundError: If a selected source declares a curation input
        that is not on disk, is an optional source with no input named in
        ``sources``, or declares an upstream in ``TRANSFORM_INPUTS`` that this
        run does not build and that has no completed output; nothing runs
        (#685, #1511).
    :raises TransformBatchError: After the batch, if any source failed. A
        failure is isolated to its source: later sources still run unless
        they declare the failed one in ``TRANSFORM_INPUTS``, in which case they
        are skipped rather than built on stale upstream output (#685).
        ``BaseException`` (``FatalOntologyError``, Ctrl-C) still aborts at once.

    In the default batch an optional source with no input
    (``missing_optional_input``) is skipped, not failed, and so is anything
    that depends on it through ``TRANSFORM_INPUTS``. Their earlier fingerprints
    are withdrawn, as a run would have, so the merge refuses what a previous run
    left; named with ``-s``, the source fails preflight and its fingerprint is
    withdrawn too. (A Bakta dataset left over inside a later run is #1458.)
    """
    explicit = bool(sources)
    from kg_microbe.ingredient_review_profiles import INPUT_MANIFEST, IRON_PROFILES, MATERIAL_PROFILES

    if reviewed_ingredient_manifest is not None:
        from kg_microbe.transform_utils.mediadive import (
            input_manifest,
            iron_coordinates,
            material_coordinates,
            water_coordinates,
        )

        if reviewed_mediadive_ingredient not in (None, INPUT_MANIFEST) or any(
            (
                reviewed_mediadive_coordinate_coverage,
                reviewed_mediadive_additional_coordinate_coverage,
                reviewed_mediadive_iron_coverage,
                reviewed_mediadive_iron_release,
                reviewed_mediadive_material_coverage,
            )
        ):
            raise ValueError("The input manifest selects its own profile and members")
        paths = input_manifest.artifact_paths(reviewed_ingredient_manifest)
        reviewed_mediadive_ingredient = INPUT_MANIFEST
        reviewed_mediadive_coordinate_coverage = str(paths[water_coordinates.ROLE])
        reviewed_mediadive_additional_coordinate_coverage = str(paths[water_coordinates.ADDITIONAL_ROLE])
        reviewed_mediadive_iron_coverage = str(paths[iron_coordinates.ROLE])
        reviewed_mediadive_iron_release = str(paths[iron_coordinates.RELEASE_ROLE])
        reviewed_mediadive_material_coverage = str(paths[material_coordinates.ROLE])
    elif reviewed_mediadive_ingredient == INPUT_MANIFEST:
        raise ValueError("The manifest profile requires its registered input manifest")
    if any(
        value is not None
        for value in (
            reviewed_mediadive_ingredient,
            reviewed_mediadive_coordinate_coverage,
            reviewed_mediadive_additional_coordinate_coverage,
            reviewed_mediadive_iron_coverage,
            reviewed_mediadive_iron_release,
            reviewed_mediadive_material_coverage,
        )
    ):
        from kg_microbe.transform_utils.mediadive import (
            iron_coordinates,
            material_coordinates,
            reviewed_ingredient,
            water_coordinates,
        )

        if reviewed_mediadive_ingredient not in reviewed_ingredient.PROFILES or (sources and MEDIADIVE not in sources):
            raise ValueError("Select the enrolled ingredient review with the MediaDive source")
        roles = water_coordinates.coverage_roles(reviewed_mediadive_ingredient)
        if (water_coordinates.ROLE in roles) != bool(reviewed_mediadive_coordinate_coverage):
            raise ValueError("The reviewed water profile requires its native coordinate coverage file")
        if (water_coordinates.ADDITIONAL_ROLE in roles) != bool(reviewed_mediadive_additional_coordinate_coverage):
            raise ValueError("The composed water profile requires its additional native coordinate coverage file")
        for selected_input in (reviewed_mediadive_iron_coverage, reviewed_mediadive_iron_release):
            if (reviewed_mediadive_ingredient in IRON_PROFILES) != bool(selected_input):
                raise ValueError(
                    "The iron profile requires its native coordinate coverage and reviewed mapping archive"
                )
        if (reviewed_mediadive_ingredient in MATERIAL_PROFILES) != bool(reviewed_mediadive_material_coverage):
            raise ValueError("The material profile requires its native coordinate coverage file")
    if not sources:
        # run all sources
        sources = [source for source in DATA_SOURCES if source not in EXPLICIT_ONLY_SOURCES]
    # A source named twice is one request: it is checked, reported and run once (#1562).
    sources = list(dict.fromkeys(sources))

    # Refuse an unknown source instead of skipping it. The old loop guarded with
    # `if source in DATA_SOURCES:` and had no else, so a typo produced exit 0 and
    # no output — indistinguishable from a successful run, and from a transform
    # that died early (#813).
    unknown = [s for s in sources if s not in DATA_SOURCES]
    ontology_names: List[str] = []
    if unknown:
        ontology_names = sorted(_ontology_map())
        unknown = [s for s in unknown if s not in ontology_names]
    if unknown:
        raise ValueError(
            f"Unknown transform source(s): {', '.join(sorted(unknown))}. "
            f"Registered sources: {', '.join(sorted(DATA_SOURCES))}; "
            f"single ontologies: {', '.join(ontology_names)}"
        )
    # Named on the command line, sources still run in registry order, so each
    # follows the upstreams it declares (#1554). A single ontology removes the
    # ontologies marker, so it runs just before the ontologies source, which
    # writes a new one (#1564).
    position = {name: index for index, name in enumerate(DATA_SOURCES)}
    single_ontology_slot = position.get(ONTOLOGIES, 0) - 0.5
    sources = sorted(sources, key=lambda name: position.get(name, single_ontology_slot))

    absent_optional = _absent_optional_inputs(sources, input_dir)
    missing: List[str] = []
    if explicit:
        # Named on the command line: absent input means the requested output
        # cannot be created, which is a failure, not a skip. Withdraw the
        # earlier success claim first, as a run of the source would have.
        for source, reason in absent_optional.items():
            try:
                _withdraw_success_claim(source, output_dir)
            except OSError as exc:
                reason += f"; its earlier fingerprint could not be withdrawn: {exc}"
            missing.append(f"{source}: {reason}")
        absent_optional = {}
    not_applicable = _not_applicable(sources, absent_optional)
    # A skipped source reads nothing; check only what will run.
    runnable = [s for s in sources if s not in not_applicable]
    missing += _missing_declared_inputs(runnable, Path(__file__).resolve().parent.parent, input_dir)
    missing += _missing_prerequisites(runnable, input_dir)
    missing += _missing_upstream_outputs(runnable, sources, output_dir)
    if missing:
        raise FileNotFoundError("Required input(s) missing; nothing was run: " + "; ".join(missing))

    failed: dict = {}
    skipped: dict = {}
    # Names a later source may declare in TRANSFORM_INPUTS that did not
    # complete. A single ontology failing counts as `ontologies` failing:
    # gold and prego declare the directory, not the ontology inside it.
    unavailable: set = set()
    for source in sources:
        if source in not_applicable:
            # Nothing to build: not a failure, so kept out of `skipped`, which
            # means an upstream failed.
            unavailable.add(source)
            try:
                withdrawn = _withdraw_success_claim(source, output_dir)
            except OSError as exc:
                failed[source] = exc
                print(f"[transform] {source}: FAILED — {type(exc).__name__}: {exc}", flush=True)
                continue
            note = "; earlier output no longer marked current" if withdrawn else ""
            print(f"[transform] {source}: skipped — {not_applicable[source]}{note}", flush=True)
            continue
        # Every source downstream of a not-applicable one is itself not
        # applicable, so what remains here failed or was skipped after a failure.
        upstream = [u for u in getattr(DATA_SOURCES.get(source), "TRANSFORM_INPUTS", ()) if u in unavailable]
        if upstream:
            skipped[source] = upstream
            unavailable.add(source)
            print(f"[transform] {source}: skipped — upstream {', '.join(upstream)} did not complete", flush=True)
            continue
        # Checked again now, not only before the batch: an upstream that ran
        # earlier in this batch may not have recorded its marker. Finalization
        # does not judge whether the upstream is complete, so without this check
        # the source would build on whatever is there and claim success
        # (#1564, #1568).
        absent = _missing_upstream_outputs([source], [], output_dir, ran=sources) if source in DATA_SOURCES else []
        if absent:
            failed[source] = FileNotFoundError("; ".join(absent))
            unavailable.add(source)
            print(f"[transform] {source}: FAILED — FileNotFoundError: {failed[source]}", flush=True)
            continue
        # print, not logging.info: the CLI does not configure a handler that
        # shows INFO, so the old log line was invisible and a run that produced
        # nothing looked identical to one that worked.
        print(f"[transform] {source}: starting", flush=True)
        try:
            selection = (
                {"reviewed_mediadive_ingredient": reviewed_mediadive_ingredient}
                if source == MEDIADIVE and reviewed_mediadive_ingredient
                else {}
            )
            if selection and reviewed_mediadive_coordinate_coverage is not None:
                selection["reviewed_mediadive_coordinate_coverage"] = reviewed_mediadive_coordinate_coverage
            if selection and reviewed_mediadive_additional_coordinate_coverage is not None:
                selection["reviewed_mediadive_additional_coordinate_coverage"] = (
                    reviewed_mediadive_additional_coordinate_coverage
                )
            if selection and reviewed_mediadive_iron_coverage is not None:
                selection["reviewed_mediadive_iron_coverage"] = reviewed_mediadive_iron_coverage
                selection["reviewed_mediadive_iron_release"] = reviewed_mediadive_iron_release
            if selection and reviewed_mediadive_material_coverage is not None:
                selection["reviewed_mediadive_material_coverage"] = reviewed_mediadive_material_coverage
            if selection and reviewed_ingredient_manifest is not None:
                selection["reviewed_ingredient_manifest"] = reviewed_ingredient_manifest
            _run_one(source, input_dir, output_dir, show_status, **selection)
            # Defence in depth with the add below: a failed single ontology marks
            # `ontologies` unavailable, and a later successful ontologies run in
            # the same batch restores it. The sort, the preflight and the marker
            # recheck already prevent a dependent from building without it (#1564).
            unavailable.discard(source)
        except Exception as exc:  # noqa: BLE001 - isolate one source; BaseException still aborts the batch
            failed[source] = exc
            unavailable.add(source)
            if source not in DATA_SOURCES:
                unavailable.add(ONTOLOGIES)
            print(f"[transform] {source}: FAILED — {type(exc).__name__}: {exc}", flush=True)
            traceback.print_exc()

    if failed:
        raise TransformBatchError(failed, skipped)


def _record_fingerprint(transform_obj, source: str) -> None:
    """
    Record what produced this output, for content-based freshness checks.

    Timestamps do not survive routine git operations — `git checkout` rewrites
    an mtime with no content change (#797), and a squash merge advances commit
    time for content that already existed (#836). Both produced false "stale"
    verdicts on output that was byte-for-byte current.

    Best-effort: a transform that ran successfully must not be reported as
    failed because bookkeeping could not be written. A missing marker is
    rejected by production merge; diagnostics may still use weaker checks.
    Verify producer-time consumed inputs inside atomic marker publication so
    changed bytes cannot be rehashed into a misleading success certificate.

    :param transform_obj: The transform that just ran.
    :param source: Registered source name.
    """
    try:
        code_dir = Path(inspect.getsourcefile(type(transform_obj))).parent
        write_fingerprint(
            output_dir=transform_obj.output_dir,
            code_dir=code_dir,
            repo_root=Path(__file__).resolve().parent.parent,
            data_inputs=declared_data_inputs(type(transform_obj), Path(__file__).resolve().parent.parent),
            code_inputs=getattr(type(transform_obj), "CODE_INPUTS", ()),
            transform_inputs=getattr(type(transform_obj), "TRANSFORM_INPUTS", ()),
            input_dir=getattr(transform_obj, "input_base_dir", None),
            finalization_inputs=getattr(transform_obj, "finalization_inputs", ()),
            verify_inputs=getattr(transform_obj, "verify_consumed_inputs", None),
        )
    except Exception as exc:  # noqa: BLE001 - bookkeeping must not fail the run
        _invalidate_fingerprint(transform_obj)
        print(f"[transform] {source}: could not record fingerprint ({exc})", flush=True)


def _describe_output(transform_obj, source: str, file_prefix: str = "") -> str:
    """
    Summarise what a transform actually wrote, for the completion line.

    Reports row counts rather than "done", because the failure this guards
    against is a run that completes without producing anything (#813).

    :param transform_obj: The Transform instance that just ran.
    :param source: Source name, used when the instance exposes no output dir.
    :param file_prefix: Count only ``<prefix>nodes.tsv`` / ``<prefix>edges.tsv``;
        a single-ontology run must not report the whole ontologies directory.
    :return: Human-readable summary of the files written.
    """
    out_dir = getattr(transform_obj, "output_dir", None)
    if out_dir is None:
        return f"no output_dir attribute on {source} transform"
    # Every `*nodes.tsv` / `*edges.tsv`, not the two literal names: the
    # ontologies transform writes `<ontology>_nodes.tsv` per ontology and the
    # stub transform does the same, so the literal check reported a successful
    # 415 MB, 28-file run as "wrote no nodes.tsv/edges.tsv" -- the inverse of
    # what the guard is for (#949).
    parts = []
    for kind in ("nodes", "edges"):
        files = sorted(Path(out_dir).glob(f"{file_prefix or '*'}{kind}.tsv"))
        if not files:
            continue
        counted = []
        for path in files:
            try:
                with path.open("r", encoding="utf-8") as handle:
                    counted.append((path.name, max(sum(1 for _ in handle) - 1, 0)))
            except OSError as exc:  # pragma: no cover - unreadable output is rare
                parts.append(f"{path.name} unreadable ({exc})")
        if len(counted) == 1:
            name, rows = counted[0]
            parts.append(f"{name}: {rows:,} rows")
        elif counted:
            total = sum(rows for _, rows in counted)
            parts.append(f"{len(counted)} {kind} files: {total:,} rows")
    return "; ".join(parts) if parts else f"wrote no *nodes.tsv/*edges.tsv in {out_dir}"
