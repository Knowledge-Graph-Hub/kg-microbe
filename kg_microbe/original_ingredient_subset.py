"""Admit a signed native source subset solely for identifier-level evidence and lookup."""

import csv
import io
import os
import re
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
POLICY = "kg_microbe/profiles/reviewed_ingredient_positions_v1.tsv"
FIELDS = (
    "source_position",
    "source_id",
    "target_sha256",
    "primary_report_sha256",
    "skeptic_report_sha256",
    "disposition",
    "occurrences",
)


def parse_position_policy(raw):
    """Validate unique IDs/positions and the closed, scalar source review policy schema."""
    reader = csv.reader(io.StringIO(raw.decode(), newline=""), delimiter="\t", quoting=csv.QUOTE_NONE)
    require(tuple(next(reader, ())) == FIELDS, "Unexpected review policy columns")
    records, sources = {}, set()
    previous = 0
    for row in reader:
        require(len(row) == len(FIELDS), "Invalid review policy row")
        position, source, target, primary, skeptic, status, occurrences = row
        require(
            re.fullmatch(r"[1-9][0-9]*", position)
            and previous < int(position) <= 5514
            and re.fullmatch(r"mediadive\.ingredient:[1-9][0-9]*", source)
            and source not in sources
            and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in (target, primary, skeptic))
            and primary != skeptic
            and status in {"SUPPORTED", "WITHHOLD"}
            and re.fullmatch(r"[1-9][0-9]*", occurrences),
            "Invalid or duplicate review policy",
        )
        previous = int(position)
        records[previous] = (source, target, primary, skeptic, status, int(occurrences))
        sources.add(source)
    require(records, "Empty review policy")
    return records


def reviewed_positions(audit):
    """Read the committed review data for the executing KGM revision and bind it to this admission."""
    root = Path(__file__).resolve().parents[1]
    revision = audit.capture_resolution(_head, root)
    raw = audit.capture(_path(root, POLICY), retain=True)
    require(raw == _git(root, "show", revision + ":" + POLICY), "Changed versioned original-position policy")
    return parse_position_policy(raw)


def _coverage(science, manifest, decisions):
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


def _selected(manifest, decisions, policy):
    """Enforce the committed KGM provider policy on the exact positions selected by the native request."""
    for case in decisions:
        record = case["payload"]
        pos = record["source_position"]
        roles = [manifest["inputs"][case[role]["reference"]["path"]] for role in ("primary", "skeptic")]
        require(
            type(pos) is int
            and pos in policy
            and (record["source_id"], case["payload_sha256"], *roles, case["disposition"], len(record["occurrences"]))
            == policy[pos],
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


def load_native_subset(option, registry, audit, validate_scope):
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
    _coverage(science, manifest, decisions)
    validate_scope(science, manifest, decisions)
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
    return science, manifest, decisions


def subset_decisions(option, registry, audit):
    """Select only current KGM provider decisions that match the committed independent review policy."""
    policy = reviewed_positions(audit)

    def validate_scope(science, manifest, decisions):
        """Apply the source-specific scientific authority in addition to full native admission."""
        _selected(manifest, decisions, policy)

    _, manifest, decisions = load_native_subset(option, registry, audit, validate_scope)
    return [(case, manifest, option["manifest_sha256"]) for case in decisions]
