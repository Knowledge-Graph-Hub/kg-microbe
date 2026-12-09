"""Verify the original v3 MediaDive source archive with the enrolled ingredient reader (KG #2093, 2026-12-09)."""

import argparse
from pathlib import Path

from archive_nested_material_source_2074 import BASE, VERSION

from kg_microbe.transform_utils.mediadive import input_manifest, reviewed_ingredient

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Finalized MediaDive source-only tar.gz from the v3 rehearsal")
    args = parser.parse_args()
    reviewed_ingredient.verify_archive(args.archive, BASE, input_manifest.PROFILE, VERSION)
    print(f"Verified all enrolled recipe ingredient positions in {args.archive.name} under input manifest {VERSION}")
