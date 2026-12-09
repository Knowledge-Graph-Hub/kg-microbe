"""Bind selected KGX configuration slots to their admitted producer inputs and exact published archive."""

import re
from pathlib import Path

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json

PROTOCOL = "kg-microbe/admitted-graph-inputs/v1"
ARCHIVE_PROTOCOL = "kg-microbe/admitted-archive/v1"
SUFFIX = "_admitted_inputs.json"


def require(condition, message):
    """Refuse incomplete, unbound or changed source participation evidence."""
    if not condition:
        raise ValueError("Merge source participation: " + message)


def filenames(definition):
    """Use the same source input order as KGX, including single-file and node-only sources."""
    names = definition["input"]["filename"]
    return [names] if isinstance(names, str) else names


def graph_inputs(config, config_file, sources, admission, resolve):
    """Retain only configured inputs actually selected for KGX, using their successful strict admissions."""
    if not getattr(admission, "graph_inputs", None):
        return None
    selected = {}
    definitions = {}
    for name, definition in config["merged_graph"]["source"].items():
        if sources and name not in sources:
            continue
        definitions[name] = content_sha256(canonical_json(definition))
        selected[name] = []
        for filename in filenames(definition):
            path = Path(resolve(filename))
            require(path in admission.graph_inputs, "missing accepted graph input " + str(path))
            selected[name].append(
                {**admission.graph_inputs[path], "configured_filename_sha256": content_sha256(filename.encode())}
            )
    return {
        "protocol": PROTOCOL,
        "merge_config_sha256": admission.capture(config_file)["sha256"],
        "sources": selected,
        "source_order": list(selected),
        "source_definitions_sha256": definitions,
    }


def archive_receipt(identity, inputs):
    """Bind an independently retainable producer manifest to every compressed byte of its own package."""
    return {"protocol": ARCHIVE_PROTOCOL, "archive": identity, "graph_inputs": inputs}


def write_receipt(output, archive, inputs):
    """Write the trusted producer's detached manifest inside the same publication stage."""
    payload = archive_receipt(SourceAdmission().capture(archive), inputs)
    with output.open("xb") as handle:
        handle.write(canonical_json(payload) + b"\n")


def selected_manifest(chosen, guard, staged=None):
    """Select a retained digest-pinned build or the exact output requested for a live, staged merge."""
    if chosen is None:
        return None, None
    require(isinstance(chosen, dict), "invalid build input manifest selection")
    if set(chosen) == {"publish_paths"}:
        paths = chosen["publish_paths"]
        require(
            isinstance(paths, list)
            and paths
            and all(isinstance(value, str) and Path(value).is_absolute() for value in paths),
            "select absolute future build manifest paths",
        )
        if staged is None:
            return None, None
        staged_path, published_path = staged
        require(
            published_path.resolve() in {Path(p).resolve() for p in paths}, "staged build manifest was not selected"
        )
        raw = guard.capture(staged_path, retain=True)
    else:
        require(set(chosen) == {"path", "sha256"}, "select a retained build manifest by path and digest")
        raw = guard.capture(Path(chosen["path"]), retain=True)
        require(content_sha256(raw) == chosen["sha256"], "changed caller-selected build manifest")
        if staged is not None:
            require(guard.capture(staged[0], retain=True) == raw, "staged build differs from selected build manifest")
    return read_json(raw), content_sha256(raw)


def _plain_name(name):
    """Accept a single unambiguous portable filename."""
    return isinstance(name, str) and bool(name) and name not in (".", "..") and "/" not in name and "\\" not in name


def _identity(value, *, named=False):
    """Validate all fields of an admitted content identity without accepting booleans for sizes."""
    keys = {"bytes", "sha256", "name"} if named else {"bytes", "sha256"}
    return (
        isinstance(value, dict)
        and set(value) == keys
        and type(value["bytes"]) is int
        and value["bytes"] >= 0
        and isinstance(value["sha256"], str)
        and re.fullmatch("[a-f0-9]{64}", value["sha256"])
        and (not named or _plain_name(value["name"]))
    )


def archive_scope(provenance, archive_identity, expected, configured, mediadive=None, registry=None):
    """Classify actual graph scope, with whole-build credit available only from a separately pinned manifest."""
    inputs = provenance.get("admitted_graph_inputs")
    if provenance.get("scope") == "finalized_mediadive_source_only" or provenance.get("kgx_merge_performed") is False:
        require(inputs is None and expected is None, "source-only archive cannot attest a KGX merge")
        return "finalized_source_only"
    if inputs is None:
        require(expected is None, "selected build manifest has no matching participation in this historical archive")
        return "historical_participation_unverified"
    require(
        isinstance(inputs, dict)
        and set(inputs) == {"protocol", "merge_config_sha256", "sources", "source_order", "source_definitions_sha256"}
        and inputs["protocol"] == PROTOCOL
        and inputs["merge_config_sha256"] == provenance["merge_config"]["sha256"]
        and isinstance(inputs["sources"], dict)
        and bool(inputs["sources"])
        and isinstance(inputs["source_order"], list)
        and len(inputs["source_order"]) == len(inputs["sources"])
        and all(isinstance(name, str) for name in inputs["source_order"])
        and set(inputs["source_order"]) == inputs["sources"].keys()
        and isinstance(inputs["source_definitions_sha256"], dict)
        and inputs["source_definitions_sha256"].keys() == inputs["sources"].keys()
        and all(
            isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest)
            for digest in inputs["source_definitions_sha256"].values()
        ),
        "invalid archived graph input declaration",
    )
    if expected is not None:
        require(
            canonical_json(expected) == canonical_json(archive_receipt(archive_identity, inputs)),
            "caller-selected manifest differs from the physical archive or admitted inputs",
        )
    ordinary = {name: filenames(definition) for name, definition in configured.items()}
    selected = inputs["sources"]
    if "mim_registry" in selected:
        native = provenance.get("mim_registry")
        require(
            set(selected) == {"mim_registry"}
            and isinstance(native, dict)
            and registry is not None
            and all(native.get(key) == value for key, value in registry.items())
            and native.keys() == registry.keys() | {"active_external", "nodes", "edges"}
            and all(type(native[key]) is int and native[key] >= 0 for key in ("active_external", "nodes", "edges")),
            "archive differs from the independently selected registry producer",
        )
    for name, members in selected.items():
        require(isinstance(members, list) and members, "missing input members for " + name)
        for member in members:
            require(
                isinstance(member, dict)
                and set(member)
                == {
                    "configured_filename_sha256",
                    "member",
                    "producer",
                    "identity",
                    "completion",
                    "fingerprint",
                    "fingerprint_location",
                }
                and _plain_name(member["member"])
                and isinstance(member["producer"], str)
                and bool(member["producer"])
                and isinstance(member["configured_filename_sha256"], str)
                and re.fullmatch("[a-f0-9]{64}", member["configured_filename_sha256"])
                and _identity(member["identity"])
                and _identity(member["completion"], named=True)
                and member["completion"]["name"].endswith("source_finalization.json")
                and _identity(member["fingerprint"], named=True)
                and member["fingerprint"]["name"] == "source_fingerprint.json"
                and (
                    member["fingerprint_location"] == "graph_directory"
                    or (member["fingerprint_location"] == "producer_parent" and member["producer"] == "bakta")
                ),
                "incomplete admitted input for " + name,
            )
        if name == "mim_registry" and name not in ordinary:
            require(
                {m["member"] for m in members} == {"nodes.tsv", "edges.tsv"}
                and len(members) == 2
                and all(m["producer"] == "mim_registry" for m in members),
                "unexpected registry graph inputs",
            )
    if expected is None:
        return "independent_build_manifest_missing"
    require(
        [name for name in inputs["source_order"] if name in ordinary]
        == [name for name in ordinary if name in selected],
        "different source order from intended build",
    )
    if mediadive is not None:
        material_inputs = selected.get("mediadive", [])
        require(
            len(material_inputs) == len(mediadive["members"])
            and {value["member"] for value in material_inputs} == set(mediadive["members"])
            and all(
                value["identity"] == mediadive["members"].get(value["member"])
                and value["producer"] == "mediadive"
                and value["completion"]["sha256"] == mediadive["completion"]
                and value["fingerprint"]["sha256"] == mediadive["fingerprint"]
                for value in material_inputs
            ),
            "archived MediaDive graph inputs differ from the independently selected ingredient source",
        )
    for name, configured_members in ordinary.items():
        if name not in selected:
            continue
        require(
            inputs["source_definitions_sha256"][name] == content_sha256(canonical_json(configured[name])),
            "different source definition for intended source " + name,
        )
        require(
            [m["configured_filename_sha256"] for m in selected[name]]
            == [content_sha256(value.encode()) for value in configured_members]
            and [m["member"] for m in selected[name]] == [Path(value).name for value in configured_members],
            "member selection differs from intended source " + name,
        )
        for slot, filename in zip(selected[name], configured_members, strict=True):
            directory = Path(filename).parent
            intended_producer = "bakta" if directory.parent.name == "bakta" else directory.name
            if intended_producer == "prego_habitat":
                intended_producer = "prego"
            require(slot["producer"] == intended_producer, "different native producer for intended source " + name)
    if ordinary.keys() - selected.keys() or selected.keys() - ordinary.keys() - {"mim_registry"}:
        return "verified_different_source_roster"
    return "verified_complete_build_inputs"
