"""Repack the two authenticated #2092 source archives with the native KG writer. KG #2091, 2026-12-09."""

import argparse
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from kg_microbe.merge_utils.artifact_manifest import MANIFEST_MEMBER, file_identity, write_graph_archive

ORIGINALS = (
    "9c92c71087ec9739813f12e0fc68c22c4e043f63b5b874cd4f337fcdc3b1557b",
    "b9105b83bfb2e8c27d8ef4a2a20188db6ba97bce56fc542023548376fc78f148",
)
MANIFEST = "c8f112b7e8659f8a5370658d43810d2e8d5c89bf13d347621a2913ab1e10f875"
EPOCH = 1796835719  # git show -s --format=%ct 1cd708253d877b17edda21cbf4f97274022db9ee
CANARY = "mediadive_source_mim_material_input_manifest.json"


def digest(raw):
    """Hash the exact input or output bytes consumed."""
    return hashlib.sha256(raw).hexdigest()


def require(value, reason):
    """Refuse changed or unexpected scientific input and archive results."""
    if not value:
        raise ValueError(reason)


def stable_tar_metadata(member):
    """Compare every tar field other than time and its derived header checksum."""
    result = member.get_info()
    del result["mtime"], result["chksum"]
    result["pax_headers"] = {key: value for key, value in member.pax_headers.items() if key != "mtime"}
    return result


def assess(args):
    """Control physical source bytes, vary the staging environment and reread both new archives."""
    require(os.environ.get("SOURCE_DATE_EPOCH") == str(EPOCH), "Select the original producer Git timestamp")
    original, repeat = (path.read_bytes() for path in args.archives)
    require((digest(original), digest(repeat)) == ORIGINALS, "changed original physical archives")
    require(
        original[:4] == repeat[:4] == bytes.fromhex("1f8b0808") and original[8:10] == repeat[8:10],
        "unexpected physical gzip flags",
    )
    require(
        original[4:8] != repeat[4:8] and original[10 : original.index(0, 10)] != repeat[10 : repeat.index(0, 10)],
        "original modification time or atomic staging basename did not differ",
    )
    with (
        tarfile.open(fileobj=io.BytesIO(original)) as left,
        tarfile.open(fileobj=io.BytesIO(repeat)) as right,
        tempfile.TemporaryDirectory(dir=args.scratch) as directory,
    ):
        stage = Path(directory)
        require(
            left.getnames() == right.getnames() and len(set(left.getnames())) == len(left.getnames()),
            "different original roster or duplicate member",
        )
        manifest = left.extractfile(MANIFEST_MEMBER).read()
        require(
            manifest == right.extractfile(MANIFEST_MEMBER).read() and digest(manifest) == MANIFEST,
            "changed source manifest",
        )
        content = json.loads(manifest)
        expected = content["members"]
        require(set(left.getnames()) == set(expected) | {MANIFEST_MEMBER}, "invalid native roster")
        names = [CANARY] if args.canary else list(expected)
        changed_times = 0
        for name in [*names, MANIFEST_MEMBER]:
            before, after = left.getmember(name), right.getmember(name)
            require(before.isfile() and after.isfile() and name == Path(name).name, "unexpected physical member")
            require(stable_tar_metadata(before) == stable_tar_metadata(after), "non-time tar metadata changed")
            changed_times += before.mtime != after.mtime
            if name != MANIFEST_MEMBER:
                raw = left.extractfile(before).read()
                require(
                    raw == right.extractfile(after).read() and digest(raw) == expected[name]["sha256"],
                    "original member differs from its paired archive or manifest",
                )
                (stage / name).write_bytes(raw)
        require(changed_times > 0, "original tar member timestamps are identical")
        paths = [stage / name for name in names]
        outputs = []
        for run, files in enumerate((paths, reversed(paths))):
            out = stage / f"run-{run}.tar.gz"
            for path in paths:
                os.utime(path, (EPOCH + run * 1000, EPOCH + run * 1000))
                path.chmod(0o600 if run else 0o644)
            selected = {name: expected[name] for name in names}
            with redirect_stdout(sys.stderr):
                write_graph_archive(out, files, content["provenance"], expected_members=selected)
            with tarfile.open(out, "r:gz") as tar:
                output_manifest = tar.extractfile(MANIFEST_MEMBER).read()
                require(json.loads(output_manifest) == {**content, "members": selected}, "changed output manifest")
                require(args.canary or output_manifest == manifest, "complete native manifest bytes changed")
                require(tar.getnames() == [*sorted(names), MANIFEST_MEMBER], "unexpected archive contents")
                for name in names:
                    require(digest(tar.extractfile(name).read()) == expected[name]["sha256"], "output bytes changed")
            outputs.append(file_identity(out)["sha256"])
        require(outputs[0] == outputs[1], "new physical gzip bytes differ")
        if args.keep is not None:
            os.link(out, args.keep)
            require(file_identity(args.keep)["sha256"] == outputs[1], "persisted private output changed")
    return {
        "scope": "single_manifest_member" if args.canary else "complete_finalized_mediadive_source_only",
        "epoch": EPOCH,
        "source_gzip_sha256": ORIGINALS,
        "source_manifest_sha256": MANIFEST,
        "original_tar_members_with_different_mtimes": changed_times,
        "original_gzip_mtimes_and_staging_names_differ": True,
        "member_count": len(names),
        "verified_archive_sha256": outputs,
        "verified_manifest_sha256": digest(output_manifest),
    }


def main():
    """Print the aggregate receipt for a real one-member canary or both complete pinned source archives."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs=2, type=Path)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--keep", type=Path, help="retain the verified archive at a fresh path on the scratch volume")
    parser.add_argument("--canary", action="store_true")
    print(json.dumps(assess(parser.parse_args()), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
