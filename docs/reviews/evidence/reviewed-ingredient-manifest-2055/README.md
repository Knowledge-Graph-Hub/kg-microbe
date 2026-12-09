# Sodium chloride source-coordinate admission

The native MIM candidate identified one MediaDive source position for the permanent NaCl owner. The original corpus contains 1,654 positions for this provider ingredient. The ordinary KG-Microbe writer emitted `MIM.ingredient:0001837` for solution 171, position 3. The other 1,653 retain their existing external endpoint and remain open for source-identity review. The independently reviewed source does not qualify the withheld exact chemical assertion at canonical position 2048. [Original MIM assessment selection](https://github.com/CultureBotAI/MediaIngredientMech/blob/30fd342411cfa51c8de81404619b867cc5e4b6f5/reports/successor_sssom_20261208/mediadive-nacl-native/reviewed-request.json)

The ordinary producer and occurrence census ran on `6acdfe1a22ea50ce19bc370be0d53df63b399338`. Across 35,133 original MediaDive positions, 162 have a reviewed permanent identifier and four have a reviewed exact external identifier. The remaining 34,967 still need source-identity evidence. Of 1,214 distinct source ingredient IDs, 1,213 have at least one unresolved position. The original census report SHA-256 is `5f9b3d89fd820e75f17a9b3a225b37cddf5f1ae37964c4587a22fddd7fb82f1f`. Its final KG archive status is unverified.

The graph comparison reopened every physical row from the preceding and current ordinary writers. Exactly one endpoint changed and one permanent node was added. The final source graph has 114,163 edges and 32,072 nodes. [Graph comparison](graph-comparison.json) · [Comparison implementation](https://github.com/Knowledge-Graph-Hub/kg-microbe/blob/655c15cff3415171687d744c66d680aaf22a1ade/scripts/adhoc/compare_reviewed_ingredient_manifest_graphs.py)

The two registry checks reopen the original provider snapshots, all selected physical coverage and release bodies, the complete MIM registry source archive and its 9,980 owners. Both verify the current 8,312 supported and 1,308 withheld assertions. The first roster selected 27 of 1,876 yeast-extract coordinates. The second roster adds the one NaCl coordinate. [First native receipt](v1-native-source-receipt.json) · [Second native receipt](v2-native-source-receipt.json) · [Original-position canary](nacl-original-canary-6acdfe1a2.json)

To repeat the registry readback from a KG-Microbe checkout with its original physical inputs, run the following command. Pass the expected digest from the independent source selection and a fresh output pathname.

```sh
PYTHONPATH=. poetry run python scripts/adhoc/recheck_manifest_registry_census_2037.py \
  "$source_finalization" "$registry_selection" "$ingredient_input_manifest_sha256" "$new_receipt"
```
