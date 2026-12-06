"""Admit a signed native source subset solely for identifier-level evidence and lookup."""

import os
import subprocess
import tempfile
from pathlib import Path

from kg_microbe.ingredient_identifier_sources import digest, external_partition, safe_root
from kg_microbe.transform_utils.mim_registry.registry import require
from kg_microbe.utils.ingredient_bundle_contract import read_json
from kg_microbe.utils.stable_source_candidate import _git, _head, _path, producer_members

PRODUCER = "120b71ce1a6e42585d4d1b41d492d6afe51fd8be"
PYTHON = "b6019173e99ba481ce8a2852ffbf19cdaa9b7352d7e40c92bbd408d47da11b2b"
# Hash of the lexical interpreter path from the independently verified December
# two-source candidate. Distinct virtual environments may share a Python binary.
REVIEWED_RUNTIME_LOCATOR = "06ea8f7d09208539ae12e08e3e220909e9b7e0f96ec444d9076eed10b42b6790"
INVENTORY = (
    "50906cbfcc082e6d4fabb5be1cf38ebf1ef68c5ed6e4dc1f161efc7ee8c6217e",
    "2ec4a83546cc054c6e2b93ab29160f893ff8de2ea35100c757d261445fc5ddbe",
)
CAPABILITIES = {
    "reviewed-source-bindings-v1",
    "culturemech-intake-v3-replay-v1",
    "cm-v3-kgm-source-conservation-v1",
    "reviewed-original-source-subset-v1",
}
# Original provider, native target, two independent reports, disposition and reviewed occurrence count.
REVIEWED = {
    5118: (
        "mediadive.ingredient:11",
        "3688210a788a969e9da56cfbd2e0906ab1b45e96cb24f53ddc0e550cd0b79b4e",
        "eb5ad76dba70690e769351507fc8dfb0712ef2699f60b12e430c67bc0527f89e",
        "e841478019c18347494ae743ded1fda6410019d801120914bf5a97d3c79e369b",
        "SUPPORTED",
        1311,
    ),
    5368: (
        "mediadive.ingredient:2439",
        "da70e6fd080d17b4cad6974504b9048283d4d7f3e8358cca4dd8482ffb76f026",
        "757baa2f3aff2ac35cba5b3c96cad6eb7ed33cac3b81aab875fba9a8699d95e0",
        "963e71114e6625b16809b934df195759e6f1a930009e556f7c9db92fe0627794",
        "SUPPORTED",
        1,
    ),
    5512: (
        "mediadive.ingredient:99",
        "648ad608cbb5b734f1c018c95436e06b13ceb238d74ac9ca4f81f0fe376baac8",
        "5285a33866f1b79a6b2dc7613306eb807963b7cd662e2f9dcaf5fb9ca5997e66",
        "0cb096d86e046b4302fb9c5c5db7453ace46bb56105d781c69e08a4aae5be4fb",
        "WITHHOLD",
        35,
    ),
}


def _selected(science, manifest, decisions):
    """Match the selected native bundle to frozen full-scope source and independent report hashes."""
    require(
        science["capability"] == "reviewed-original-source-subset-v1"
        and (science["source"]["nodes_sha256"], science["source"]["occurrences_sha256"]) == INVENTORY,
        "Different original source inventory",
    )
    require(
        manifest["semantic_status"] == "REVIEWED_SUBSET_CANDIDATE_ONLY"
        and manifest["production_authorized"] is False
        and set(manifest["required_capabilities"]) == CAPABILITIES,
        "Missing native subset and conservation capabilities",
    )
    coverage = manifest["coverage"]
    require(
        (coverage["source_entities"], coverage["source_occurrences"]) == (5514, 215825), "Different original coverage"
    )
    positions = [case["payload"]["source_position"] for case in decisions]
    require(
        positions
        and positions == sorted(set(positions)) == coverage["reviewed_positions"]
        and len(positions) == coverage["reviewed_entities"]
        and sum(len(case["payload"]["occurrences"]) for case in decisions) == coverage["reviewed_occurrences"],
        "Different selected review coordinates",
    )
    for case in decisions:
        record = case["payload"]
        pos = record["source_position"]
        roles = [manifest["inputs"][case[role]["reference"]["path"]] for role in ("primary", "skeptic")]
        require(
            type(pos) is int
            and pos in REVIEWED
            and (record["source_id"], case["payload_sha256"], *roles, case["disposition"], len(record["occurrences"]))
            == REVIEWED[pos],
            "Unrecognized scientific review, position, or provider",
        )
        require(
            all(
                item["row"]["assembly_original_table"]
                and item["row"]["provider"] == "mediadive"
                and item["row"]["kind"] == "raw_solution_recipe"
                for item in record["occurrences"]
            ),
            "Changed original observation scope",
        )


def reviewed_interpreter(runtime, audit):
    """Bind the independently admitted deployment path before resolving its executable."""
    executable = Path(runtime)
    require(
        executable.is_absolute()
        and str(executable) == runtime
        and digest(os.fsencode(runtime)) == REVIEWED_RUNTIME_LOCATOR
        and audit.capture(executable.resolve(strict=True))["sha256"] == PYTHON,
        "Different native interpreter deployment",
    )
    return executable


def _native(root, runtime, review_path, product, audit):
    """Run the maintained subset validator using the committed producer closure and known native runtime."""
    require(_head(root) == PRODUCER, "Different native producer revision")
    # Git object IDs authenticate every first-party file that can enter the native
    # interpreter, including the package initializer, before importing the package.
    members = producer_members(root)
    listing = _git(
        root,
        "ls-tree",
        "-rz",
        PRODUCER,
        "--",
        "src/mediaingredientmech",
        "scripts/record_review.py",
        "schema/record_review.yaml",
        ".python-version",
        "uv.lock",
        "pyproject.toml",
    )
    committed = {}
    for entry in listing.rstrip(b"\0").split(b"\0"):
        meta, name = entry.split(b"\t", 1)
        mode, kind, blob = meta.split()
        require(kind == b"blob" and mode in {b"100644", b"100755"}, "Unexpected native producer member")
        committed[name.decode()] = blob.decode()
    require(set(members) == committed.keys(), "Changed native producer module inventory")
    for name in members:
        file = _path(root, name)
        actual = audit.capture(file)["sha256"]
        expected = digest(_git(root, "cat-file", "blob", committed[name]))
        require(actual == expected, "Changed committed native producer file")
    executable = reviewed_interpreter(runtime, audit)
    bridge = Path(__file__).with_name("reviewed_subset_native.py").resolve(strict=True)
    audit.capture(bridge)
    with tempfile.TemporaryDirectory(prefix="kgm-id-pyc-") as empty:
        child = subprocess.run(  # noqa: S603 - the native executable and loader are byte-pinned, with no shell.
            [
                str(executable),
                "-I",
                "-B",
                "-X",
                "pycache_prefix=" + empty,
                str(bridge),
                str(root),
                str(review_path),
                str(product),
            ],
            cwd=root,
            env={"PATH": os.defpath, "GIT_OPTIONAL_LOCKS": "0"},
            capture_output=True,
            check=False,
        )
    require(
        child.returncode == 0,
        "Maintained MIM validate-reviewed-subset failed: " + child.stderr.decode(errors="replace")[-1200:],
    )
    require(_head(root) == PRODUCER, "Native producer moved during inspection")
    return read_json(child.stdout)


def subset_decisions(option, registry, audit):
    """Replay the original paired scientific contract and return the exact authorized decision bytes."""
    require(
        set(option) == {"native_root", "python", "request", "request_sha256", "directory", "manifest_sha256"},
        "Unexpected subset selector",
    )
    root, product = safe_root(option["native_root"]), safe_root(option["directory"])
    request = _path(root, option["request"])
    require(audit.capture(request)["sha256"] == option["request_sha256"], "Changed signed subset request")
    science = audit.read_json(request)
    pin = option["manifest_sha256"]
    require(audit.capture(product / "manifest.json")["sha256"] == pin, "Changed signed subset manifest")
    manifest = audit.read_json(product / "manifest.json")
    members = manifest["files"]
    require(set(p.name for p in product.iterdir()) == {"manifest.json", *members}, "Changed native subset inventory")
    for name, expected in members.items():
        require(
            Path(name).name == name and audit.capture(_path(product, name))["sha256"] == expected,
            "Different scientific product member",
        )
    decisions = audit.read_json(product / "source-decisions.json")
    origin = audit.read_json(product / "producer.json")["generation_origin"]
    require(
        origin["executable"] == option["python"] and origin["root"] == str(root),
        "Different original producer runtime or checkout",
    )
    _selected(science, manifest, decisions)
    external_partition(manifest, product, registry, audit)
    for case in decisions:
        for role in ("primary", "skeptic"):
            path = case[role]["reference"]["path"]
            for name in (path, str(Path(path).with_name("review.md"))):
                require(
                    audit.capture(_path(root, name))["sha256"] == manifest["inputs"][name], "Different native report"
                )
    require(
        _native(root, option["python"], request, product, audit) == manifest, "Different reconstructed native manifest"
    )
    return [(case, manifest, pin) for case in decisions]
