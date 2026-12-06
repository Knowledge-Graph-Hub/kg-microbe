# Record the KGM #1911/#1926 paired mapping review, 2026-12-05.
# Inputs (jq -s -f): two generation reports, their two independent readbacks,
# complete-field-review, original 1,214-ID census, original row conservation,
# direct lineage, historical-55 replay, current resolver review, and raw archive readback.
# Output: a portable input-fingerprint and acceptance record for the draft pair.
def require_ok($condition; $label):
  if $condition then . else error($label) end;
def portable($root; $data):
  with_entries(.key |= (
    if startswith($root + "/") then "kgm/" + ltrimstr($root + "/")
    elif startswith($data + "/") then "inputs/" + ltrimstr($data + "/")
    else error("unrecognized fingerprint locator") end));
.[0] as $first | .[1] as $again | .[2] as $a | .[3] as $b | .[4] as $fields |
.[5] as $census | .[6] as $conserve | .[7] as $lineage | .[8] as $overrides | .[9] as $lookup | .[10] as $archive |
($a.source|split("/")|.[:-2]|join("/") + "/final") as $inputs |
($first.input_sha256 | portable($a.source; $inputs)) as $first_pins |
($again.input_sha256 | portable($b.source; $inputs)) as $repeat_pins |
require_ok(($first_pins|length)==202 and ($first_pins|keys)==($repeat_pins|keys); "input inventory") |
require_ok($first.candidate_sha256==$again.candidate_sha256 and $first.candidate_sha256==$census.unified_sha256; "candidate mismatch") |
require_ok($a.products["candidate.sssom.tsv.gz"].table_sha256==$b.products["candidate.sssom.tsv.gz"].table_sha256; "data rows") |
require_ok($census.occurrences==35133 and $census.source_ids==1214; "incomplete MediaDive census") |
require_ok($lookup.ordinary_exact_owner_resolutions_matching_supported_target==1675 and $lineage.counts.rows==11691; "mapping acceptance") |
{
  schema_version: 1,
  scope: "Draft ordinary MIM supported/unified pair; full KG and publication pending",
  builder: $a.commit,
  native_pin: $first.upstream_provenance.pin,
  first_generation_report_sha256: $a.report_sha256,
  second_generation_report_sha256: $b.report_sha256,
  first_inputs_sha256: $first_pins,
  second_input_changes: ([$repeat_pins | to_entries[] | select(.value != $first_pins[.key])] | from_entries),
  first: {counts:$first.counts, products:($a.products|map_values(del(.previous_header_sha256)))},
  repeat: {counts:$again.counts, products:($b.products|map_values(del(.previous_header_sha256)))},
  quarantine_first_reasons: $conserve.quarantine_reasons,
  conservation: $conserve.counts,
  independent_source_lineage: $lineage.counts,
  uniform_column_comparison: $fields.direct_binary_header_comparisons,
  changed_fields_on_surviving_native_rows: $fields.native_fields_changed_on_1723_survivors,
  withdrawn_native_predicates: $fields.withdrawn_predicates,
  current_lookup: {exact_owners:$lookup.exact_owners, matching:$lookup.ordinary_exact_owner_resolutions_matching_supported_target,
     mismatch:$lookup.exact_mismatches, broader_items:($lookup.broader_claims|length),
     directed_projections:([$lookup.broader_claims[].projected_children|length]|add)},
  historical_metatraits: {distinct_traits:$overrides.distinct_traits, individual_route_checks:$overrides.route_checks,
    all_five_routes_match:$overrides.all_five_route_payloads_match_november},
  mediadive: ($census | {commit,source_ids,occurrences,solutions,raw_solutions_sha256,original_edge_sha256,source_endpoints_sha256,
    november_source_ids,ordinary_candidate_source_ids,november_occurrences,ordinary_candidate_occurrences,changes,network_calls}),
  archived_mediadive: ($archive|{kgm_commit,graph_files,edges,nodes,earlier_edges,original_ingredient_occurrences,checked_graph_and_audit_members,complete_kgm_build}),
  production_authorized: false
}
