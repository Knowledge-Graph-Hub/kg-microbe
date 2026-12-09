"""
Audit KG-Microbe-local MediaDive endpoints against exact original data and MIM (#1985, 2026-12-09).

Inputs are pinned build/review artifacts and the current MIM Git commit. The
private output contains identifier-level review leads only. A supported local
target mapping, a historical migration, and a provider decision are separate.
"""

import argparse
import csv
import hashlib
import io
import json
import subprocess
import tarfile
import tempfile
import unicodedata
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import yaml

MIM = "783620bbf7b891aca8e849891b40f255c98f6e98"
PINS = {
    "endpoints": "dd783eee8f15c44d41b362c040dd967f66f6ec531d89cb688208a8174eb67005",
    "registry": "dea8f8194570609e60b740f13a3b53ab10b4da68b0423e918c58833eacbfcedc",
    "dispositions": "0f6c2307610609902551d9c1982c8eae592819b44e50c5801728fc36b85a5b61",
    "migration": "176456535a350e72617d5223ce05d6f3338a19844f5269d49d364cc696b90ca9",
    "catalogue": "2ca4c18937c5b9fc51d0a1651ed85ed75337a4776147e2e8f5f33d85893b3cbb",
    "solutions": "5b136571fa52fb2a698069d6ce7117717bb6eb4c572fa3b9a6af167e7d054e63",
    "ordinary_edges": "1f25f30e48eb47f1dc724f2ab90c8b79f89cbadd89bcd76bcf7f16db2a19cf58",
    "source_package": "4367471a8e69ef0a182725738c8f1183647f518c5bcbc4eb57d501d0cb1638d3",
    "material_status": "762a3c63e0ae63340265da0c0736b14caf10ef8750a1f73c9b9bb2345ede30f4",
}


def require(condition, message):
    """Stop when a pinned source or completeness requirement fails."""
    if not condition:
        raise ValueError(message)


def table(raw, literal=False):
    """Read a hashed tabular member with its declared quoting dialect."""
    return csv.DictReader(
        io.StringIO(raw.decode("utf-8"), newline=""),
        delimiter="\t",
        quoting=csv.QUOTE_NONE if literal else csv.QUOTE_MINIMAL,
    )


def digest(raw):
    """Return the SHA-256 digest of the exact source bytes."""
    return hashlib.sha256(raw).hexdigest()


def normalized(label):
    """Preserve punctuation and chemical form when comparing preferred names."""
    return " ".join(unicodedata.normalize("NFC", label).casefold().split())


def owner_agreement(exact, primary, preferred, authority):
    """Check each line of corroboration against the nominated supported exact owner IDs."""
    nominated = set(exact)
    return {
        "exact_owner_is_sole_primary": len(nominated) == 1 and nominated == set(primary),
        "exact_owner_is_sole_preferred_name": len(nominated) == 1 and nominated == set(preferred),
        "catalogue_exact_supported_owner_overlap": sorted(nominated & authority["SUPPORTED"]),
        "catalogue_exact_held_owner_overlap": sorted(nominated & authority["WITHHOLD"]),
        "catalogue_other_supported_owners": sorted(authority["SUPPORTED"] - nominated),
    }


def owner_records(root):
    """Read the original Git objects, independent of working-tree edits or untracked records."""
    archive = subprocess.run(  # noqa: S603 - fixed command and immutable revision, no shell.
        ["git", "-C", str(root), "archive", MIM, "data/ingredients/mapped", "data/ingredients/unmapped"],  # noqa: S607
        capture_output=True,
        check=True,
    ).stdout
    owners = {}
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        for member in source:
            path = Path(member.name)
            if len(path.parts) != 4 or path.suffix != ".yaml" or not member.isfile():
                continue
            body = source.extractfile(member).read()
            record = yaml.load(body, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))  # noqa: S506 - safe loaders only.
            owner = record["mim_id"]
            require(owner not in owners, "Duplicate MIM owner")
            owners[owner] = (member.name, digest(body), record)
    return owners


def check_originals(inputs, cohort):
    """Read the whole original dictionary and finalized graph, retaining no recipe in the output."""
    originals = {}
    for key, solution in json.loads(inputs["solutions"]).items():
        require(key == str(solution["id"]), "Outer and inner provider solution IDs disagree")
        for index, row in enumerate(solution.get("recipe", []), 1):
            provider = f"mediadive.ingredient:{row.get('compound_id')}"
            if provider in cohort:
                originals[f"mediadive.solution:{key}#recipe/{index}"] = (provider, row)
    seen = set()
    for edge in table(inputs["ordinary_edges"], literal=True):
        if edge["predicate"] != "biolink:has_part" or not edge.get("source_record"):
            continue
        row = json.loads(edge["source_record"])
        provider = f"mediadive.ingredient:{row.get('compound_id')}"
        if provider not in cohort:
            continue
        locator = edge["source_assertion_id"]
        require(
            locator not in seen
            and originals.get(locator) == (provider, row)
            and edge["subject"] == locator.split("#")[0]
            and edge["object"] == cohort[provider]["ordinary_candidate_endpoints"],
            "Original ingredient occurrence and ordinary finalized graph differ",
        )
        seen.add(locator)
    require(seen == originals.keys(), "Missing original provider occurrence")
    counts = Counter(provider for provider, _ in originals.values())
    require(
        counts == {provider: int(row["occurrences"]) for provider, row in cohort.items()},
        "Census and original provider occurrence counts differ",
    )


def registry_rows(raw, endpoints):
    """Read the physical registry owners and preserve the distinction between evidence and active edges."""
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
        manifest = json.load(archive.extractfile("manifest.json"))

        def member(kind):
            name = "mim-reviewed-registry_" + kind + ".tsv"
            content = archive.extractfile(name).read()
            require(digest(content) == manifest["members"][name]["sha256"], "Changed registry member")
            return table(content, literal=True)

        nodes = {
            row["id"].replace("MIM.ingredient:", "MIM:", 1): row["name"]
            for row in member("nodes")
            if row["ingredient_record_kind"] == "registry_owner"
        }
        evidence = {}
        for edge in member("edges"):
            require(
                not ({edge["subject"], edge["object"]} & endpoints), "Local endpoint became an active registry edge"
            )
            payload = json.loads(edge["ingredient_assertion_json"])
            row, decision = payload["row"], payload["decision"]
            if row["object_id"] not in endpoints:
                continue
            position = decision["source_position"]
            owner = row["subject_id"].replace("MIM:", "MIM.ingredient:", 1)
            require(
                payload["projection"] == "evidence_only"
                and (edge["object"], edge["predicate"], edge["relation"])
                == (owner, "biolink:related_to", "IAO:0000136")
                and edge["subject"] == "MIM.assertion:" + edge["ingredient_bundle_sha256"] + "-" + position
                and digest(json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
                == decision["row_sha256"]
                and position not in evidence,
                "Invalid registry evidence-only projection",
            )
            evidence[position] = decision
        return nodes, evidence


def inspect(inputs, mim_root, canary=False):
    """Compare the registered owner evidence and the separately selected source decisions."""
    for name, expected in PINS.items():
        require(digest(inputs[name]) == expected, "Unrecognized frozen input: " + name)
    population = list(table(inputs["endpoints"]))
    require(len(population) == len({r["source_id"] for r in population}) == 1214, "Incomplete source census")
    cohort = {r["source_id"]: r for r in population if r["candidate_route"] == "kg_local"}
    require(len(cohort) == 41, "Wrong ordinary endpoint scope")
    if canary:
        key = min(cohort, key=lambda k: int(k.split(":")[1]))
        cohort = {key: cohort[key]}
    check_originals(inputs, cohort)
    owners = owner_records(mim_root)
    endpoints = {row["ordinary_candidate_endpoints"] for row in cohort.values()}
    registry, evidence = registry_rows(inputs["registry"], endpoints)
    require(set(owners) == set(registry), "Current native owner set differs from registry")
    catalogue = json.loads(inputs["catalogue"])
    by_provider = {f"mediadive.ingredient:{r['id']}": r for r in catalogue["data"]}
    require(len(by_provider) == catalogue["count"] == len(catalogue["data"]), "Incomplete or repeated catalogue IDs")
    decisions = defaultdict(list)
    for row in table(inputs["dispositions"]):
        decisions[row["object_id"]].append(row)
    require(
        evidence == {r["source_position"]: r for endpoint in endpoints for r in decisions[endpoint]},
        "Original mapping decisions and registry evidence differ",
    )
    migrated = {}
    for row in table(inputs["migration"]):
        owner = row["new_subject_id"]
        require(owner in owners and owner not in migrated, "Missing or repeated permanent migration owner")
        migrated[owner] = row
    native = {}
    with zipfile.ZipFile(io.BytesIO(inputs["source_package"])) as package:
        for name in package.namelist():
            if name.startswith("providers/") and name.endswith("/decisions.tsv"):
                for row in table(package.read(name)):
                    require(row["source"] not in native, "Repeated admitted provider decision")
                    native[row["source"]] = row
    statuses = {r["source_id"]: r for r in table(inputs["material_status"]) if r["producer"] == "MediaDive"}
    require(len(statuses) == 1214, "Wrong source scope in prior review")
    by_label, by_identifier = defaultdict(set), defaultdict(set)
    for owner, (_, _, record) in owners.items():
        if record["mapping_status"] != "REJECTED":
            by_label[normalized(record["preferred_term"])].add(owner)
            by_identifier[record["identifier"]].add(owner)
    rows = []
    for provider, observation in sorted(cohort.items()):
        endpoint = observation["ordinary_candidate_endpoints"]
        require(endpoint.startswith(("kgmicrobe.compound:", "kgmicrobe.ingredient:")), "Unexpected local target")
        source = by_provider[provider]
        matches = decisions[endpoint]
        for row in matches:
            path, sha, record = owners[row["subject_id"]]
            require((path, sha) == (row["owner_record"], row["owner_record_sha256"]), "Changed mapping owner")
            require(registry[row["subject_id"]] == record["preferred_term"], "Changed registry owner label")
        supported = sorted(
            {
                r["subject_id"]
                for r in matches
                if r["disposition"] == "SUPPORTED" and r["predicate_id"] == "skos:exactMatch"
            }
        )
        held = sorted({r["subject_id"] for r in matches if r["disposition"] == "WITHHOLD"})
        other = sorted(
            {
                r["subject_id"]
                for r in matches
                if r["disposition"] == "SUPPORTED" and r["predicate_id"] != "skos:exactMatch"
            }
        )
        names = sorted(by_label[normalized(source["name"])])
        identifiers = sorted(by_identifier[endpoint])
        prior = statuses[provider]
        owner_set = set(supported)
        forms = sorted({owners[o][2].get("ingredient_type") or "UNSPECIFIED" for o in owner_set})
        authority = sorted(k for k in ("ChEBI", "PubChem", "CAS-RN") if source.get(k))
        authority_owners = defaultdict(set)
        # Only ChEBI and CAS occur as catalogue authority namespaces in the frozen MIM release.
        for field, prefix in (("ChEBI", "CHEBI:"), ("CAS-RN", "cas:")):
            if source.get(field):
                accession = prefix + str(source[field]).removeprefix(prefix)
                for match in decisions[accession]:
                    if match["predicate_id"] == "skos:exactMatch":
                        authority_owners[match["disposition"]].add(match["subject_id"])
        source_case = native.get(provider, {})
        rows.append(
            {
                "provider": provider,
                "endpoint": endpoint,
                "occurrences": int(observation["occurrences"]),
                "supported_exact_owners": supported,
                "held_target_owners": held,
                "other_supported_owners": other,
                "native_identifier_owners": identifiers,
                "preferred_label_owners": names,
                "migrated_owners": sorted(owner_set.intersection(migrated)),
                "migration_current_path_matches": sorted(
                    o for o in owner_set.intersection(migrated) if owners[o][0] == migrated[o]["owner_record"]
                ),
                "migration_current_alias_matches": sorted(
                    o
                    for o in owner_set.intersection(migrated)
                    if migrated[o]["old_subject_id"] in (owners[o][2].get("legacy_identifiers") or [])
                ),
                "owner_types": forms,
                "catalogue_authority_fields": authority,
                **owner_agreement(supported, identifiers, names, authority_owners),
                "prior_source_decision": prior["build_source_decision"],
                "prior_source_owner": prior["build_source_mim_id"],
                "source_package_decision": source_case.get("disposition", ""),
                "source_package_owner": source_case.get("owner", ""),
                "direct_provider_mapping_rows": len(decisions[provider]),
                "registry_evidence_only_rows": len(matches),
                "registry_active_local_target_edges": 0,
            }
        )
    return rows


def main():
    """Persist a private case ledger and the aggregate review summary together."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in PINS:
        parser.add_argument("--" + name.replace("_", "-"), type=Path, required=True)
    parser.add_argument("--mim-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--canary", action="store_true")
    args = parser.parse_args()
    rows = inspect({name: getattr(args, name).read_bytes() for name in PINS}, args.mim_root, args.canary)
    summary = {
        "providers": len(rows),
        "occurrences": sum(r["occurrences"] for r in rows),
        "distinct_local_endpoints": len({r["endpoint"] for r in rows}),
        "unique_supported_exact_local_owner": sum(len(r["supported_exact_owners"]) == 1 for r in rows),
        "no_supported_exact_local_owner": sum(not r["supported_exact_owners"] for r in rows),
        "multiple_supported_exact_local_owners": sum(len(r["supported_exact_owners"]) > 1 for r in rows),
        "withheld_local_target": sum(bool(r["held_target_owners"]) for r in rows),
        "exact_owner_is_sole_preferred_name": sum(r["exact_owner_is_sole_preferred_name"] for r in rows),
        "exact_owner_is_sole_primary": sum(r["exact_owner_is_sole_primary"] for r in rows),
        "with_migrated_owner": sum(bool(r["migrated_owners"]) for r in rows),
        "registry_evidence_only_local_target_pairs": len(
            {(r["endpoint"], owner) for r in rows for owner in r["supported_exact_owners"]}
        ),
        "registry_active_local_target_edges": 0,
        "prior_source_decisions": dict(Counter(r["prior_source_decision"] for r in rows)),
        "frozen_source_package_decisions": dict(Counter(r["source_package_decision"] or "NO_DECISION" for r in rows)),
        "current_mapping_rows_addressing_provider": sum(r["direct_provider_mapping_rows"] for r in rows),
        "with_catalogue_authority_field": sum(bool(r["catalogue_authority_fields"]) for r in rows),
        "catalogue_exact_supported_owner_overlap": sum(
            bool(r["catalogue_exact_supported_owner_overlap"]) for r in rows
        ),
        "catalogue_exact_held_owner_overlap": sum(bool(r["catalogue_exact_held_owner_overlap"]) for r in rows),
        "catalogue_other_supported_owner": sum(bool(r["catalogue_other_supported_owners"]) for r in rows),
        "owner_type_combinations": dict(Counter("+".join(r["owner_types"]) or "NONE" for r in rows)),
        "source_bindings_added": 0,
    }
    require(not args.output.exists(), "Destination already exists")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temporary:
        output = Path(temporary) / "inventory"
        output.mkdir()
        (output / "case-evidence.json").write_text(json.dumps(rows, indent=2, sort_keys=True) + "\n")
        (output / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
        require(not args.output.exists(), "Destination appeared during inspection")
        output.rename(args.output)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
