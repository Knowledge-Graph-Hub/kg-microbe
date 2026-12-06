"""Invoke the native reviewed-subset validator from an explicitly authenticated source checkout."""

import importlib.util
import runpy
import sys
from pathlib import Path


def bind_native_package(root):
    """Load the verified initializer at its original path without adding its parent to the import path."""
    source = Path(root) / "src"
    sys.path[:] = [entry for entry in sys.path if Path(entry).resolve() != source]
    initializer = source / "mediaingredientmech" / "__init__.py"
    spec = importlib.util.spec_from_file_location("mediaingredientmech", initializer)
    if spec is None or spec.loader is None:
        raise ImportError("Cannot load the verified native package")
    package = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = package
    spec.loader.exec_module(package)


def main():
    """Enter the genuine MIM CLI with the selected interpreter, package and original evidence root."""
    root, review, output = sys.argv[1:]
    bind_native_package(root)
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
