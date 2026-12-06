"""Invoke the native reviewed-subset validator from an explicitly authenticated source checkout."""

import runpy
import sys
from pathlib import Path


def main():
    """Enter the genuine MIM CLI with the selected interpreter, package and original evidence root."""
    root, review, output = sys.argv[1:]
    sys.path.insert(0, str(Path(root) / "src"))
    sys.argv = [
        "mediaingredientmech.export.source_bindings",
        "--root",
        root,
        "--review",
        review,
        "--output",
        output,
        "--validate-reviewed-subset",
    ]
    runpy.run_module("mediaingredientmech.export.source_bindings", run_name="__main__")


if __name__ == "__main__":
    main()
