# Extract source 16 and whole-MediaDive counts from the native ingredient census for #2035, 2026-12-09.
# Run jq -ef with the JSON emitted by kg check-ingredient-release --show-rows.
if .profile != "ordinary-ingredient-release-1985/water-ferrous-and-material-coordinates-v1"
   or (.curation_rows | type) != "array"
then error("expected the complete material-profile census")
else
  {
    profile, production_ready, blockers, archive, archive_sha256,
    kgm_gate_revision, kgm_producer_checkout_revision, mim_revision,
    inventory_sha256, registry_manifest_sha256, release_selection_sha256,
    source_members, source_fingerprint_sha256, source_finalization_sha256,
    occurrence_endpoint_sha256, mediadive,
    source_16: [.curation_rows[] | select(.source_id == "mediadive.ingredient:16")]
  }
end
