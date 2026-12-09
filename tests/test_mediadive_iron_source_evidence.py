"""Ensure private source-evidence readback retains the complete native qualification and scope."""

import copy

import pytest

from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from scripts.adhoc.package_mediadive_iron_source_evidence import SCOPE, check_manifest


@pytest.mark.parametrize(
    "field",
    [
        "generation",
        "summary",
        "endpoint_state_counts",
        "interpretation",
        "extra",
        "version",
        "boolean_version",
        "extra_envelope",
        "scope",
    ],
)
def test_only_whole_original_source_qualification_is_accepted(field):
    """Reject manifest-only rewrites even when every physical graph or scientific evidence byte is original."""
    portable = [
        {
            "generation": {"id": "original"},
            "summary": {"association_coverage_complete": False},
            "endpoint_state_counts": {"unknown_unavailable": 3},
            "interpretation": "source coverage only",
        }
    ]
    manifest = {
        "manifest_version": 1,
        "provenance": {"source_evidence_scope": dict(SCOPE), "source_qualifications": copy.deepcopy(portable)},
        "members": {},
    }
    check_manifest(manifest, portable)
    if field in portable[0] or field == "extra":
        manifest["provenance"]["source_qualifications"][0][field] = "different"
    elif field == "version":
        manifest["manifest_version"] = 2
    elif field == "boolean_version":
        manifest["manifest_version"] = True
    elif field == "extra_envelope":
        manifest["unverified"] = {}
    elif field == "scope":
        manifest["provenance"]["source_evidence_scope"]["full_build"] = True
    with pytest.raises(SourceFinalizationRequired):
        check_manifest(manifest, portable)
