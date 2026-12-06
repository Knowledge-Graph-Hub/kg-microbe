"""Run the explicit reviewed MIM registry layer through normal KGM source and archive admission."""

import csv
import io
import json
import os
import tarfile
import tempfile
from contextlib import ExitStack
from pathlib import Path

from kg_microbe.transform_utils.mim_registry.graph import RegistryGraph
from kg_microbe.transform_utils.mim_registry.registry import SOURCE, load_registry_release, require
from kg_microbe.transform_utils.transform import Transform
from kg_microbe.utils.graph_schema import canonical_header, canonical_tsv_rows
from kg_microbe.utils.tsv_io import tsv_dict_writer

ARCHIVE = "mim-reviewed-registry"


class RegistryBuild:
    """Retain the authenticated inputs, complete native readback and graph for a single attempt."""

    def __init__(self, selector):
        """Run the native registry and authentic ordinary release validators before graph construction."""
        reviewed, owners, self.receipt, self.inputs = load_registry_release(selector)
        self.graph = RegistryGraph(reviewed, owners, self.receipt["native_micro_declarations"])
        self.receipt.update(
            active_external=sum(k[0].startswith("MIM.ingredient:") for k in self.graph.edges),
            nodes=len(self.graph.nodes),
            edges=len(self.graph.edges),
        )

    def verify_rows(self, directory):
        """Read both finalized or raw graph files as canonical KGM TSV."""
        with ExitStack() as stack:
            rows = []
            for name, is_node in (("nodes.tsv", True), ("edges.tsv", False)):
                path = Path(directory) / name
                stream = stack.enter_context(path.open(encoding="utf-8", newline=""))
                rows.append(canonical_tsv_rows(stream, path=path, is_node=is_node))
            self.graph.verify(*rows)

    def verify_archive(self, directory):
        """Read the actual compressed KGX members before the ordinary merge publishes anything."""
        with tarfile.open(Path(directory) / (ARCHIVE + ".tar.gz")) as source, ExitStack() as stack:
            with source.extractfile("manifest.json") as native:
                provenance = json.load(native)["provenance"]
            require(
                provenance.get(SOURCE) == self.receipt
                and provenance["source_finalization"] == {"required": True, "diagnostic_opt_out": False},
                "Reviewed registry archive lacks native admission provenance",
            )
            rows = []
            for name, is_node in ((ARCHIVE + "_nodes.tsv", True), (ARCHIVE + "_edges.tsv", False)):
                members = [m for m in source.getmembers() if m.name == name]
                require(
                    len(members) == 1 and members[0].isfile(), "Missing or duplicate reviewed registry archive member"
                )
                stream = stack.enter_context(
                    io.TextIOWrapper(source.extractfile(members[0]), encoding="utf-8", newline="")
                )
                rows.append(canonical_tsv_rows(stream, path=name, is_node=is_node))
            self.graph.verify(*rows)


class MIMRegistryTransform(Transform):
    """Explicit private graph layer for native registered identifiers and released external decisions."""

    TSV_QUOTING = csv.QUOTE_NONE
    REQUIRED_CONSUMED_INPUTS = (
        "registry_selection",
        "registry_archive",
        "registry_release_pin",
        "registry_manifest",
        "registry_micro",
    )
    CODE_INPUTS = (
        "scripts/mim_reviewed_release.py",
        "scripts/refresh_reviewed_mim.py",
        "scripts/mim_conservative_refresh.py",
        "kg_microbe/utils/ingredient_bundle_contract.py",
        "kg_microbe/utils/stable_ingredient_kgx.py",
    )

    def __init__(self, input_dir=None, output_dir=None):
        """Select sibling private raw/transformed directories without modifying a checkout's build outputs."""
        raw = Path(input_dir or "data/raw").absolute()
        output = Path(output_dir or "data/transformed").absolute()
        root = Path(__file__).resolve().parents[3]
        require(
            raw.name == "raw"
            and raw.resolve() == raw
            and output == raw.parent / "transformed"
            and output.resolve() == output
            and (output / SOURCE).resolve() == output / SOURCE
            and not output.is_relative_to(root),
            "Choose isolated sibling raw and transformed directories",
        )
        super().__init__(SOURCE, raw, output)
        self.build = None
        self.producer_native_inputs = None

    def run(self, data_file=None, show_status=True):
        """Stage both members only after reading and checking an immutable reviewed generation."""
        self.begin_consumed_inputs()
        try:
            require(data_file is None, "MIM registry requires the selected raw input")
            selector = self.input_base_dir / SOURCE / "selection.json"
            with self.consume_input("registry_selection", selector) as stream:
                stream.read()
            self.build = RegistryBuild(selector)
            require(
                self.consumed_input_snapshots["registry_selection"] == self.build.inputs["registry_selection"],
                "Registry selection changed during read",
            )
            self._consumed_input_snapshots.update(self.build.inputs)
            self.producer_native_inputs = self.build.receipt
            self.verify_consumed_inputs()
            with tempfile.TemporaryDirectory(dir=self.output_dir, prefix=".registry-") as temporary:
                stage = Path(temporary)
                for name, records, is_node in (
                    ("nodes.tsv", self.build.graph.nodes, True),
                    ("edges.tsv", self.build.graph.edges, False),
                ):
                    header = canonical_header({k for row in records.values() for k in row}, is_node)
                    with (stage / name).open("x", encoding="utf-8", newline="") as stream:
                        writer = tsv_dict_writer(stream, header, quoting=csv.QUOTE_NONE, quotechar=None)
                        writer.writeheader()
                        writer.writerows(records.values())
                self.build.verify_rows(stage)
                self.verify_consumed_inputs()
                for name in ("nodes.tsv", "edges.tsv"):
                    os.replace(stage / name, self.output_dir / name)
        except BaseException as error:
            self._consumed_input_error = str(error)
            raise

    def verify_native_inputs(self, *, byte_verified=False, output_dir=None):
        """Bind the selected registry, release and graph through ordinary finalization and repeat-finalization."""
        if self.build is None:
            self.build = RegistryBuild(self.input_base_dir / SOURCE / "selection.json")
        require(
            self.producer_native_inputs == self.build.receipt
            and all(self.consumed_input_snapshots.get(k) == v for k, v in self.build.inputs.items()),
            "MIM registry native binding changed",
        )
        if output_dir is not None:
            self.build.verify_rows(output_dir)

    @staticmethod
    def verify_recorded_native_inputs(report, report_path, *, admission):
        """Reconstruct the authentic graph and retain all original inputs through final archive publication."""
        raw = Path(report["raw_input_directory"])
        root = raw.parent / "transformed" / SOURCE
        require(
            raw.name == "raw" and admission.bind_path(root) == root == report_path.parent,
            "Wrong private registry workspace",
        )
        selector = raw / SOURCE / "selection.json"
        require(
            report["consumed_inputs"]["registry_selection"]["path"] == str(selector), "Wrong private registry selector"
        )
        build = RegistryBuild(selector)
        require(
            report.get("producer_native_inputs") == build.receipt
            and all(report["consumed_inputs"].get(k) == v for k, v in build.inputs.items()),
            "Finalized registry input closure changed",
        )
        build.verify_rows(root)
        previous = getattr(admission, "mim_registry_build", None)
        require(previous is None or previous[0] == root, "Multiple reviewed registry generations")
        admission.mim_registry_build = (root, build)


def merge_build(config, admission, selected_paths, graph_dir):
    """Require an isolated strict graph for this release, including aliases of the registered producer."""
    names = config["merged_graph"]["source"]
    native = getattr(admission, "mim_registry_build", None)
    require(
        not config["configuration"].get("allow_unfinalized_sources") and native is not None,
        "Reviewed registry merge requires strict finalized inputs",
    )
    directory, build = native
    if "reviewed_mim_source_supplement" in config["configuration"]:
        from kg_microbe.merge_utils.reviewed_mim_source_supplement import ReviewedSourceSupplement

        return ReviewedSourceSupplement(config, admission, selected_paths, graph_dir, directory, build)
    if "mediadive_reviewed_mim" in names:
        from kg_microbe.transform_utils.mim_registry.overlay import ReviewedMediaDiveOverlay

        return ReviewedMediaDiveOverlay(config, admission, selected_paths, graph_dir, directory, build)
    require(
        set(names) == {SOURCE}
        and sorted(Path(p).resolve() for p in selected_paths)
        == sorted((directory / "nodes.tsv", directory / "edges.tsv"))
        and graph_dir == directory.parent.parent / "merged"
        and not config["merged_graph"].get("operations")
        and list(config["merged_graph"]["destination"].values())
        == [{"format": "tsv", "compression": "tar.gz", "filename": ARCHIVE}],
        "Select the isolated reviewed registry source and its own private archive",
    )
    return build
