# BacDive acetone fields from the reviewed MIM cohort

KG-Microbe's ordinary BacDive writer emitted `CHEBI:15347` and recorded the original opaque field locator at each of the ten positions reviewed by MIM. All ten occur inside lists. The replay submitted each complete original parent block to the writer, then compared its post-write locator and complete item hash with the corresponding MIM evidence. The first field passed before the ten-field run. The original quinic-acid control also reproduced byte for byte.

The MIM acetone entry is `MIM:0000256`. Its inventory source key awaits a namespace decision. The receipts count successful source writes, with zero accepted source-to-MIM bindings and zero verified occurrences in the final archive. [MIM chemical and source-field evidence](https://github.com/CultureBotAI/MediaIngredientMech/pull/1941) · [BacDive archive and namespace requirements](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2002)

| Item | SHA-256 |
| --- | --- |
| MIM input cohort | `6dbb7ae582b52a651dd03c6dbf30508129eba4267b4975a4ebae24e5fdb26b3c` |
| [One original field](writer-canary.json) | `0c857bb1c302293ec5bb536b3470bb97b5dc4314a5eb76a23612ed6500c9f017` |
| [All ten original fields](writer-full.json) | `68c3d09ef9bf330307dc5349d32373aa084c19dae62afa6643b27765d1537178` |
| [Earlier quinic acid control](../quinic-occurrences/writer-canary.json) | `3686da0530b2b5a909f35633be54afa9d15bd1d918ffd2ac611b18b2c1b139a9` |

Use the project's locked Python environment. Set `MIM` to the MIM checkout, `RAW` to the frozen BacDive source file and `KG_MICROBE_METPO_TEMPLATE_DIR` to the directory containing its selected routing template. Extract the input from the exact MIM Git revision to a new file in a private working directory.

```sh
git -C "$MIM" show eec6757f3c11ab3d7fdd39a63cc34a1d864f8b8a:reports/bacdive_acetone_material_20261209/cohort.json > "$COHORT"
PYTHONPATH=. python scripts/adhoc/probe_bacdive_quinic_writer.py \
  --raw "$RAW" --selection "$COHORT" --mim-evidence --first
PYTHONPATH=. python scripts/adhoc/probe_bacdive_quinic_writer.py \
  --raw "$RAW" --selection "$COHORT" --mim-evidence
```

The full producer accepts the same immutable MIM bytes through `BacDiveTransform.run(mim_material_evidence=cohort_path)`. Its report requires every selected field to have been observed after the ordinary graph write. Production acceptance still requires preserving the receipt at source finalization and joining the selected occurrences to the packaged KG. [Source-finalization tracking](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2007)
