# Project the ordinary source/registry census to aggregate material identities for #2074, 2026-12-09.
# Run jq -e -f on the completed original check-ingredient-release JSON.
{
  source_finalization_sha256,
  source_fingerprint_sha256,
  kgm_gate_revision,
  kgm_producer_checkout_revision,
  ingredient_input_manifest_sha256: .ingredient_input_manifest.sha256,
  mim_download_pair: (.mim_download_pair | {
    sssom_sha256, companion_sha256, registered_identities, ingredient_nodes, source_sssom_counts
  }),
  direct: (.mediadive | {occurrences, occurrences_by_identity_evidence}),
  nested: (.mediadive_nested_solutions | {
    occurrences, source_solution_ids, source_solution_ids_with_definition,
    reviewed_whole_material_occurrences, unverified_whole_material_occurrences,
    reviewed_occurrences_by_source_solution
  }),
  production_ready,
  archive,
  blockers
}
