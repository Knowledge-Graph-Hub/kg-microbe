# Verify and project the complete v7 archive census against its loose census and physical comparison.
# KG #2145, 2026-12-09. Supply the two original JSON reports via --slurpfile source and package.
def scientific_census: del(.archive, .archive_sha256, .archive_input_participation);
$source[0] as $loose | $package[0] as $physical |
if
  ($source | length) == 1 and ($package | length) == 1 and
  scientific_census == ($loose | scientific_census) and
  $loose.archive == "unverified" and .archive == "mediadive_occurrences_match" and
  .archive_input_participation == "finalized_source_only" and .build_input_manifest_sha256 == null and
  (.blockers | index("final_archive_ingredient_occurrences_unverified")) != null and
  .production_ready == false and $physical.kgx_merge_performed == false and
  .archive_sha256 == $physical.physical_source_archive_sha256 and
  .source_finalization_sha256 == $physical.source_finalization_sha256 and
  .ingredient_input_manifest.sha256 == $physical.v7_sha256 and
  .source_members == ($physical.source_graph | map_values(del(.rows))) and
  .mediadive_nested_solutions.reviewed_occurrences_by_source_solution["mediadive.solution:4178"] == 21
then {
  archive, archive_sha256, archive_input_participation, build_input_manifest_sha256, production_ready, blockers,
  kgm_gate_revision, kgm_producer_checkout_revision, source_finalization_sha256, source_fingerprint_sha256,
  ingredient_input_manifest_sha256: .ingredient_input_manifest.sha256, occurrence_endpoint_sha256,
  nested_occurrence_endpoint_sha256: .mediadive_nested_solutions.occurrence_endpoint_sha256,
  direct: (.mediadive | {occurrences, occurrences_by_identity_evidence}),
  nested: (.mediadive_nested_solutions | {occurrences, reviewed_whole_material_occurrences,
    unverified_whole_material_occurrences, reviewed_occurrences_by_source_solution}),
  total_source_occurrences: .mediadive_recipe_ingredient_occurrences,
  reviewed_source_occurrences: ((.mediadive.occurrences_by_identity_evidence |
    .reviewed_permanent_mim + .reviewed_exact_same_material) + .mediadive_nested_solutions.reviewed_whole_material_occurrences),
  open_source_occurrences: (.mediadive.occurrences_by_identity_evidence.missing_current_source_identity_review +
    .mediadive_nested_solutions.unverified_whole_material_occurrences)
} else error("The source-only classification, frozen member identities or complete occurrence census differs") end
