"""
Invariants checked against the merged graph, where sources actually meet.

Each transform can only police the edges it writes itself. ``kgmicrobe.strain:*``
is a deliberately shared namespace -- LPSN mints the same CURIEs BacDive does so
the merge reconciles them -- so a rule about those nodes is only really enforced
after the merge. #892 fixed multi-parent strains inside the BacDive transform;
this module is the check that notices if another source reintroduces them (#896).
"""

import csv
import json
import logging
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from kg_microbe.transform_utils.constants import (
    CATEGORY_COLUMN,
    ID_COLUMN,
    NAME_COLUMN,
    NCBITAXON_PREFIX,
    OBJECT_COLUMN,
    PREDICATE_COLUMN,
    PRIMARY_KNOWLEDGE_SOURCE_COLUMN,
    STRAIN_PREFIX,
    SUBCLASS_PREDICATE,
    SUBJECT_COLUMN,
)
from kg_microbe.utils.atomic_io import atomic_write
from kg_microbe.utils.tsv_io import tsv_rows, tsv_writer

logger = logging.getLogger(__name__)

#: Written beside merged-kg_nodes.tsv / merged-kg_edges.tsv.
STRAIN_PARENT_REPORT = "merged_strain_parent_violations.tsv"

STRAIN_PARENT_REPORT_HEADER = ["strain_id", "parent_count", "parents", "knowledge_sources"]


def find_multi_parent_strains(
    edges_file: Path,
    *,
    quoting=csv.QUOTE_MINIMAL,
) -> Dict[str, Tuple[Set[str], Set[str]]]:
    """
    Return strain nodes carrying more than one NCBITaxon parent in the merged graph.

    Streams the edge file rather than loading it: the merged graph is tens of
    millions of rows, and only the strain rows are retained.

    :param edges_file: Path to ``merged-kg_edges.tsv``.
    :return: ``{strain CURIE: (parent CURIEs, knowledge sources)}`` for every strain
        with more than one distinct parent. Empty when the invariant holds.
    """
    parents: Dict[str, Set[str]] = defaultdict(set)
    sources: Dict[str, Set[str]] = defaultdict(set)
    with edges_file.open(encoding="utf-8", errors="replace", newline="") as handle:
        reader = tsv_rows(handle, quoting=quoting)
        try:
            header = next(reader)
        except StopIteration:
            return {}
        # First occurrence, matching `merge_kg._first_index`. A merged header can
        # carry a repeated column name -- KGX takes the column union across sources
        # -- and a last-wins lookup would read the wrong column, find no strain
        # subjects, and report a clean graph. Silent, and in the reassuring
        # direction, which is the worst way for a check like this to fail (#915).
        index = {}
        for position, name in enumerate(header):
            index.setdefault(name, position)
        needed = (SUBJECT_COLUMN, PREDICATE_COLUMN, OBJECT_COLUMN)
        if any(column not in index for column in needed):
            logger.warning(
                "[merge-invariants] %s lacks %s; skipping the strain-parent check",
                edges_file.name,
                [c for c in needed if c not in index],
            )
            return {}
        subject_at, predicate_at, object_at = (index[c] for c in needed)
        source_at = index.get(PRIMARY_KNOWLEDGE_SOURCE_COLUMN)
        for row in reader:
            if len(row) <= object_at:
                continue
            if row[predicate_at] != SUBCLASS_PREDICATE:
                continue
            subject, obj = row[subject_at], row[object_at]
            if not subject.startswith(STRAIN_PREFIX) or not obj.startswith(NCBITAXON_PREFIX):
                continue
            parents[subject].add(obj)
            if source_at is not None and len(row) > source_at and row[source_at]:
                sources[subject].add(row[source_at])
    return {s: (p, sources.get(s, set())) for s, p in parents.items() if len(p) > 1}


def strain_parent_rows(violations: Dict[str, Tuple[Set[str], Set[str]]]) -> List[List]:
    """
    Render violations as report rows, sorted so a diff between runs is readable.

    :param violations: Result of :func:`find_multi_parent_strains`.
    :return: Rows matching :data:`STRAIN_PARENT_REPORT_HEADER`.
    """
    return [
        [strain, len(parents), "|".join(sorted(parents)), "|".join(sorted(sources))]
        for strain, (parents, sources) in sorted(violations.items())
    ]


def check_merged_invariants(
    edges_file: Path,
    output_dir: Optional[Path] = None,
    nodes_file: Optional[Path] = None,
    native_declarations=None,
    unmerged_declarations: Iterable[Path] = (),
    *,
    edge_quoting=csv.QUOTE_MINIMAL,
) -> int:
    """
    Run the merged-graph invariants and write their report.

    The report is written whether or not anything was found: an absent file would
    be indistinguishable from a clean run, and a clean run is the thing worth
    being able to demonstrate.

    :param edges_file: Path to ``merged-kg_edges.tsv``.
    :param output_dir: Where to write the report; defaults to the edge file's directory.
    :param nodes_file: Path to the matching nodes TSV. Defaults to deriving it from
        the edge file's name, for callers pointing at a bare edge dump -- but the
        merge hands over the path it already built, because a derivation that fails
        looks exactly like a graph with no stubs (#936).
    :param native_declarations: The admitted native declarations merge validation
        checked the nodes against, passed to :func:`find_stub_nodes`.
    :param unmerged_declarations: Node files the merged sources counted as
        declarations that this merge does not include, from
        :func:`unmerged_declaration_files`. A stub one of them declares is named
        with it in the detail report (#1556).
    :return: Number of violating strain nodes.
    """
    violations = find_multi_parent_strains(edges_file, quoting=edge_quoting)
    destination = Path(output_dir or edges_file.parent) / STRAIN_PARENT_REPORT
    with atomic_write(destination, newline="") as handle:
        writer = tsv_writer(handle)
        writer.writerow(STRAIN_PARENT_REPORT_HEADER)
        writer.writerows(strain_parent_rows(violations))
    # Absent is normal: the strain-parent check needs no nodes file, and callers
    # pointing at an arbitrary edge dump may not have one.
    if nodes_file is None:
        nodes_file = edges_file.parent / edges_file.name.replace("_edges.tsv", "_nodes.tsv")
    if nodes_file.is_file():
        # Written whether or not anything was found, for the same reason the
        # strain-parent report is (#903, #934): an absent file cannot be told from
        # a check that never ran, and after a multi-hour merge a demonstrably clean
        # result is worth more than a saved header row.
        stubs = find_stub_nodes(nodes_file, native_declarations)
        declared_outside = stubs_declared_in(stubs, unmerged_declarations)
        stub_destination = Path(output_dir or edges_file.parent) / STUB_NODE_REPORT
        with atomic_write(stub_destination, newline="") as handle:
            writer = tsv_writer(handle)
            writer.writerow(STUB_NODE_REPORT_HEADER)
            writer.writerows(stub_node_rows(stubs))
        detail_destination = Path(output_dir or edges_file.parent) / STUB_NODE_DETAILS_REPORT
        with atomic_write(detail_destination, encoding="utf-8", newline="") as handle:
            writer = tsv_writer(handle)
            writer.writerow(STUB_NODE_DETAILS_HEADER)
            writer.writerows(stub_incident_rows(edges_file, stubs, declared_outside, quoting=edge_quoting))
        if declared_outside:
            by_file: Dict[str, int] = defaultdict(int)
            for names in declared_outside.values():
                for name in names:
                    by_file[name] += 1
            logger.warning(
                "[merge-invariants] %s nodes were invented by KGX although a node file their sources counted "
                "as declarations declares them; this merge does not include that file (%s). Listed in %s "
                "under declared_outside_merge (#1556).",
                f"{len(declared_outside):,}",
                ", ".join(f"{name}: {count:,}" for name, count in sorted(by_file.items())),
                detail_destination,
            )
        unexpected = {
            prefix: offenders
            for prefix, curies in stubs.items()
            if (offenders := [curie for curie in curies if not expected_stub_reason(curie)])
        }
        if unexpected:
            logger.warning(
                "[merge-invariants] %s nodes across %s prefixes were invented by KGX for endpoints "
                "no source declared (%s); listed in %s. A source references them, so it should "
                "declare them (#918).",
                f"{sum(len(c) for c in unexpected.values()):,}",
                len(unexpected),
                ", ".join(sorted(unexpected)),
                detail_destination,
            )

    if violations:
        offenders = _sources_of(violations)
        logger.warning(
            "[merge-invariants] %s strain nodes carry more than one NCBITaxon parent "
            "(sources: %s); listed in %s. A consumer taking 'the' parent gets one "
            "decided by file order (#892, #896).",
            f"{len(violations):,}",
            ", ".join(offenders) or "unattributed",
            destination,
        )
    else:
        logger.info("[merge-invariants] no strain node carries more than one NCBITaxon parent")
    return len(violations)


def _sources_of(violations: Dict[str, Tuple[Set[str], Set[str]]]) -> List[str]:
    """
    Name the knowledge sources implicated, so the report says who to go and fix.

    :param violations: Result of :func:`find_multi_parent_strains`.
    :return: Sorted knowledge-source strings.
    """
    seen: Set[str] = set()
    for _, sources in violations.values():
        seen |= sources
    return sorted(seen)


#: Written beside the merged TSVs, alongside the strain-parent report.
STUB_NODE_REPORT = "merged_stub_nodes.tsv"

STUB_NODE_REPORT_HEADER = ["prefix", "count", "expected", "note", "examples"]

STUB_NODE_DETAILS_REPORT = "merged_stub_node_details.tsv"
STUB_NODE_DETAILS_HEADER = [
    "id",
    "expected",
    "note",
    "incident_edges",
    "predicates",
    "knowledge_sources",
    "declared_outside_merge",
]

#: The record a finalized source writes beside its graph files, listing every input it read.
_FINALIZATION_RECORD = "source_finalization.json"

#: Only prefixes whose *every* identifier is an external cross-reference belong
#: here. GOLD organisms and GTDB assemblies have owner transforms, so exempting
#: their entire prefixes hid namespace defects affecting 31 K nodes (#1050/1051).
EXPECTED_STUB_PREFIXES = {
    "IMG": "IMG genome and taxon identifiers, referenced from GOLD and MicrobeDecoder",
}

#: Narrow exceptions for identifiers we deliberately do not declare. Keep the
#: namespace canonical: uppercase GOLD is always a legacy-namespace defect.
EXPECTED_STUB_PATTERNS = (
    (re.compile(r"GTDB:[dpcofgs]__.+"), "GTDB taxon strings, referenced as cross-references"),
    (re.compile(r"gold:G[spb]\d+"), "GOLD study, project and biosample identifiers"),
)


def expected_stub_reason(curie: str) -> str:
    """Return the justification for an intentionally undeclared CURIE, if any."""
    prefix = curie.split(":", 1)[0]
    if prefix in EXPECTED_STUB_PREFIXES:
        return EXPECTED_STUB_PREFIXES[prefix]
    for pattern, reason in EXPECTED_STUB_PATTERNS:
        if pattern.fullmatch(curie):
            return reason
    return ""


#: What KGX types a node it invented for an undeclared endpoint.
NAMED_THING_CATEGORY = "biolink:NamedThing"


def _proven_declaration(row: List[str], header: List[str], native_declarations) -> bool:
    """Whether an admitted native declaration proves this exact merged node row."""
    proof = native_declarations.declaration_for(row[0])
    return proof is not None and proof.matches(dict(zip(header, row, strict=False)), merged=True)


def find_stub_nodes(nodes_file: Path, native_declarations=None) -> Dict[str, List[str]]:
    """
    Return nodes KGX synthesized because an edge referenced something undeclared.

    The merge leaves no endpoint without a node row -- KGX invents one -- so the
    question worth asking after a merge is not "what is missing" but "what arrived
    as an invention". Those rows are typed ``biolink:NamedThing`` and carry no
    name, which is the shape #892 objected to.

    A source can declare a node of that shape too: GOLD keeps an organism it cannot
    resolve as a nameless ``biolink:NamedThing`` when its raw data gives no name
    (#1316, #1590). Such a row is left out only when an admitted native
    declaration proves it exactly, the proof merge validation requires before it
    accepts a nameless node. Neither ``provided_by`` nor a prefix is proof.

    :param nodes_file: Path to ``merged-kg_nodes.tsv``.
    :param native_declarations: The merge's admitted native declarations, whose
        ``declaration_for(id)`` returns a proof with ``matches(row, merged=True)``;
        without them every node of that shape is reported.
    :return: ``{CURIE prefix: [CURIEs]}``, sorted, empty when none.
    """
    by_prefix: Dict[str, List[str]] = defaultdict(list)
    with nodes_file.open(encoding="utf-8", errors="replace", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t")
        try:
            header = next(reader)
        except StopIteration:
            return {}
        index: Dict[str, int] = {}
        for position, name in enumerate(header):
            index.setdefault(name, position)
        if CATEGORY_COLUMN not in index or NAME_COLUMN not in index:
            logger.warning("[merge-invariants] %s lacks category/name; skipping the stub-node check", nodes_file.name)
            return {}
        category_at, name_at = index[CATEGORY_COLUMN], index[NAME_COLUMN]
        for row in reader:
            if len(row) <= max(category_at, name_at):
                continue
            if row[category_at] != NAMED_THING_CATEGORY or row[name_at].strip():
                continue
            if native_declarations is not None and _proven_declaration(row, header, native_declarations):
                continue
            by_prefix[row[0].split(":", 1)[0]].append(row[0])
    return {prefix: sorted(curies) for prefix, curies in sorted(by_prefix.items())}


def stub_node_rows(stubs: Dict[str, List[str]]) -> List[List]:
    """
    Render stub counts per prefix and expectation, flagging unintended ones.

    A mixed prefix produces separate yes/no rows: 25 taxon references must not
    cause 15,584 mis-prefixed assembly references to be called expected (#1050).

    :param stubs: Result of :func:`find_stub_nodes`.
    :return: Rows matching :data:`STUB_NODE_REPORT_HEADER`.
    """
    groups: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for prefix, curies in stubs.items():
        for curie in curies:
            groups[prefix, expected_stub_reason(curie)].append(curie)
    return [
        [
            prefix,
            len(curies),
            "yes" if reason else "no",
            # "Expected" is the claim in this file that most needs justifying: it
            # separates rows that are fine from rows that are not. The reason is
            # already written down, so it belongs in the report rather than only
            # in the source a reader would have to go and find (#935).
            reason,
            "|".join(sorted(curies)[:3]),
        ]
        for (prefix, reason), curies in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
    ]


def unmerged_declaration_files(merged_inputs: Iterable[Path]) -> List[Path]:
    """
    Return node files the merged sources counted as declarations that this merge leaves out.

    Finalization does not declare a referenced node again when the ``ontologies``
    output already declares it, and records each node file it counted among its
    inputs. Which of those a merge publishes is the merge's choice
    (``merge.yaml`` leaves out four, ``merge.minimal.yaml`` all of them), so a
    reference to a node only they declare reaches the merged graph as a KGX
    invention. Naming the file turns that stub from a mystery into a known
    consequence of the configuration (#1556).

    Only another finalized source's graph output counts: a node file its own
    finalization record lists among its ``members``. A raw download that happens
    to be named ``*nodes.tsv`` (GOLD's ``GOLD_nodes.tsv``) is an input, not a
    declaration.

    :param merged_inputs: The graph files this merge reads.
    :return: Existing node files recorded as inputs by the finalization records
        beside ``merged_inputs``, finalized as graph members, and not among
        ``merged_inputs``; sorted.
    """
    merged = {Path(path).resolve() for path in merged_inputs}
    found = set()
    for directory in sorted({path.parent for path in merged}):
        for record in sorted(directory.glob(f"*{_FINALIZATION_RECORD}")):
            for item in json.loads(record.read_text(encoding="utf-8")).get("inputs", []):
                path = Path(item["path"]).resolve()
                if path.name.endswith("nodes.tsv") and path not in merged and _finalized_member(path):
                    found.add(path)
    return sorted(found)


def _finalized_member(path: Path) -> bool:
    """Whether a finalization record beside ``path`` lists it as one of that source's graph files."""
    if not path.is_file():
        return False
    for record in path.parent.glob(f"*{_FINALIZATION_RECORD}"):
        try:
            members = json.loads(record.read_text(encoding="utf-8")).get("members") or {}
        except (OSError, ValueError, AttributeError):
            continue
        if path.name in members:
            return True
    return False


def stubs_declared_in(stubs: Dict[str, List[str]], node_files: Iterable[Path]) -> Dict[str, List[str]]:
    """
    Return ``{stub: [file names]}`` for each stub one of ``node_files`` declares.

    :param stubs: Result of :func:`find_stub_nodes`.
    :param node_files: Node TSVs to look in, typically :func:`unmerged_declaration_files`.
    :return: The stubs found, each with the sorted names of the files declaring it.
    """
    wanted = {curie for curies in stubs.values() for curie in curies}
    declared: Dict[str, Set[str]] = defaultdict(set)
    if not wanted:
        return {}
    for path in node_files:
        with Path(path).open(encoding="utf-8", errors="replace", newline="") as handle:
            # No cell can be longer than the file. An over-limit description would
            # otherwise end the whole optional invariants report (#1572).
            limit = csv.field_size_limit(max(csv.field_size_limit(), os.fstat(handle.fileno()).st_size))
            try:
                reader = csv.reader(handle, delimiter="\t")
                header = next(reader, [])
                id_at = header.index(ID_COLUMN) if ID_COLUMN in header else 0
                for row in reader:
                    if len(row) > id_at and row[id_at] in wanted:
                        declared[row[id_at]].add(Path(path).name)
            finally:
                csv.field_size_limit(limit)
    return {curie: sorted(names) for curie, names in sorted(declared.items())}


def stub_incident_rows(
    edges_file: Path,
    stubs: Dict[str, List[str]],
    declared_outside: Optional[Dict[str, List[str]]] = None,
    *,
    quoting=csv.QUOTE_MINIMAL,
) -> List[List]:
    """
    Attribute every anonymous node to its incident assertions, not just prefix samples.

    Only stub IDs, counts and distinct predicate/source strings are retained in
    memory. Source cells are recorded verbatim: malformed legacy serialization
    must remain inspectable, not be silently interpreted as Python (#1070).
    A self-loop counts once for its one incident node. Duplicate headers use
    the first occurrence, consistent with the other merge invariants (#915).
    """
    counts = {curie: 0 for curies in stubs.values() for curie in curies}
    predicates: Dict[str, Set[str]] = defaultdict(set)
    sources: Dict[str, Set[str]] = defaultdict(set)
    if counts:
        with edges_file.open(encoding="utf-8", newline="") as handle:
            reader = tsv_rows(handle, quoting=quoting)
            header = next(reader, [])
            required = [SUBJECT_COLUMN, OBJECT_COLUMN, PREDICATE_COLUMN, PRIMARY_KNOWLEDGE_SOURCE_COLUMN]
            missing = [column for column in required if column not in header]
            if missing:
                raise ValueError(f"Cannot attribute stub nodes: {edges_file} lacks {missing}")
            sub_at, obj_at, pred_at, source_at = [header.index(column) for column in required]
            for row in reader:
                if len(row) <= max(sub_at, obj_at, pred_at, source_at):
                    raise ValueError(f"Cannot attribute stub nodes: short edge row at line {reader.line_num}")
                for curie in {row[sub_at], row[obj_at]}:
                    if curie not in counts:
                        continue
                    counts[curie] += 1
                    if row[pred_at]:
                        predicates[curie].add(row[pred_at])
                    if row[source_at]:
                        sources[curie].add(row[source_at])
    return [
        [
            curie,
            "yes" if expected_stub_reason(curie) else "no",
            expected_stub_reason(curie),
            counts[curie],
            "|".join(sorted(predicates[curie])),
            "|".join(sorted(sources[curie])),
            "|".join((declared_outside or {}).get(curie, ())),
        ]
        for curie in sorted(counts)
    ]
