# BacDive substrate material identifiers

The frozen ordinary BacDive graph contains all 130 distinct ChEBI identifiers referenced by the 131 reviewed MIM proposals. The source inventory contains 1,118 material keys. The two original spellings `Salicin` and `salicin` have separate keys and share CHEBI:17814 and MIM:0002232. Each proposed source key retains the original ChEBI identifier and one supported exact MIM-to-ChEBI row. [Upstream material review](https://github.com/CultureBotAI/MediaIngredientMech/pull/1757)

The M5 canary used the literal source key for (−)-quinic acid, catalogue position 155 (zero-based), CHEBI:17521 and MIM:0000002. The existing ordinary node and complete released SSSOM row 2 matched. The same command subsequently checked the full cohort. Its JSON records the digest of each matched ordinary node row, raw catalogue identity, typed material evidence, permanent owner and complete released assertion. It reads the exact frozen source bytes and verifies the retained inputs again before returning. [Canary](quinic-canary.json) · [131 source keys](131-materials.json)

The 131 source bindings remain proposed. The frozen edge table has no original item locator or provider material key, so a shared ChEBI endpoint cannot identify which source assertion created an occurrence. The zero verified-occurrence count records the scope of this check. The marker's edge SHA is reported as declared provenance. Material admission still needs a source-scoped selection and ordinary occurrence-to-archive evidence. [KG-Microbe source receipt](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2007)

## Reproduce the M5 readback

Use the BacDive graph and raw source from the `6e1f02f9…` finalization, the original typed inventory with `source-inputs/bacdive.tsv` and `bacdive-final-source-bindings/outcomes.json`, the MIM proposal checkout at `3c3eda877`, and the December SSSOM archive `4094cbd4…`. Both result files record the complete input pins.

```sh
kg inspect-bacdive-materials --kg-input "$KG_INPUT" --inventory "$INVENTORY" \
  --mim-input "$MIM_INPUT" --archive "$SSSOM_ARCHIVE" \
  --source-key 'bacdive.material-label:%28-%29-quinic%20acid' > quinic-canary.json
cmp quinic-canary.json docs/bacdive-material-readback-2002/quinic-canary.json
kg inspect-bacdive-materials --kg-input "$KG_INPUT" --inventory "$INVENTORY" \
  --mim-input "$MIM_INPUT" --archive "$SSSOM_ARCHIVE" > 131-materials.json
cmp 131-materials.json docs/bacdive-material-readback-2002/131-materials.json
```
