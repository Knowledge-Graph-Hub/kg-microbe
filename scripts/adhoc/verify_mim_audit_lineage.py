"""
Check the frozen #2211 and #2214 evidence before any join (#2230, 2027-01-02).

Inputs are the two full reports, the native source audit and finalized transform,
raw snapshots and producer, MIM and CultureMech Git objects. Output is diagnostic JSON on
stdout. Exit 1 for the verified catalog mismatch, 2 for invalid evidence. This
historical comparison has no success path that could authorize a join.
"""

import argparse
import json
import subprocess
from pathlib import Path

from scripts.adhoc import audit_culturemech_gaps as gaps
from scripts.adhoc.audit_culturemech_gaps import check, sha

LEGACY = "a02e4a92a26d6bf615e5033000e4aa3a4648988cb031a86988f6bea9ecf6256e"
GAPS = "cbb719664ac4a707a2e0ec98c3310a6d8c986b1bc35df1e66494d748e3e711da"
SOURCE = "220563a495b275bf436507968672a2b3b62aee59f8bb0a997c7480e25ec337b6"
TABLE = "832dcda804efb66c0a4224b3c359091760e1c0df3f00a0582c33f0b3f538372f"
EXPORT = "48ce6c99e175a3e4dcea0b7040d66631169f7ed0"
PRODUCER = "ab31b0175ee8c56f045ae2371608659f1a215a56"
BUILDER = "79d400df3bd6a16f0aec429aed60e1d90d9736da"
NORMALIZER = "97fc72d50f54bea16be71d52c336d3ba6a603a70"
MATERIALS = "538c5fe7d4059db6df5108b04fbc1b3576ec0ff1"
HISTORICAL = "ca1406d9fa8752c66dfad50dc5f70459d3e235b7"
OLD_TREE = "93569747e918d010e3ef0a9d07fad4480d2274cf"
OLD_CATALOG = "271b96e3708a8b9eb0a227f3c2d106d3f7e3d6fd16565d51ddf0d8bb2975ef68"
ROLES = {"media_detailed.json": "mediadive_media_detailed", "solutions.json": "mediadive_solutions"}


def verified(path, expected):
    """Read, check and use the same bytes. Never follow a locator from a report."""
    data = path.read_bytes()
    check(sha(data) == expected, f"Unexpected digest for {path.name}")
    return data


def reports(args):
    """Authenticate both full receipts and the physical outputs they describe."""
    legacy = json.loads(verified(args.legacy / "summary.json", LEGACY))
    receipt = json.loads(verified(args.receipt, GAPS))
    for name in ("keys.tsv", "observations.jsonl"):
        verified(args.legacy / name, legacy["output_sha256"][name])
    report = json.loads(verified(args.gaps, receipt["sha256"]))
    check(legacy["pilot"] is None and receipt["pilot"] is False, "Pilot evidence")
    check(
        {k: v for k, v in report.items() if k != "rows"} == {k: v for k, v in receipt.items() if k != "sha256"},
        "Gap metadata mismatch",
    )
    for name, digest in gaps.API.items():
        check(receipt["cm"][name] == digest, "Capture mismatch")
        verified(args.capture / name, digest)
    return legacy["input_sha256"], receipt


def transform(args, inputs, receipt):
    """Check upstream, recipe, finalizer and downstream hashes for this edge member."""
    source = json.loads(verified(args.source, SOURCE))
    check(
        source["archive_input_participation"] == "finalized_source_only" and source["production_ready"] is False,
        "Unexpected audit scope",
    )
    final = json.loads(verified(args.transformed / "source_finalization.json", source["source_finalization_sha256"]))
    verified(args.transformed / "source_fingerprint.json", source["source_fingerprint_sha256"])
    check(
        final["source"] == "mediadive" and final["producer_code"]["fingerprint"] == source["kgm_producer_fingerprint"],
        "Producer mismatch",
    )
    check(final["members"] == source["source_members"], "Member manifest mismatch")
    for name in ("nodes.tsv", "edges.tsv"):
        member = final["members"][name]
        check(len(verified(args.transformed / name, member["sha256"])) == member["bytes"], "Member size mismatch")
    edge = final["members"]["edges.tsv"]["sha256"]
    check(edge == inputs["mediadive"], "Unrelated edge generation")
    native = final["producer_native_inputs"]
    for name, role in ROLES.items():
        digest = receipt["kgm"][name]
        check(digest == gaps.RAW[name] == source["original_input_sha256"][role], f"Generation mismatch for {role}")
        verified(args.generation / name, digest)
        for section in (native["inputs"], native["recipe_identity"]["inputs"], final["consumed_inputs"]):
            check(section[role]["sha256"] == digest, f"Transform input mismatch for {role}")
    return edge


def git(repo, *args):
    """Use only pinned object names and ignore local replacement refs."""
    return subprocess.check_output(["git", "--no-replace-objects", "-C", str(repo), *args])  # noqa: S603, S607


def require_object(repo, revision, path, expected, kind):
    """Check the exact path binding and the object itself, including its type."""
    oid = git(repo, "rev-parse", revision + ":" + path).decode().strip()
    check(oid == expected, f"Unexpected object for {path}")
    check(git(repo, "cat-file", "-t", oid).decode().strip() == kind, f"Unexpected type for {path}")


def catalogs(args, inputs, receipt):
    """Bind the historical table to the published export and compare the two snapshots."""
    check(inputs["historical_review"] == TABLE, "Unexpected review table")
    verified(args.table, TABLE)
    exported = git(args.mim, "cat-file", "blob", EXPORT + ":UNIFIED_INGREDIENT_MAPPING.tsv")
    check(sha(exported) == TABLE, "MIM export mismatch")
    note = git(args.mim, "cat-file", "commit", EXPORT)
    check(PRODUCER[:10].encode() in note and HISTORICAL[:10].encode() in note, "Missing build record")
    require_object(args.producer, PRODUCER, "scripts/build_unified_ingredient_mapping.py", BUILDER, "blob")
    require_object(args.producer, PRODUCER, "plugins/ingredient_name_normalizer.py", NORMALIZER, "blob")
    require_object(args.mim, EXPORT, "data/ingredients", MATERIALS, "tree")
    old = git(args.culturemech, "cat-file", "blob", HISTORICAL + ":" + gaps.CATALOG_PATH)
    check(sha(old) == OLD_CATALOG, "Unexpected historical catalog")
    require_object(args.culturemech, HISTORICAL, gaps.NORMALIZED_PATH, OLD_TREE, "tree")
    gaps.catalog(args.culturemech)
    actual = (receipt["culturemech_commit"], receipt["catalog"], receipt["tree"])
    check(actual == (gaps.COMMIT, gaps.CATALOG_HASH, gaps.TREE), "Unexpected gap catalog")
    check(
        all(a != b for a, b in zip(actual, (HISTORICAL, OLD_CATALOG, OLD_TREE), strict=True)),
        "Reassess catalog evidence",
    )


def diagnose(args):
    """Emit scoped evidence only after checking every dependency."""
    inputs, receipt = reports(args)
    edge = transform(args, inputs, receipt)
    catalogs(args, inputs, receipt)
    return dict(
        outcome="blocked_catalog_mismatch",
        mediadive_edge_sha256=edge,
        mediadive_raw_sha256=receipt["kgm"],
        source_audit_sha256=SOURCE,
        legacy_summary_sha256=LEGACY,
        gap_receipt_sha256=GAPS,
        historical_table_sha256=TABLE,
        historical_export=EXPORT,
        historical_producer=PRODUCER,
        historical_materials_tree=MATERIALS,
        historical_culturemech=HISTORICAL,
        gap_culturemech=receipt["culturemech_commit"],
        cross_audit_lineage_verified=False,
        assignment_authorized=False,
        production_ready=False,
    )


def main():
    """Reject mismatches and missing evidence with distinct exit codes."""
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in (
        "legacy",
        "gaps",
        "receipt",
        "source",
        "transformed",
        "generation",
        "capture",
        "table",
        "mim",
        "producer",
        "culturemech",
    ):
        parser.add_argument("--" + flag, required=True, type=Path)
    try:
        result = diagnose(parser.parse_args())
    except (ValueError, OSError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
