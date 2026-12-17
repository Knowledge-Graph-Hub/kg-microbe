"""
Reopen the v6 MediaDive source archive against original inputs (KG #2121, 2026-12-09).

Inputs are the source selection, its pinned census and the finalized graph.
Output is a private source archive and a public-safe aggregate receipt.
"""

import argparse
import inspect
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

from archive_nested_material_source_2074 import BASE, write_source_package

from kg_microbe.merge_utils.artifact_manifest import stream_identity
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.merge_utils.source_qualifications import admitted_ingredient_selection, selected_qualifications
from kg_microbe.transform_utils.mediadive import input_manifest
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.utils.ingredient_bundle_contract import content_sha256, read_json
from kg_microbe.utils.source_finalization import verify_finalized_source_files

CENSUS = "0d19b012249e71c73ac415b4de2ca89eac3841b1f122a80741e3cbc96540b3a2"
VERSION = "336cfed81544dc31795fbe56bb7fa0f03b40a341fb67322fab899312373a58a6"
MARKER = "16ee32e192b1b859f356893adeb3371babdb52fabad00b488d0aa1810d66a260"
FINAL_BLOCKER = "final_archive_ingredient_occurrences_unverified"
READER = "74a29e15c3692cdb90d54f5afc5ebe4936deb22c"
require = input_manifest.require


def read_archive(reader, selection, archive):
    """Invoke the normal ingredient release CLI from its separately populated checkout."""
    run = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "kg_microbe.run", "check-ingredient-release", str(selection), "--archive", str(archive)],
        cwd=reader,
        env={**os.environ, "PYTHONPATH": str(reader)},
        stdout=subprocess.PIPE,
        check=False,
    )
    require(run.returncode == 2, "expected the ordinary release CLI to report remaining build blockers")
    result = read_json(run.stdout)
    require(result["kgm_gate_revision"] == READER, "different archive reader")
    return result


def rehearse(selection, census_path, output, reader):
    """Preserve the source graph and compare an independent archive census with the loose census."""
    guard = SourceAdmission()
    original = guard.capture(census_path, retain=True)
    require(content_sha256(original) == CENSUS, "different source-only v6 census")
    reference = read_json(original)
    require(reference["archive"] == "unverified" and FINAL_BLOCKER in reference["blockers"], "wrong baseline scope")
    chosen = read_json(guard.capture(selection, retain=True))
    source = Path(chosen["mediadive"]).resolve(strict=True)
    marker_path = source / "source_finalization.json"
    marker = guard.capture(marker_path, retain=True)
    require(content_sha256(marker) == reference["source_finalization_sha256"] == MARKER, "different finalized source")
    producer_dir = Path(read_json(marker)["producer_code"]["directory"]).resolve(strict=True)
    require(
        Path(inspect.getfile(MediaDiveTransform)).resolve().parent == producer_dir
        and Path.cwd().resolve() == source.parents[2],
        "run with the finalized producer checkout as the working directory and import root",
    )
    paths = [source / name for name in ("nodes.tsv", "edges.tsv")]
    verify_finalized_source_files(paths)
    MediaDiveTransform.verify_recorded_native_inputs(read_json(marker), marker_path, admission=guard)
    for path in paths:
        require(guard.capture(path) == reference["source_members"][path.name], "changed finalized graph member")
    claims = selected_qualifications(guard, paths)
    require(admitted_ingredient_selection(claims) == (input_manifest.PROFILE, VERSION), "wrong archive enrollment")
    with TemporaryDirectory(dir=output.parent) as directory:
        archive = Path(directory) / "source.tar.gz"
        receipt = write_source_package(
            guard, paths, claims, MARKER, VERSION, archive, download_pair=reference["mim_download_pair"]
        )
        checked = read_archive(reader, selection, archive)
        require(
            checked["archive"] == "mediadive_occurrences_match"
            and checked["archive_sha256"] == receipt["physical_source_archive_sha256"]
            and checked["production_ready"] is False
            and set(checked["blockers"]) == set(reference["blockers"]) - {FINAL_BLOCKER},
            "archive or residual blockers differ from the source-only requirement",
        )
        # The native reader can run from a different Git checkout. Every scientific
        # census field and physical source pin must still match the original.
        varying = {"archive", "archive_sha256", "blockers", "kgm_gate_revision"}
        require(
            {k: v for k, v in checked.items() if k not in varying}
            == {k: v for k, v in reference.items() if k not in varying},
            "archived source census differs from the reference",
        )
        with tarfile.open(archive, "r:gz") as tar:
            member_count = len(tar.getnames())
            for path in paths:
                with tar.extractfile(f"{BASE}_{path.name}") as member:
                    measured = stream_identity(member)
                require(
                    measured == receipt["source_graph"][path.name]
                    and all(measured[k] == v for k, v in reference["source_members"][path.name].items()),
                    "physical archive graph member differs from the frozen census",
                )
        guard.verify()
        os.link(archive, output)
    require(guard.capture(output)["sha256"] == checked["archive_sha256"], "persisted source archive differs")
    return {
        **receipt,
        "input_manifest_sha256": VERSION,
        "loose_census_sha256": CENSUS,
        "archive_reader": checked["archive"],
        "archive_member_count": member_count,
        "archive_reader_revision": checked["kgm_gate_revision"],
        "source_producer_revision": checked["kgm_producer_checkout_revision"],
        "source_archive_blockers": checked["blockers"],
        "original_positions": checked["mediadive_recipe_ingredient_occurrences"],
        "direct_identity_counts": checked["mediadive"]["occurrences_by_identity_evidence"],
        "nested_identity_counts": {
            field: checked["mediadive_nested_solutions"][field]
            for field in ("reviewed_whole_material_occurrences", "unverified_whole_material_occurrences")
        },
        "direct_endpoints_sha256": checked["occurrence_endpoint_sha256"],
        "nested_endpoints_sha256": checked["mediadive_nested_solutions"]["occurrence_endpoint_sha256"],
        "production_archive_verified": False,
    }


def main():
    """Rehearse on a fresh private archive path and save the aggregate result."""
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("selection", "loose_census", "archive", "receipt", "reader_checkout"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    require(not args.archive.exists() and not args.receipt.exists(), "select fresh output paths")
    result = rehearse(
        args.selection.resolve(strict=True),
        args.loose_census,
        args.archive.absolute(),
        args.reader_checkout.resolve(strict=True),
    )
    with args.receipt.open("x") as stream:
        stream.write(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
