# Compare the original and stock-241 finalized source inputs for KG #2107 (2026-12-09).
# Use jq -e -s -f with the preceding v4 and new v5 source_finalization.json in that order.
def digests: .consumed_inputs | map_values(.sha256);
if length != 2 then error("expected two source markers") else . end
| (.[0] | digests) as $prior | (.[1] | digests) as $next
| "reviewed_ingredient_input_manifest" as $roster
| "reviewed_nested_stock_intake_241" as $member
| if ($prior[$roster] == "6b50e9e1374aef6f0e5fcaf7db47c3481cb78e04a9eb8b92edb80f8f70d5c63a"
      and $next[$roster] == "18b5119f0f931cad20a355cab334a1a7c8f17cf272145ae091350607e5635305"
      and $next[$member] == "0e2d05b50c26103af76cc3a25b4e17465e180acfdd8a3b90d1b18fc6242dc964"
      and ($prior | has($member) | not)
      and (($prior | del(.[$roster])) == ($next | del(.[$roster], .[$member]))))
  then {
    previous_inputs: ($prior | length),
    current_inputs: ($next | length),
    unchanged_inputs: (($prior | length) - 1),
    previous_roster: $prior[$roster],
    current_roster: $next[$roster],
    new_stock_packet: $next[$member]
  }
  else error("source inputs disagree outside the selected roster and packet") end
