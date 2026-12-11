"""
Prepare, run and independently reread the exact-55f registry rehearsal for #2196.

Inputs: authentic M1 authority directory, pinned MIM archive and reviewed release.
Outputs: isolated native workspace, private logs and a portable archive receipt.
Date: 2026-12-11. No production selection or existing output is overwritten.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
from collections import Counter, defaultdict, deque
from pathlib import Path

CODE = Path(__file__).resolve().parents[2]
PIN = CODE / "docs/reviews/mim-registry-2196/mappings/mim_reviewed_successor.json"
PIN_SHA256 = "dc73a7ae7fdb5af5beb45484034caaab43b5358c6b975c920156ef538a685359"
SOURCE_COMMIT = "55f29309edbf171d7c8c47bb3bb63c5689473a36"
FLOOR = 15 * 1024**3
ARCHIVE_NAME = "mim-reviewed-registry"
PROFILE = "mimprofile:reviewed-registry/v1"
AUTHORITIES = {
    "attributes.yaml": "a8be9078ee33492141b1043989dc6ee05d51b9eaeb7e35d3dda1fef7fd42e07d",
    "biolink-model.yaml": "5837907e1eb579812856579feea5a099665252f2454bd6f950d63fbb00f4c9f0",
    "chebi.db": "081d065c12487e567fac48ab8c5ee87cc533b2ac89e22f47c119be4ee37ff0b7",
    "foodon.json": "55fc1392b6852559295eab62a9ae01948ed3989ab4fc1d98550ca3f35565a9ab",
    "foodon.owl": "1e11fc50283c6498697a7aca9606c9d914f1cda71cc5510e006d949c32df7db0",
    "mesh2026.nt.gz": "6997c24530cfbc698690e3d85ba5436e5ee56708f7f77073cbf8f502f3de7c5e",
    "micro.owl": "ef21dbfab755143a9c390ad274d4e1405f344f6a8dbfbd749de09af0b4b54910",
    "ncit.db": "7d1245d10a80ab29ba02e7eab03b37dd9940cdd18f92855d44c95578584f6eb5",
    "predicate_mapping.yaml": "b532220b1d33f0e51794566fa33a736905b5a41ed1fe38839f9e949cb58c796c",
}
EXTERNAL = {"BTO", "CHEBI", "ENVO", "FOODON", "MICRO", "NCIT", "UBERON", "cas", "mesh"}


def require(condition, message):
    """Refuse a changed input, ambiguous path or incomplete rehearsal."""
    if not condition:
        raise ValueError(message)


def digest(path):
    """Hash original file bytes in bounded chunks."""
    with path.open("rb") as source:
        return stream_digest(source)


def stream_digest(source):
    """Hash a binary stream without loading it into memory."""
    value = hashlib.sha256()
    for block in iter(lambda: source.read(1024 * 1024), b""):
        value.update(block)
    return value.hexdigest()


def canonical(value):
    """Use a stable portable JSON representation for independent fingerprints."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def fingerprint(value):
    """Fingerprint structured portable evidence."""
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def unique_object(pairs):
    """Reject duplicate JSON keys in evidence and selection files."""
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON key: " + key)
        result[key] = value
    return result


def read_json(path):
    """Read a JSON document without accepting duplicate keys."""
    return json.loads(path.read_bytes(), object_pairs_hook=unique_object)


def write_json(path, value):
    """Create durable evidence without replacing an earlier result."""
    with path.open("x", encoding="utf-8") as destination:
        destination.write(json.dumps(value, sort_keys=True, indent=2) + "\n")


def original_path(value, *, exists=True):
    """Require an absolute path without symbolic aliases."""
    path = Path(value).absolute()
    require(path.resolve(strict=exists) == path, "Use an unaliased absolute path: " + str(path))
    return path


def disk_check(path, additional=0):
    """Keep at least fifteen GiB free after an anticipated copy."""
    free = shutil.disk_usage(path).free
    require(free >= FLOOR + additional, "Insufficient output disk space for the 15 GiB floor")
    return free


def run_root(value, *, exists=True):
    """Keep all native output outside the checkout and earlier evidence."""
    path = original_path(value, exists=exists)
    require(not path.is_relative_to(CODE), "The native registry workspace must be outside the checkout")
    require(path != CODE.parent and path.parent.exists(), "Choose a new child directory of an existing parent")
    return path


def check_pin():
    """Select the frozen candidate pin without altering either default pin."""
    require(digest(PIN) == PIN_SHA256, "The frozen exact-55f pin changed")
    pin = read_json(PIN)
    require(pin["source_commit"] == SOURCE_COMMIT and pin["mode"] == "candidate_only", "Wrong MIM candidate")
    return pin


def native_inputs(run):
    """Run the maintained source, record, review and withdrawal validators without building a graph."""
    sys.path.insert(0, str(CODE))
    from kg_microbe.transform_utils.mim_registry.registry import load_registry_release

    importlib.import_module("kg_microbe.utils.graph_schema")
    importlib.import_module("kg_microbe.transform_utils.mim_registry.mim_registry")
    return load_registry_release(run / "raw/mim_registry/selection.json")


def candidate_state():
    """Use the maintained gate to reject hidden index flags, mode drift and tracked changes."""
    from scripts.run_pr_gates import check_candidate

    commit = subprocess.check_output(["/usr/bin/git", "rev-parse", "HEAD"], cwd=CODE).decode().strip()
    check_candidate(CODE, commit)
    suffixes = {".py", ".sh", ".json", ".yaml", ".yml", ".toml", ".lock"}
    untracked = subprocess.check_output(["/usr/bin/git", "ls-files", "--others", "-z"], cwd=CODE)
    require(
        not any(
            Path(name).suffix in suffixes and (name.startswith(("scripts/", "kg_microbe/")) or "/" not in name)
            for name in untracked.decode().split("\0")
        ),
        "Uncommitted consumer code is present",
    )
    return commit


def repository_schema():
    """Bind the native archive's schema fingerprint to the three authenticated checkout copies."""
    from kg_microbe.utils.transform_fingerprint import schema_fingerprint

    for name in ("biolink-model.yaml", "attributes.yaml", "predicate_mapping.yaml"):
        path = original_path(CODE / "data/raw" / name)
        require(digest(path) == AUTHORITIES[name], "Checkout schema differs from reviewed authority: " + name)
    result = schema_fingerprint(CODE)
    require(result is not None, "Missing authenticated repository schema")
    return result


def context():
    """Bind clean tracked consumer files and the actual interpreter/package environment."""
    commit = candidate_state()
    tracked = subprocess.check_output(["/usr/bin/git", "ls-files", "-z"], cwd=CODE).decode().split("\0")
    suffixes = {".py", ".sh", ".json", ".yaml", ".yml", ".toml", ".lock"}
    files = {name: digest(CODE / name) for name in tracked if name and Path(name).suffix in suffixes}
    require(str(Path(__file__).relative_to(CODE)) in files, "Commit this rehearsal helper before running the build")
    distributions = defaultdict(set)
    for item in importlib.metadata.distributions():
        name = item.metadata.get("Name")
        if name:
            distributions[name.casefold().replace("_", "-")].add(item.version)
    result = {
        "commit": commit,
        "native_short_commit": subprocess.check_output(["/usr/bin/git", "rev-parse", "--short", "HEAD"], cwd=CODE)
        .decode()
        .strip(),
        "tree": subprocess.check_output(["/usr/bin/git", "rev-parse", "HEAD^{tree}"], cwd=CODE).decode().strip(),
        "files": files,
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "system": platform.system(),
        "machine": platform.machine(),
        "packages": {key: sorted(value) for key, value in sorted(distributions.items())},
        "repository_schema": repository_schema(),
    }
    result["sha256"] = fingerprint(result)
    return result


def prepare(args):
    """Authenticate and copy native inputs into a new workspace before any graph work."""
    candidate_state()
    importlib.import_module("kg_microbe.transform_utils.mim_registry.registry")
    importlib.import_module("kg_microbe.utils.graph_schema")
    importlib.import_module("kg_microbe.transform_utils.mim_registry.mim_registry")
    authorities = original_path(args.authorities)
    for name in ("biolink-model.yaml", "attributes.yaml", "predicate_mapping.yaml"):
        source = original_path(authorities / name)
        require(digest(source) == AUTHORITIES[name], "Wrong original schema bytes: " + name)
        destination = original_path(CODE / "data/raw" / name, exists=False)
        if not destination.exists():
            disk_check(CODE, source.stat().st_size)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as output, source.open("rb") as input_stream:
                shutil.copyfileobj(input_stream, output)
        require(digest(destination) == AUTHORITIES[name], "Refusing a changed checkout schema: " + name)
    before = context()
    run = run_root(args.run, exists=False)
    require(not run.exists(), "Refusing to reuse a registry workspace")
    archive = original_path(args.archive)
    release = original_path(args.release)
    pin = check_pin()
    copies = [(authorities / name, Path("raw") / name, sha) for name, sha in AUTHORITIES.items()]
    copies.append((archive, Path("inputs/mim-source.tar.gz"), pin["source_archive"]["sha256"]))
    products = {"manifest.json": pin["manifest_sha256"], **pin["files"]}
    copies.extend((release / name, Path("inputs/release") / name, sha) for name, sha in products.items())
    required = 0
    for source, _, sha in copies:
        original_path(source)
        require(source.is_file() and digest(source) == sha, "Wrong native input bytes: " + source.name)
        required += source.stat().st_size
    disk_check(run.parent, required)
    run.mkdir()
    for source, relative, sha in copies:
        destination = run / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        disk_check(run, source.stat().st_size)
        shutil.copyfile(source, destination)
        require(digest(destination) == sha, "Copied input digest mismatch: " + relative.as_posix())
    (run / "raw/mim_registry").mkdir()
    shutil.copyfile(CODE / "config/merge.mim-registry.yaml", run / "merge.yaml")
    write_json(
        run / "raw/mim_registry/selection.json",
        {
            "release_pin": str(PIN),
            "release_pin_sha256": PIN_SHA256,
            "archive": str(run / "inputs/mim-source.tar.gz"),
            "release": str(run / "inputs/release"),
        },
    )
    reviewed, owners, receipt, _ = native_inputs(run)
    require(context() == before, "Consumer changed while preparing native inputs")
    write_json(
        run / "prepared.json",
        {
            "source_commit": SOURCE_COMMIT,
            "pin_sha256": PIN_SHA256,
            "files": {relative.as_posix(): sha for _, relative, sha in copies},
            "merge_sha256": digest(run / "merge.yaml"),
            "selection_sha256": digest(run / "raw/mim_registry/selection.json"),
            "owners": len(owners),
            "supported": len(reviewed.supported_rows),
            "withheld": len(reviewed.withheld_rows),
            "native_receipt_sha256": fingerprint(receipt),
            "consumer": before,
        },
    )
    print("Prepared and validated native registry inputs; no transform was run.")


def verify_prepared(run):
    """Reject changed copied inputs, configuration or selection before native execution."""
    pin = check_pin()
    prepared = read_json(run / "prepared.json")
    expected = {"raw/" + name: sha for name, sha in AUTHORITIES.items()}
    expected["inputs/mim-source.tar.gz"] = pin["source_archive"]["sha256"]
    expected.update(
        {
            "inputs/release/" + name: sha
            for name, sha in {"manifest.json": pin["manifest_sha256"], **pin["files"]}.items()
        }
    )
    require(prepared["files"] == expected, "Prepared input roster differs from fixed reviewed inputs")
    for name, sha in prepared["files"].items():
        require(digest(original_path(run / name)) == sha, "Prepared input changed: " + name)
    require(
        digest(run / "merge.yaml") == prepared["merge_sha256"] == digest(CODE / "config/merge.mim-registry.yaml"),
        "Registry-only merge configuration changed",
    )
    require(
        digest(run / "raw/mim_registry/selection.json") == prepared["selection_sha256"], "Registry selection changed"
    )
    require(
        read_json(run / "raw/mim_registry/selection.json")
        == {
            "release_pin": str(PIN),
            "release_pin_sha256": PIN_SHA256,
            "archive": str(run / "inputs/mim-source.tar.gz"),
            "release": str(run / "inputs/release"),
        },
        "Prepared selection no longer identifies the isolated exact-55f inputs",
    )
    return prepared


def run_native(args):
    """Execute one ordinary registry transform, required finalization and strict archive merge."""
    run = run_root(args.run)
    require(not any((run / name).exists() for name in ("transformed", "merged", "run-start.json")), "Run is not fresh")
    require(platform.python_version() == "3.11.5" and platform.machine() == "arm64", "Use the verified M1 interpreter")
    prepared = verify_prepared(run)
    native_inputs(run)
    before = context()
    require(before == prepared["consumer"], "Consumer changed after preparation; prepare a new workspace")
    disk_check(run)
    write_json(run / "run-start.json", before)
    env = dict(os.environ)
    env.update(
        PYTHONPATH=str(CODE),
        KG_MICROBE_BIOLINK_MODEL=str(run / "raw/biolink-model.yaml"),
        KG_MICROBE_BIOLINK_PREDICATE_MAP=str(run / "raw/predicate_mapping.yaml"),
    )
    commands = (
        (
            "transform",
            [
                "transform",
                "-s",
                "mim_registry",
                "-i",
                str(run / "raw"),
                "-o",
                str(run / "transformed"),
                "--no-show-status",
            ],
        ),
        ("merge", ["merge", "-y", str(run / "merge.yaml")]),
    )
    for label, arguments in commands:
        disk_check(run)
        require(context() == before, "Consumer code or environment changed during native run")
        with (run / (label + ".stdout")).open("xb") as stdout, (run / (label + ".stderr")).open("xb") as stderr:
            subprocess.run(  # noqa: S603 - Fixed native subcommands with authenticated paths; no shell.
                [sys.executable, "-B", "-m", "kg_microbe.run", *arguments],
                cwd=CODE,
                env=env,
                stdout=stdout,
                stderr=stderr,
                check=True,
            )
        if label == "transform":
            for name in ("nodes.tsv", "edges.tsv", "source_finalization.json", "source_fingerprint.json"):
                require(
                    (run / "transformed/mim_registry" / name).stat().st_size > 0, "Missing finalized source: " + name
                )
    require(context() == before, "Consumer changed before native archive readback")
    require((run / "merged" / (ARCHIVE_NAME + ".tar.gz")).stat().st_size > 0, "No final native registry archive")
    readback(args)


def original_ledgers(archive):
    """Independently recover every mint's current registry state from exact native ledger bytes."""
    prefix = "MediaIngredientMech-" + SOURCE_COMMIT + "/data/ids/"
    with tarfile.open(archive) as source:
        contents = {}
        for name in ("mim_id_registry.tsv", "mim_id_lifecycle.tsv"):
            members = [item for item in source.getmembers() if item.name == prefix + name]
            require(len(members) == 1 and members[0].isfile(), "Missing or duplicate identity ledger")
            contents[name] = source.extractfile(members[0]).read().decode()
    states = {}
    for row in csv.DictReader(io.StringIO(contents["mim_id_registry.tsv"]), delimiter="\t", quoting=csv.QUOTE_NONE):
        require(row["mim_id"] not in states, "Repeated native mint")
        states[row["mim_id"]] = (row["status"], row["replaced_by"])
    for row in csv.DictReader(io.StringIO(contents["mim_id_lifecycle.tsv"]), delimiter="\t", quoting=csv.QUOTE_NONE):
        require(row["mim_id"] in states, "Lifecycle event has no native mint")
        states[row["mim_id"]] = (row["status"], row["replaced_by"])
    return states


def expected_evidence(reviewed):
    """Derive every evidence and active edge independently from original release rows and decisions."""
    from scripts.mim_reviewed_release import row_sha256

    rows = defaultdict(deque)
    for status, source in (("SUPPORTED", reviewed.supported_rows), ("WITHHOLD", reviewed.withheld_rows)):
        for row in source:
            rows[status, row_sha256(row)].append(row)
    evidence, active = {}, {}
    for decision in reviewed.disposition_rows:
        matches = rows[decision["disposition"], decision["row_sha256"]]
        require(matches, "Disposition has no original SSSOM row")
        raw = matches.popleft()
        identifier = "MIM.assertion:" + reviewed.manifest_sha256 + "-" + decision["source_position"]
        owner = raw["subject_id"].replace("MIM:", "MIM.ingredient:", 1)
        eligible = decision["disposition"] == "SUPPORTED" and raw["object_id"].split(":", 1)[0] in EXTERNAL
        payload = {"row": raw, "decision": decision, "projection": "active_external" if eligible else "evidence_only"}
        require(identifier not in evidence, "Repeated assertion identity")
        evidence[identifier] = (owner, payload)
        if eligible:
            key = (owner, raw["predicate_id"], raw["object_id"])
            require(key not in active, "Repeated active native mapping")
            active[key] = payload
    require(not any(rows.values()), "Original SSSOM rows lack dispositions")
    return evidence, active


def native_archive_contract(run):
    """Reapply every maintained native graph field and archive contract before independent census."""
    from kg_microbe.transform_utils.mim_registry.mim_registry import RegistryBuild

    RegistryBuild(run / "raw/mim_registry/selection.json").verify_archive(run / "merged")


def verify_archive_provenance(provenance, before, run):
    """Require exact native commit, merge configuration, Python and authenticated schema provenance."""
    commit = provenance.get("commit")
    require(
        isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{7,40}", commit) and commit == before["native_short_commit"],
        "Archive identifies a different consumer",
    )
    require(
        provenance.get("merge_config") == {"name": "merge.yaml", "sha256": digest(run / "merge.yaml")},
        "Archive merge configuration provenance changed",
    )
    require(provenance.get("python") == before["python"], "Archive Python provenance changed")
    require(
        provenance.get("repository_schema") == before["repository_schema"] == repository_schema(),
        "Archive schema provenance changed",
    )


def readback(args):
    """Stream the physical final archive and compare complete identities and scientific payloads."""
    from kg_microbe.utils.graph_schema import canonical_tsv_rows

    run = run_root(args.run)
    verify_prepared(run)
    reviewed, owners, receipt, _ = native_inputs(run)
    before = read_json(run / "run-start.json")
    require(context() == before, "Readback must use the exact recorded consumer code and environment")
    native_archive_contract(run)
    states = original_ledgers(run / "inputs/mim-source.tar.gz")
    require({mid for mid, value in states.items() if value[0] == "active"} == set(owners), "Incomplete native owners")
    rejected = {mid for mid, owner in owners.items() if owner["mapping_status"] == "REJECTED"}
    eligible = set(owners) - rejected
    supported = {row["subject_id"] for row in reviewed.supported_rows}
    withheld_only = {row["subject_id"] for row in reviewed.withheld_rows} - supported
    rowless = set(owners) - supported - withheld_only
    require(supported | withheld_only <= eligible and rejected <= rowless, "Rejected or unknown assertion owner")
    evidence, active = expected_evidence(reviewed)
    expected_nodes = {mid.replace("MIM:", "MIM.ingredient:", 1) for mid in eligible}
    expected_targets = {key[2] for key in active}
    node_seen, edge_seen = set(), set()
    counts = Counter()
    archive = run / "merged" / (ARCHIVE_NAME + ".tar.gz")
    archive_sha = digest(archive)
    with tarfile.open(archive) as source:
        members = {item.name: item for item in source.getmembers()}
        require(
            len(members) == len(source.getmembers()) and all(item.isfile() for item in members.values()),
            "Duplicate or nonregular final archive members",
        )
        manifest = json.loads(source.extractfile(members["manifest.json"]).read(), object_pairs_hook=unique_object)
        require(set(members) == {"manifest.json", *manifest["members"]}, "Unrecorded final archive member")
        provenance = manifest["provenance"]
        verify_archive_provenance(provenance, before, run)
        require(
            provenance["source_finalization"] == {"required": True, "diagnostic_opt_out": False},
            "Final archive bypassed required source finalization",
        )
        native = provenance["mim_registry"]
        require(
            all(native.get(key) == value for key, value in receipt.items()),
            "Final archive native input binding changed",
        )
        require(native["native_owner_eligibility"]["rejected_owners"] == sorted(rejected), "Rejected IDs not retained")
        require(native["native_owner_eligibility"]["ingredient_nodes"] == len(eligible), "Wrong eligible owner count")
        member_digests = {}
        for name, description in manifest["members"].items():
            require(name in members and members[name].size == description["bytes"], "Wrong archive member size")
            actual = stream_digest(source.extractfile(members[name]))
            require(actual == description["sha256"], "Final archive member hash mismatch")
            member_digests[name] = actual
        for is_node, suffix in ((True, "nodes.tsv"), (False, "edges.tsv")):
            name = ARCHIVE_NAME + "_" + suffix
            total = 0
            stream = io.TextIOWrapper(source.extractfile(members[name]), encoding="utf-8", newline="")
            for row in canonical_tsv_rows(stream, path=name, is_node=is_node):
                total += 1
                require(
                    row.get("ingredient_bundle_sha256", "") in ("", reviewed.manifest_sha256), "Wrong release marker"
                )
                if is_node:
                    identifier = row["id"]
                    require(identifier not in node_seen, "Repeated final node")
                    node_seen.add(identifier)
                    require(not any(row.get(key) for key in ("same_as", "xref", "synonym")), "Unreviewed node alias")
                    if identifier in expected_nodes:
                        owner = owners[identifier.replace("MIM.ingredient:", "MIM:", 1)]
                        require(
                            row["ingredient_record_kind"] == "registry_owner" and row["name"] == owner["label"],
                            "Final owner identity or preferred term changed",
                        )
                        require(
                            row.get("ingredient_inventory_categories", "")
                            == "|".join(owner.get("inventory_categories", [])),
                            "Final owner inventory category changed",
                        )
                        require(
                            row.get("ingredient_material_type", "") == owner.get("ingredient_type", ""),
                            "Final owner material type changed",
                        )
                        counts["ingredient_nodes"] += 1
                    elif identifier in evidence:
                        require(
                            row["ingredient_record_kind"] == "mapping_decision" and not row["name"],
                            "Changed evidence node",
                        )
                        counts["evidence_nodes"] += 1
                    else:
                        require(
                            identifier in expected_targets and not row.get("ingredient_record_kind"),
                            "Unexpected external node",
                        )
                        counts["external_nodes"] += 1
                else:
                    key = (row["subject"], row["predicate"], row["object"])
                    require(key not in edge_seen, "Repeated final edge")
                    edge_seen.add(key)
                    payload = json.loads(row["ingredient_assertion_json"], object_pairs_hook=unique_object)
                    if row["subject"] in evidence:
                        owner, expected = evidence[row["subject"]]
                        require(
                            key[1:] == ("biolink:related_to", owner) and row["relation"] == "IAO:0000136",
                            "Evidence no longer references its permanent owner",
                        )
                        require(row["agent_type"] == "automated_agent", "Changed evidence agent")
                        counts["evidence_edges"] += 1
                        counts["evidence_" + expected["decision"]["disposition"].lower()] += 1
                    else:
                        require(key in active and row["relation"] == key[1], "Unreviewed active mapping")
                        expected = active[key]
                        manual = expected["row"].get("mapping_justification") == "semapv:ManualMappingCuration"
                        require(
                            row["agent_type"] == ("manual_agent" if manual else "not_provided"), "Changed mapping agent"
                        )
                        counts["active_external_edges"] += 1
                        counts[key[1]] += 1
                    require(payload == expected, "Original full SSSOM row or scientific disposition changed")
                    require(
                        row["primary_knowledge_source"] == "infores:mediaingredientmech"
                        and row["knowledge_level"] == "knowledge_assertion"
                        and row["ingredient_profile"] == PROFILE,
                        "Changed mapping attribution or profile",
                    )
            require(total == manifest["members"][name]["rows"], "Wrong final archive row count")
            counts["nodes" if is_node else "edges"] = total
    expected_edges = set(active) | {(mid, "biolink:related_to", owner) for mid, (owner, _) in evidence.items()}
    require(
        node_seen == expected_nodes | set(evidence) | expected_targets and edge_seen == expected_edges,
        "Final archive does not contain the exact complete node/edge roster",
    )
    require(
        native["nodes"] == counts["nodes"]
        and native["edges"] == counts["edges"]
        and native["active_external"] == counts["active_external_edges"],
        "Native graph counts disagree with readback",
    )
    require(digest(archive) == archive_sha and context() == before, "Archive or consumer changed during readback")
    partitions = {"supported": supported, "withheld_only": withheld_only, "no_release_row": rowless}
    result = {
        "status": "VERIFIED_REGISTRY_ONLY_CANDIDATE",
        "source_commit": SOURCE_COMMIT,
        "source_archive_sha256": check_pin()["source_archive"]["sha256"],
        "release_manifest_sha256": reviewed.manifest_sha256,
        "consumer": before,
        "archive_sha256": archive_sha,
        "archive_members_sha256": member_digests,
        "native_receipt_sha256": fingerprint(native),
        "counts": dict(counts),
        "registered_identities": len(states),
        "registry_status_counts": dict(Counter(value[0] for value in states.values())),
        "current_owners": len(owners),
        "rejected_owner_ids": sorted(rejected),
        "rejected_owners": len(rejected),
        "owner_partitions": {
            name: {
                "count": len(ids),
                "ids_sha256": fingerprint(sorted(ids)),
                "source_statuses": dict(Counter(owners[mid]["mapping_status"] for mid in ids)),
            }
            for name, ids in partitions.items()
        },
        "authority_sha256": AUTHORITIES,
        "production_authorized": False,
        "organism_or_recipe_products": False,
    }
    write_json(run / "readback.json", result)
    print(
        json.dumps(
            {"status": result["status"], "archive_sha256": archive_sha, "counts": result["counts"]}, sort_keys=True
        )
    )


def main():
    """Run one explicitly chosen rehearsal phase; preparation never starts a build."""
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "run", "readback"):
        subparser = subparsers.add_parser(name)
        subparser.add_argument("--run", required=True)
        if name == "prepare":
            for argument in ("authorities", "archive", "release"):
                subparser.add_argument("--" + argument, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(CODE))
    {"prepare": prepare, "run": run_native, "readback": readback}[args.command](args)


if __name__ == "__main__":
    main()
