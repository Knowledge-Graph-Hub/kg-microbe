"""Build an isolated, conservative KGM candidate from a pinned MIM release."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tarfile
from pathlib import Path, PurePosixPath

from scripts import mim_successor_release as successor

PIN_FILE = Path("mappings/mim_reviewed_release.json")
SUCCESSOR_PIN_FILE = Path("mappings/mim_reviewed_successor.json")
UPSTREAM = "https://github.com/CultureBotAI/MediaIngredientMech"
SOURCE_SSSOM = "mappings/ingredient_mappings.sssom.tsv"
SOURCE_REVIEW = "reports/sssom_completion_20260921/review.json"
STABLE_REVIEW = "reports/stable_ids_1265_20261108/mapping-review.json"
STABLE_RECIPE = "reviewed_sssom_stable_ids_withdrawals_v1"
WITHDRAWAL_POLICY = "conf/sssom-release-withdrawals.json"
SOURCE_WORKFLOW = ".github/workflows/qc-reviewed-sssom.yaml"
PRODUCT_FILES = {"ingredient_mappings.sssom.tsv", "withheld_mappings.sssom.tsv", "mapping-dispositions.tsv"}
# Reviewed repository metadata only. These entries are recorded, never followed
# or extracted; every consumed provenance member must remain a regular file.
METADATA_SYMLINKS = {
    ".agents/skills": ("../.claude/skills", ".claude/skills", "directory"),
    "CLAUDE.md": ("AGENTS.md", "AGENTS.md", "file"),
}
ONTOLOGY_INPUTS = (
    "transformed/ontologies/chebi_nodes.tsv",
    "transformed/ontologies/envo_nodes.tsv",
    "transformed/ontologies/foodon_nodes.tsv",
    "transformed/ontologies/uberon_nodes.tsv",
    "transformed/ontologies_stubs/ncit_nodes.tsv",
    "transformed/ontologies_stubs/mesh_nodes.tsv",
    "transformed/ontologies_stubs/micro_nodes.tsv",
    "transformed/ontologies_stubs/bto_nodes.tsv",
    "transformed/ontologies_stubs/po_nodes.tsv",
)
REPO_INPUTS = (
    ("metabolite_json", "kg_microbe/transform_utils/bacdive/metabolite_mapping.json"),
    ("manual_annotations", "kg_microbe/transform_utils/madin_etal/chebi_manual_annotation.tsv"),
    ("metatraits_chemical_mappings", "mappings/canonical/chemical_mappings.tsv"),
)


def _unique_object(pairs):
    """Reject duplicate JSON metadata instead of silently replacing a pin."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate reviewed MIM metadata key: {key}")
        result[key] = value
    return result


def _fields(value, required, label):
    """Reject omitted, unknown or wrongly typed contract objects."""
    if not isinstance(value, dict) or set(value) != required:
        raise ValueError(f"Invalid reviewed MIM {label} fields")


def _digest(value, label):
    """Require canonical non-floating SHA-256 metadata."""
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError(f"Invalid {label} in reviewed MIM pin")


def _hash_stream(stream):
    """Hash bounded chunks without reading the complete source archive into memory."""
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _file_hash(path):
    """Fingerprint only a regular, nonsymlink input."""
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or unsafe provenance input: {path}")
    with path.open("rb") as stream:
        return _hash_stream(stream)


def load_release_pin(repo_root: Path, pin_file: Path = PIN_FILE) -> dict:
    """Require a strict tagged-release or immutable-export pin, never publication authority."""
    if pin_file not in (PIN_FILE, SUCCESSOR_PIN_FILE):
        raise ValueError("Unknown reviewed MIM release pin path")
    pin = json.loads((repo_root / pin_file).read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    if not isinstance(pin, dict) or type(pin.get("schema_version")) is not int:
        raise ValueError("Invalid reviewed MIM release pin schema_version")
    version = pin["schema_version"]
    common = {"schema_version", "source_commit", "manifest_sha256", "mode"}
    if version == 1:
        required = common | {"release_tag", "release_url"}
    elif version == 2:
        required = common | {"origin", "source_archive", "export_recipe", "validation_run_url", "files"}
    else:
        raise ValueError("Unsupported reviewed MIM release pin schema_version")
    _fields(pin, required, "release pin")
    if pin["mode"] != "candidate_only":
        raise ValueError("Reviewed MIM release pin must use mode=candidate_only")
    for field, length in (("manifest_sha256", 64), ("source_commit", 40)):
        if not isinstance(pin[field], str) or re.fullmatch(rf"[0-9a-f]{{{length}}}", pin[field]) is None:
            raise ValueError(f"Invalid {field} in reviewed MIM release pin")
    if version == 1:
        tag = pin["release_tag"]
        if not isinstance(tag, str) or re.fullmatch(r"mim-sssom-\d{4}-\d{2}-\d{2}", tag) is None:
            raise ValueError("Invalid reviewed MIM release tag")
        if pin["release_url"] != f"{UPSTREAM}/releases/tag/{tag}":
            raise ValueError("Reviewed MIM release URL must identify the pinned upstream release")
        return pin
    if pin["origin"] != "immutable_commit_export":
        raise ValueError("Unsupported reviewed MIM export origin")
    _fields(pin["source_archive"], {"url", "sha256"}, "source archive")
    expected_url = "https://codeload.github.com/CultureBotAI/MediaIngredientMech/tar.gz/" + pin["source_commit"]
    if pin["source_archive"]["url"] != expected_url:
        raise ValueError("Source archive URL must identify the exact pinned upstream commit")
    _digest(pin["source_archive"]["sha256"], "source archive SHA-256")
    recipe = pin["export_recipe"]
    _fields(recipe, {"id", "python_version", "lock_sha256", "workflow_sha256"}, "export recipe")
    if recipe["id"] not in ("reviewed_sssom_v1", STABLE_RECIPE, successor.RECIPE) or recipe["python_version"] != "3.13":
        raise ValueError("Unsupported immutable export recipe or Python version")
    for field in ("lock_sha256", "workflow_sha256"):
        _digest(recipe[field], field)
    run_url = pin["validation_run_url"]
    if (
        not isinstance(run_url, str)
        or re.fullmatch(re.escape(UPSTREAM) + r"/actions/runs/[1-9][0-9]*", run_url) is None
    ):
        raise ValueError("Invalid immutable export validation run URL")
    _fields(pin["files"], PRODUCT_FILES, "product")
    for name, digest in pin["files"].items():
        _digest(digest, name)
    return pin


def _verify_stable_withdrawals(manifest, documents, dispositions):
    """Match every archived withdrawal to its exact emitted decision and original evidence."""
    declared = manifest["withdrawals"]
    policy = json.loads(documents[WITHDRAWAL_POLICY], object_pairs_hook=_unique_object)
    _fields(policy, {"kind", "review", "review_sha256", "source_sha256", "entries"}, "withdrawal policy")
    if (policy["kind"], policy["review"], policy["review_sha256"], policy["source_sha256"]) != (
        declared["kind"],
        STABLE_REVIEW,
        manifest["review_sha256"],
        manifest["source_sha256"],
    ) or declared.get("scientific_approval_added") is not False:
        raise ValueError("Withdrawal policy disagrees with the selected science")
    decisions = {row["source_position"]: row for row in dispositions}
    if len(decisions) != len(dispositions) or not isinstance(policy["entries"], list) or not policy["entries"]:
        raise ValueError("Invalid withdrawal decision inventory")
    proofs = {name: json.loads(documents[name], object_pairs_hook=_unique_object) for name in declared["evidence"]}
    evidence_pins, positions = {}, set()
    for entry in policy["entries"]:
        _fields(
            entry,
            {
                "source_position",
                "owner_record",
                "owner_record_sha256",
                "row_sha256",
                "from",
                "to",
                "reason",
                "evidence",
            },
            "withdrawal entry",
        )
        position, ref = entry["source_position"], entry["evidence"]
        _fields(ref, {"path", "sha256", "key"}, "withdrawal evidence")
        if (
            type(position) is not int
            or position < 1
            or position in positions
            or ref["key"] != str(position)
            or (entry["from"], entry["to"]) != ("SUPPORTED", "WITHHOLD")
            or not isinstance(entry["reason"], str)
            or not entry["reason"].strip()
            or declared["evidence"].get(ref["path"]) != ref["sha256"]
            or ref["path"] not in proofs
        ):
            raise ValueError("Invalid archived withdrawal decision or evidence pointer")
        positions.add(position)
        evidence_pins[ref["path"]] = ref["sha256"]
        proof = proofs[ref["path"]].get("entries", {}).get(str(position), {})
        decision = decisions.get(str(position), {})
        shared = ("owner_record", "owner_record_sha256", "row_sha256")
        if (
            any(decision.get(k) != entry[k] or proof.get(k) != entry[k] for k in shared)
            or (
                decision.get("disposition"),
                decision.get("review_reason"),
                decision.get("review_evidence"),
                decision.get("evidence_key"),
            )
            != ("WITHHOLD", entry["reason"], ref["path"], ref["key"])
            or (proof.get("source_position"), proof.get("reason"), proof.get("disposition"))
            != (position, entry["reason"], "WITHHOLD")
        ):
            raise ValueError(f"Emitted decision or archived evidence conflicts with withdrawal at {position}")
    if declared.get("positions") != sorted(positions) or evidence_pins != declared["evidence"]:
        raise ValueError("Emitted withdrawal positions or evidence inventory differ from source policy")
    return sorted(positions)


def validate_immutable_export(
    pin: dict, source_archive: Path, release_directory: Path, *, owner_documents=None
) -> dict:
    """Bind the export to archived source/review/locked workflow bytes without extraction or execution."""
    if source_archive is None:
        raise ValueError("Immutable commit exports require --source-archive")
    source_archive, release_directory = Path(source_archive), Path(release_directory)
    if release_directory.is_symlink() or not release_directory.is_dir():
        raise ValueError("Missing or unsafe reviewed MIM release directory")
    if _file_hash(source_archive) != pin["source_archive"]["sha256"]:
        raise ValueError("Source archive SHA-256 does not match the immutable export pin")
    manifest_path = release_directory / "manifest.json"
    if _file_hash(manifest_path) != pin["manifest_sha256"]:
        raise ValueError("Export manifest SHA-256 does not match the pin")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    if not isinstance(manifest, dict) or manifest.get("source_sssom") != SOURCE_SSSOM:
        raise ValueError("Immutable export manifest names an unsupported source SSSOM")
    if manifest.get("files") != pin["files"]:
        raise ValueError("Export product hashes do not match the immutable pin")
    for name, digest in pin["files"].items():
        if _file_hash(release_directory / name) != digest:
            raise ValueError(f"Export product SHA-256 mismatch: {name}")
    recipe = pin["export_recipe"]["id"]
    current = recipe == successor.RECIPE
    stable = recipe == STABLE_RECIPE or current
    expected = {
        SOURCE_SSSOM: manifest.get("source_sha256"),
        (successor.MAPPING if current else STABLE_REVIEW if stable else SOURCE_REVIEW): manifest.get("review_sha256"),
        "uv.lock": pin["export_recipe"]["lock_sha256"],
        SOURCE_WORKFLOW: pin["export_recipe"]["workflow_sha256"],
    }
    owners = {}
    dispositions = ()
    science_paths = set()
    if stable:
        from scripts.mim_reviewed_release import DISPOSITIONS_FILE, _table, stable_broader_owners

        content = (release_directory / DISPOSITIONS_FILE).read_bytes()
        if hashlib.sha256(content).hexdigest() != pin["files"][DISPOSITIONS_FILE]:
            raise ValueError("Immutable disposition bytes changed")
        _, dispositions = _table(content.decode("utf-8"), DISPOSITIONS_FILE)
        owners = dict(stable_broader_owners(dispositions).values())
        expected.update(owners)
        policy = manifest.get("withdrawals", {})
        if (
            policy.get("kind") != "mim-projected-sssom-withdrawals/v1"
            or policy.get("manifest") != WITHDRAWAL_POLICY
            or not isinstance(policy.get("evidence"), dict)
            or not policy["evidence"]
        ):
            raise ValueError("Missing stable MIM withdrawal authority")
        expected[policy["manifest"]] = policy.get("manifest_sha256")
        for name, checksum in policy["evidence"].items():
            if not re.fullmatch(r"reports/sssom_release_[0-9]{8}/[A-Za-z0-9_-]+\.json", name):
                raise ValueError("Invalid withdrawal evidence path")
            expected[name] = checksum
        science_paths = {WITHDRAWAL_POLICY, *policy["evidence"]}
    if current:
        selected = successor.archived_selection(manifest)
        expected.update(selected)
        expected[STABLE_REVIEW] = successor.DECEMBER_REVIEW
        science_paths.update({*selected, SOURCE_SSSOM})
    elif "successor_selection" in manifest:
        raise ValueError("Successor manifest requires the paired successor recipe")
    for name, digest in expected.items():
        _digest(digest, name)
    root = "MediaIngredientMech-" + pin["source_commit"]
    captured, archive_digests = {}, {}
    seen, observed, member_types, ignored_links = set(), {}, {}, []
    with tarfile.open(source_archive, "r:gz") as archive:
        for member in archive:
            path = PurePosixPath(member.name)
            if (
                not path.parts
                or path.parts[0] != root
                or path.is_absolute()
                or ".." in path.parts
                or "\\" in member.name
                or path.as_posix() != member.name.rstrip("/")
                or (member.name.endswith("/") and not member.isdir())
                or any(ord(character) < 32 for character in member.name)
                or str(path) in seen
            ):
                raise ValueError(f"Unsafe, duplicate or wrong-commit source archive member: {member.name}")
            seen.add(str(path))
            relative = str(PurePosixPath(*path.parts[1:]))
            if member.issym() and relative in METADATA_SYMLINKS:
                target, resolved, _ = METADATA_SYMLINKS[relative]
                if member.linkname != target or member.size != 0:
                    raise ValueError(f"Unsafe metadata symlink in source archive: {relative}")
                member_types[relative] = "symlink"
                ignored_links.append({"path": relative, "target": target, "resolved_target": resolved})
            elif member.isfile() or member.isdir():
                member_types[relative] = "file" if member.isfile() else "directory"
            else:
                raise ValueError(f"Unsafe source archive member type: {relative}")
            if relative in expected:
                if not member.isfile():
                    raise ValueError(f"Source provenance member is not a regular file: {relative}")
                with archive.extractfile(member) as stream:
                    if relative in owners or relative in science_paths:
                        raw = stream.read()
                        observed[relative] = hashlib.sha256(raw).hexdigest()
                        captured[relative] = raw
                    else:
                        observed[relative] = _hash_stream(stream)
            elif current and member.isfile():
                # Both archived reviews identify dependencies that may precede them in the tar stream.
                with archive.extractfile(member) as stream:
                    archive_digests[relative] = _hash_stream(stream)
    # Check after the complete inventory so a linked/file ancestor cannot hide
    # behind archive ordering. No archive member is ever materialized.
    for relative in member_types:
        if any(member_types.get(str(parent), "directory") != "directory" for parent in PurePosixPath(relative).parents):
            raise ValueError(f"Unsafe non-directory ancestor in source archive: {relative}")
    for link in ignored_links:
        _, target, kind = METADATA_SYMLINKS[link["path"]]
        if member_types.get(target) != kind:
            raise ValueError(f"Unsafe or missing metadata symlink target: {link['path']}")
    if observed != expected:
        raise ValueError("Archived source/review/locked workflow disagrees with the export provenance")
    if (
        _file_hash(source_archive) != pin["source_archive"]["sha256"]
        or _file_hash(manifest_path) != pin["manifest_sha256"]
    ):
        raise ValueError("Immutable export inputs changed during provenance verification")
    result = {"archive_members_sha256": observed, "verification": "verified_archived_source_and_manifest_binding"}
    if current:
        archive_digests.update(observed)
        historical = successor.verify_selection(manifest, captured, archive_digests, dispositions)
        previous = {**manifest, "source_sha256": successor.DECEMBER_SOURCE, "review_sha256": successor.DECEMBER_REVIEW}
        result["verified_withdrawal_positions"] = _verify_stable_withdrawals(previous, captured, historical)
        result["successor_selection"] = manifest["successor_selection"]
    elif stable:
        result["verified_withdrawal_positions"] = _verify_stable_withdrawals(manifest, captured, dispositions)
    if ignored_links:
        result["ignored_metadata_symlinks"] = sorted(ignored_links, key=lambda link: link["path"])
    if owner_documents is not None:
        owner_documents.update({path: captured[path] for path in owners})
    return result


def build_candidate(
    *,
    repo_root: Path,
    data_root: Path,
    release_directory: Path,
    output_directory: Path,
    source_archive: Path | None = None,
    pin_file: Path = PIN_FILE,
):
    """Select explicit current evidence; never sync floating sibling exports."""
    from scripts.mim_conservative_refresh import IndependentSource, build_conservative_candidate

    pin_path = repo_root / pin_file
    pin_digest = _file_hash(pin_path)
    pin = load_release_pin(repo_root, pin_file)
    if _file_hash(pin_path) != pin_digest:
        raise ValueError("Reviewed MIM pin changed while being read")
    provenance_inputs = {pin_path.resolve(): pin_digest, Path(__file__).resolve(): _file_hash(Path(__file__).resolve())}
    provenance = {"pin": pin}
    owner_documents = {}
    if pin["schema_version"] == 2:
        verifier = None
        if pin["export_recipe"]["id"] == successor.RECIPE:
            verifier = Path(successor.__file__).resolve()
            provenance_inputs[verifier] = _file_hash(verifier)
        capture = (
            {"owner_documents": owner_documents}
            if pin["export_recipe"]["id"] in (STABLE_RECIPE, successor.RECIPE)
            else {}
        )
        provenance.update(validate_immutable_export(pin, source_archive, release_directory, **capture))
        if verifier is not None and _file_hash(verifier) != provenance_inputs[verifier]:
            raise ValueError("Successor verifier changed while authenticating the release")
        provenance_inputs[Path(source_archive).resolve()] = pin["source_archive"]["sha256"]
    elif source_archive is not None:
        raise ValueError("--source-archive is only valid for an immutable commit export pin")
    sources = tuple(IndependentSource(kind, repo_root / path) for kind, path in REPO_INPUTS)
    return build_conservative_candidate(
        baseline=repo_root / "mappings/kgmicrobe_unified_entity_mappings.sssom.tsv.gz",
        release_directory=release_directory,
        expected_manifest_sha256=pin["manifest_sha256"],
        ontology_paths=tuple(data_root / path for path in ONTOLOGY_INPUTS),
        independent_sources=sources,
        output_directory=output_directory,
        provenance_inputs=provenance_inputs,
        upstream_provenance=provenance,
        owner_documents=owner_documents,
    )


def main(argv=None) -> None:
    """Build a new candidate directory without changing production mappings."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-directory", type=Path, required=True, help="Downloaded complete pinned MIM bundle.")
    parser.add_argument(
        "--release-pin",
        type=Path,
        choices=(PIN_FILE, SUCCESSOR_PIN_FILE),
        default=PIN_FILE,
        help="Select the checked-in immutable release pin.",
    )
    parser.add_argument("--output-directory", type=Path, required=True, help="New directory; must not already exist.")
    parser.add_argument(
        "--source-archive", type=Path, help="Pinned immutable source tar.gz; required for schema-v2 pins."
    )
    parser.add_argument(
        "--data-root", type=Path, help="Current raw/transformed evidence root; defaults to this repo's data/."
    )
    args = parser.parse_args(argv)
    repo_root = Path(__file__).resolve().parents[1]
    build_candidate(
        repo_root=repo_root,
        data_root=args.data_root or repo_root / "data",
        release_directory=args.release_directory,
        output_directory=args.output_directory,
        source_archive=args.source_archive,
        pin_file=args.release_pin,
    )
    print(f"Candidate built in {args.output_directory}. Production mappings are unchanged; review report.json first.")


if __name__ == "__main__":
    main()
