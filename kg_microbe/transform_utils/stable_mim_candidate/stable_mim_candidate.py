"""Admit native final-combined MIM inputs through the ordinary source finalizer."""

import csv
import hashlib
import io
import json
import os
import tarfile
import tempfile
from pathlib import Path

from kg_microbe.transform_utils.transform import Transform
from kg_microbe.utils.graph_schema import canonical_header, canonical_tsv_rows
from kg_microbe.utils.ingredient_bundle_contract import read_json
from kg_microbe.utils.stable_source_candidate import (
    REGISTERED_OWNER_CONTRACT,
    StableSourceCandidate,
    _keys,
    _require,
    _Snapshots,
)
from kg_microbe.utils.stable_source_native_bridge import CONSERVATION_CAPABILITY
from kg_microbe.utils.tsv_io import tsv_dict_writer

SOURCE = "stable_mim_candidate"
SELECTION = "stable_mim_build_selection"
PRIVATE_GRAPH = "stable-mim-candidate"


class StableMIMBuild:
    """Execute the selected validators and retain the live native checks for this operation."""

    def __init__(self, selector, digest):
        """Bind a raw-root build selection to the native release and full combined reconstruction."""
        selector = Path(selector)
        raw = selector.read_bytes()
        _require(hashlib.sha256(raw).hexdigest() == digest, "Stable MIM build selection changed")
        spec = read_json(raw)
        _keys(spec, {"native_selection", "integration_selection", "external_manifest_sha256"})
        native = spec["native_selection"]
        _keys(native, {"path", "sha256"})
        _require(Path(native["path"]).is_absolute(), "Absolute native selection path required")
        candidate = StableSourceCandidate(Path(native["path"]), selection_sha256=native["sha256"])
        _require(candidate.selection["contract"] == REGISTERED_OWNER_CONTRACT, "Registered-owner v2 selection required")
        candidate.bind_external_release(spec["external_manifest_sha256"])
        _require(
            CONSERVATION_CAPABILITY in candidate.payload()["provenance"]["source_manifest"]["required_capabilities"],
            "Selected native source lacks full CM/KGM conservation capability",
        )
        integration = spec["integration_selection"]
        _require(isinstance(integration, dict), "An independently pinned final integration selection is required")
        _keys(integration, {"path", "sha256"})
        _require(Path(integration["path"]).is_absolute(), "Absolute final integration selection path required")
        result = candidate.verify_final_combined(Path(integration["path"]), selection_sha256=integration["sha256"])
        self.candidate = candidate
        self.receipt = {
            "source": SOURCE,
            "status": result["status"],
            "production_authorized": False,
            "medium_presence_authorized": False,
            "build_selection_sha256": digest,
            "native_selection_sha256": native["sha256"],
            "source_manifest_sha256": result["source_manifest_sha256"],
            "integration_selection_sha256": integration["sha256"],
            "external_manifest_sha256": spec["external_manifest_sha256"],
        }

    def verify_rows(self, directory):
        """Require complete native assertions and stable identifiers after finalization or serialization."""
        rows = []
        for name, is_node in (("nodes.tsv", True), ("edges.tsv", False)):
            path = Path(directory) / name
            with path.open(encoding="utf-8", newline="") as stream:
                rows.append(list(canonical_tsv_rows(stream, path=path, is_node=is_node)))
        self.candidate.verify_graph_rows(*rows)

    def verify_archive(self, directory):
        """Read the actual strict merge artifact before its publication into the private workspace."""
        with tarfile.open(directory / (PRIVATE_GRAPH + ".tar.gz")) as archive:
            manifest = json.load(archive.extractfile("manifest.json"))
            _require(manifest["provenance"]["stable_mim_candidate"] == self.receipt, "Private provenance differs")
            rows = []
            for name, is_node in (("nodes.tsv", True), ("edges.tsv", False)):
                name = PRIVATE_GRAPH + "_" + name
                with archive.extractfile(name) as raw, io.TextIOWrapper(raw, encoding="utf-8", newline="") as stream:
                    rows.append(list(canonical_tsv_rows(stream, path=name, is_node=is_node)))
            self.candidate.verify_graph_rows(*rows)

    @staticmethod
    def require_destination(config, directory, selected_paths, graph_dir):
        """Confine the native-only merge to the separately named candidate in its own workspace."""
        graph = config["merged_graph"]
        source = graph.get("source", {})
        destination = {"format": "tsv", "compression": "tar.gz", "filename": PRIVATE_GRAPH}
        _require(
            set(source) == {SOURCE}
            and list(graph["destination"].values()) == [destination]
            and not graph.get("operations")
            and sorted(Path(p).resolve() for p in selected_paths)
            == sorted(directory / n for n in ("nodes.tsv", "edges.tsv"))
            and graph_dir == directory.parent.parent / "merged",
            "Private stable MIM requires its isolated source-only merge configuration",
        )


class StableMIMCandidateTransform(Transform):
    """Produce a private finalized stable-MIM graph after native final-combined admission."""

    TSV_QUOTING = csv.QUOTE_NONE
    REQUIRED_CONSUMED_INPUTS = (SELECTION,)
    CODE_INPUTS = (
        "kg_microbe/utils/stable_ingredient_kgx.py",
        "kg_microbe/utils/stable_source_candidate.py",
        "kg_microbe/utils/stable_source_conservation.py",
        "kg_microbe/utils/stable_source_integration.py",
        "kg_microbe/utils/stable_source_native_bridge.py",
        "kg_microbe/utils/stable_source_transitions.py",
        "scripts/mim_reviewed_release.py",
    )

    def __init__(self, input_dir=None, output_dir=None):
        """Require an explicitly private output tree before creating a source directory."""
        root = Path(__file__).resolve().parents[3]
        chosen = Path(output_dir or "data/transformed").absolute()
        raw = Path(input_dir or "data/raw").absolute()
        _require(
            chosen.resolve() == chosen
            and (chosen / SOURCE).resolve() == chosen / SOURCE
            and raw.resolve() == raw
            and raw.name == "raw"
            and chosen == raw.parent / "transformed"
            and not chosen.is_relative_to(root),
            "Select sibling private raw and transformed directories outside the consumer checkout",
        )
        checks = _Snapshots()
        spec = read_json(checks.add(raw / SOURCE / "selection.json"))
        native = spec["native_selection"]
        selected = read_json(checks.add(native["path"], native["sha256"]))
        protected = [root, Path(selected["mim_root"]), Path(selected["producer_root"])]
        if spec["integration_selection"] is not None:
            integration = spec["integration_selection"]
            selected = read_json(checks.add(integration["path"], integration["sha256"]))
            protected.append(Path(selected["current_kgm"]["root"]))
        for location in protected:
            protected_path = Path(str(location.resolve()).casefold())
            workspace = Path(str(raw.parent).casefold())
            _require(
                not workspace.is_relative_to(protected_path)
                and not protected_path.is_relative_to(workspace)
                and not any(location.samefile(ancestor) for ancestor in (raw.parent, *raw.parent.parents))
                and not any(raw.parent.samefile(ancestor) for ancestor in location.parents),
                "Private stable MIM workspace overlaps a selected checkout",
            )
        super().__init__(SOURCE, input_dir, chosen)
        self.private_directory = self.output_dir.resolve()
        self.selector_sha256 = hashlib.sha256(checks.files[raw / SOURCE / "selection.json"][0]).hexdigest()
        self.build = None
        self.producer_native_inputs = None

    def run(self, data_file=None, show_status=True):
        """Execute native validation before staging either graph member."""
        self.begin_consumed_inputs()
        self.build = None
        self.producer_native_inputs = None
        try:
            path = self.input_base_dir / SOURCE / "selection.json"
            with self.consume_input(SELECTION, path) as stream:
                stream.read()
            pin = self.consumed_input_snapshots[SELECTION]["sha256"]
            _require(pin == self.selector_sha256, "Stable MIM build selection changed before transform")
            self.build = StableMIMBuild(path, pin)
            self.producer_native_inputs = self.build.receipt.copy()
            self.build.candidate.bind_to_transform(self)
            projected = self.build.candidate.graph_rows()
            with tempfile.TemporaryDirectory(prefix=".stable-mim-", dir=self.output_dir) as temporary:
                stage = Path(temporary)
                for rows, name, is_node in zip(projected, ("nodes.tsv", "edges.tsv"), (True, False), strict=True):
                    columns = canonical_header({key for row in rows for key in row}, is_node)
                    with (stage / name).open("x", encoding="utf-8", newline="") as stream:
                        writer = tsv_dict_writer(stream, columns, quoting=csv.QUOTE_NONE, quotechar=None)
                        writer.writeheader()
                        writer.writerows(rows)
                self.build.verify_rows(stage)
                self.verify_consumed_inputs()
                for name in ("nodes.tsv", "edges.tsv"):
                    os.replace(stage / name, self.output_dir / name)
        except BaseException as error:
            self._consumed_input_error = str(error)
            raise

    def verify_native_inputs(self, *, byte_verified=False, output_dir=None):
        """Recheck original selected directories, revisions and finalized graph rows."""
        _require(self.output_dir.resolve() == self.private_directory, "Private stable MIM source directory changed")
        if self.build is None:
            snapshot = self.consumed_input_snapshots[SELECTION]
            _require(snapshot["sha256"] == self.selector_sha256, "Recorded stable MIM selection differs")
            self.build = StableMIMBuild(self.input_base_dir / SOURCE / "selection.json", self.selector_sha256)
        _require(self.producer_native_inputs == self.build.receipt, "Native stable MIM record differs")
        self.build.candidate.verify_current()
        if output_dir is not None:
            self.build.verify_rows(output_dir)

    @staticmethod
    def verify_recorded_native_inputs(report, report_path, *, admission):
        """Reconstruct native approval, source-byte closure and finalized graph during strict merge admission."""
        raw = Path(report["raw_input_directory"])
        directory = raw.parent / "transformed" / SOURCE
        _require(
            raw.name == "raw" and admission.bind_path(directory) == directory == report_path.parent,
            "Finalized stable MIM source is outside its selected private workspace",
        )
        expected = raw / SOURCE / "selection.json"
        snapshot = report["consumed_inputs"][SELECTION]
        _require(Path(snapshot["path"]) == expected, "Wrong stable MIM input selection")
        build = StableMIMBuild(expected, snapshot["sha256"])
        _require(report.get("producer_native_inputs") == build.receipt, "Finalized stable MIM record differs")
        recorded = {
            name: value for name, value in report["consumed_inputs"].items() if name.startswith("stable_mim_candidate/")
        }
        _require(
            recorded == build.candidate.consumed_input_bindings(), "Recorded stable MIM native input closure differs"
        )
        build.verify_rows(report_path.parent)
        admission.capture_resolution(build.candidate.verify_current)
        previous = getattr(admission, "stable_mim_build", None)
        _require(previous is None or previous[0] == report_path.parent, "Multiple private stable MIM generations")
        admission.stable_mim_build = report_path.parent, build
