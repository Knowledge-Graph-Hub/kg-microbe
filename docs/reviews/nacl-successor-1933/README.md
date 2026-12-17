# NaCl material coverage successor

The ordinary v6 source replay assigns `MIM.ingredient:0001837` to 1,582 reviewed NaCl positions: 1,581 additions and one retained control. All 72 excluded positions retain their original endpoints and remain open. The source population, original external exact assertion and other material selections are unchanged. [Exact graph comparison](source-comparison.json)

Every one of the 114,819 edge rows and 32,075 node rows survives. Exactly 1,581 edge endpoints change; there are no other row changes, additions or removals. The native producer fingerprint remains `99833205be544e1feebc3a0fcbc8fc3e7320109581918c3ae4a957593e7cdb83`. Of 50 physical source inputs, 48 retain the v5 bytes; only the reviewed NaCl packet and input manifest differ. [Verified prerequisites](retry-prerequisites.json)

The ordinary source–registry census verifies 1,747 of 35,133 direct positions (1,743 permanent MIM endpoints and four reviewed external endpoints). Nested coverage is 656 of 4,821. Combined coverage in this candidate source is 2,403 of 39,954 positions, with 37,551 open. Its dedicated 15-member source archive reproduced these counts. The merged production archive still requires a full-build witness. [Aggregate census](source-registry-census-summary.json) · [Source archive readback](source-archive-readback.json)

The archived edge and node tables matched the input census across all 114,819 edges and 32,075 nodes. The native loose reader and standalone tar reader both accepted the source package. The corrected staging check binds the copied bytes to the original input before writing the archive. The independent readback streams the complete physical graph members and checks both digests again. The final private tar has SHA-256 `d7d5ea001f4ee2b7f9f5f8102e53b8cfaa2527fc6ce277f23e6e6ce05685f1db`. Archive creation metadata can change the tar digest between runs. The graph bytes, material counts and endpoint digests matched the preceding rehearsal. The original reader listed three outstanding source blockers. The corrected release gate also requires independent evidence that the whole build participated. [Member check](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2139) · [Full-build gate](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2140)

To reproduce the archive, run the following from the physical v6 producer checkout using the project's installed Python. `ARCHIVE_TOOL` points to `scripts/adhoc/archive_nacl_material_source.py` on this review branch. The separate, fully populated reader checkout is pinned to `74a29e15c3692cdb90d54f5afc5ebe4936deb22c`. Both output paths must be fresh.

```sh
PYTHONPATH=. python "$ARCHIVE_TOOL" "$SOURCE_SELECTION" "$ORIGINAL_LOOSE_CENSUS" \
  "$PRIVATE_SOURCE_TAR" "$AGGREGATE_RECEIPT" "$READER_CHECKOUT"
```

The immutable v6 roster has SHA-256 `336cfed81544dc31795fbe56bb7fa0f03b40a341fb67322fab899312373a58a6`. It preserves v1–v5 and every other v5 enrollment. The source writer is pinned to `2608183ad1c46dc25038d3bc58ee109055303c6f`; the census reader ran at `9f7f4bb206135fefdd70ff4f4fb6755c3a6ef2ad`. The native census returned exit 2 for its explicit remaining production blockers. Its full private report has SHA-256 `0d19b012249e71c73ac415b4de2ca89eac3841b1f122a80741e3cbc96540b3a2`.

The fresh primary and independent skeptical MIM reports assess the same target `12c3bd33f0c688c83acc52eb901a51279622ce35f9c31441b591130df9e9e4a9`. Native MIM export, separate validation and all-coordinate consumer readback passed. The genuine review pins and export receipts are retained in [MIM PR 1939](https://github.com/CultureBotAI/MediaIngredientMech/pull/1939). No earlier coordinate's votes were reused. The external `WITHHOLD` remains in force. [Enrollment](enrollment.json) · [Ordinary original-position and registry canary](canary.json)

The first writer failed before graph output because its sparse checkout omitted two required tracked review documents. [Issue 2127](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2127) records the failure and the verified 50-input preflight fix. The complete private failure log has SHA-256 `80641ccf0be6223c17090a3515259c4a65ece3f74249b225c5dac3b80bdff0b5`. The two documents were restored from the actual source Git tree and matched their original hashes. [Restored inputs](restored-review-docs.json)

The read-only review also recorded and corrected three reporting defects: the native producer-field name ([2122](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2122)), invoking the comparison outside its retained producer namespace ([2133](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2133)), and comparing a full registry object with an older summary projection ([2134](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2134)). The [context rejection](comparison-context-rejection.log) and [projection rejection](summary-projection-rejection.log) remain visible. All native validation guards were retained.

The 25 focused manifest/material tests and format/spelling preparation passed. This branch carries the separately reviewed prerequisites from [PR 2117](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2117). Repository-wide gate evidence is recorded separately for the final committed candidate; the source pin above remains unchanged.

The single full gate completed at exact code revision `74a29e15c3692cdb90d54f5afc5ebe4936deb22c`: all four commands exited 0, with 10,946 tests passed, 120 skipped and 1,336 warnings. The pytest command took 5,513.17 seconds; pytest itself reported 5,466.81 seconds. The native [gate ledger](gate/results.json) and its four original logs are retained together. Ledger SHA-256 is `9b456ed97b0afbaa55785e0db42a1bded667b88b4e67f88a177e65e736f87859`; [full-test log](gate/4-pytest.log) SHA-256 is `a806298b1bd4c1aafc926682d6345424b1cf962ed4ce2fd8774576d2c43b915e`. The empty merge-config log is the actual successful command output. This documentation-only follow-up does not relabel the tested revision. Native MIM acceptance was `NOT_REQUESTED`, all three selector environment variables were unset, and source/graph-release acceptance remains separately scoped.

Reproduction uses the actual retained MIM export and original v5 inputs. The enrollment helper creates the v6 roster from the v5 base; existing outputs are refused. The staging helper hydrates the retained review documents from the candidate Git tree, clones original runtime inputs privately, and verifies original mapping receipts. Run its `--verify-prerequisites --manifest PATH_TO_V6` mode before the ordinary writer. Read the graph using the producer checkout as the working directory and Python namespace:

```sh
kg transform -s mediadive --reviewed-ingredient-manifest PATH_TO_V6
PYTHONPATH=. python CODE_CHECKOUT/scripts/adhoc/compare_nacl_successor_source.py --previous V5_SOURCE --source V6_SOURCE --manifest-sha256 336cfed81544dc31795fbe56bb7fa0f03b40a341fb67322fab899312373a58a6 --output FRESH_RECEIPT
kg check-ingredient-release SOURCE_SELECTION_JSON
```

[Prepare inputs and canary](../../../scripts/adhoc/prepare_nacl_successor_inputs.py) · [Stage and preflight](../../../scripts/adhoc/stage_nacl_successor.py) · [Compare all graph rows](../../../scripts/adhoc/compare_nacl_successor_source.py) · [Summarize the native census](../../../scripts/adhoc/summarize_nacl_source_census.py)
