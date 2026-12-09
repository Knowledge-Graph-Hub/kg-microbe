# Reviewed distilled-water ingredient positions

The optional `mediadive-1855-and-water-coordinates-v1` profile extends the reviewed JCM ingredient selection. MIM applied its two native scientific reviews to the complete original MediaDive ingredient 4 inventory. The KGM reader accepts the resulting coverage product only at SHA-256 `4f34c75a1c8fa92aba53da9778d2d44ba8b16f5c5765d9d3cd8aae7eaebf1f7c`. It reproduces the 118 native consumer claims and checks the actual compound catalogue, solution inventory and embedded medium details against their native MIM fingerprints. [Versioned MIM selection](https://github.com/CultureBotAI/MediaIngredientMech/blob/3554bb709dd485728183f7a53cdfd9c74233496f/reports/successor_sssom_20261208/mediadive-distilled-water/coordinate-request.json) · [Two-machine native result](https://github.com/CultureBotAI/MediaIngredientMech/issues/1810)

The ordinary writer checks the original coordinate and complete row before returning its endpoint. It uses the permanent owner `MIM.ingredient:0000963` with preferred name “Distilled water” at the 118 supported positions. The other 3,840 retain `mediadive.ingredient:4`. The owner's exact ChEBI assertion at canonical position 1078 remains withheld. The source-finalization check, merge qualification, and compressed and loose archive checks verify the complete open and supported sets. Archived evidence contains the original row and context digests, native owner fingerprint, scoped reviews and external decision.

Use the native MIM export's unmodified `source-coordinate-coverage.json` for `MIM_COVERAGE`. For the source-level comparison, `JCM_SOURCE` is the preceding finalized ordinary JCM source directory.

```sh
PYTHONPATH=. python scripts/adhoc/check_ordinary_water_coordinates.py canary "$MIM_COVERAGE" "$MEDIADIVE_GENERATION"
poetry run kg transform -s mediadive -i "$RAW_ROOT" -o data/transformed \
  --reviewed-mediadive-ingredient mediadive-1855-and-water-coordinates-v1 \
  --reviewed-mediadive-coordinate-coverage "$MIM_COVERAGE"
PYTHONPATH=. python scripts/adhoc/check_ordinary_water_coordinates.py compare "$JCM_SOURCE" data/transformed/mediadive "$MIM_COVERAGE"
```

For the ingredient-release census choose `ordinary-ingredient-release-1985/water-coordinates-v1` as the selection profile and point its `mediadive` field at this finalized graph. `kg check-ingredient-release` evaluates each original coordinate and reports the remaining unresolved material identities. To require this generation in an ordinary merge, pass `--require-reviewed-mediadive-ingredient mediadive-1855-and-water-coordinates-v1`. Complete construction still requires the canonical configured producer roster and its separate ingredient-release gate. [Ingredient-release census](../ingredient-release-1985/README.md)
