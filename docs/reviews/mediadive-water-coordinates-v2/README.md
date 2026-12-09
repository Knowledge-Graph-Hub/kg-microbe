# Composed distilled-water ingredient review

The opt-in `mediadive-1855-and-water-coordinates-v2` profile reads two separate native MIM source-coordinate coverage files. Both scientific assessments concern the incoming material `MIM:0000963`. The first supplies 118 positions, the second supplies five. The source catalogue, all 3,958 original coordinates, complete row and enclosing-context digests, embedded copy counts, permanent owner inputs and external release scope must agree. Any overlap between the two supported sets stops the transform. The reviewed JCM stock retains its eleven-position selection. [118-position MIM candidate](https://github.com/CultureBotAI/MediaIngredientMech/issues/1810) · [Five-position MIM candidate](https://github.com/CultureBotAI/MediaIngredientMech/pull/1830)

| Input | Native coverage SHA-256 | Native consumer claims SHA-256 |
|---|---|---|
| 118 positions | `4f34c75a1c8fa92aba53da9778d2d44ba8b16f5c5765d9d3cd8aae7eaebf1f7c` | `adc5c99ce54814e707569934b66b9e5d51fa47664ed705c0ba04604db031a51b` |
| Five positions | `c15ac0bf55948cf3d0fab8ccbfbc0668aec7516fc111624039ad7426de85355c` | `e6ac2e0f135994c7d908dc1d72f6912bef8ae5d9b3e3f8929b74600021c436a6` |

Supply each original MIM coverage file through its own option. Use the versioned JCM mapping inputs and provider inventory from the existing profile. The ordinary writer matches each source position and ingredient row to choose its endpoint. The remaining 3,835 water positions retain the original MediaDive ID. Both native evidence files are required for source validation and portable graph verification. [Earlier profile](../mediadive-water-coordinates-v1/README.md)

```sh
poetry run kg transform -s mediadive \
  --reviewed-mediadive-ingredient mediadive-1855-and-water-coordinates-v2 \
  --reviewed-mediadive-coordinate-coverage "$WATER_118_COVERAGE" \
  --reviewed-mediadive-additional-coordinate-coverage "$WATER_5_COVERAGE"
```

Select `ordinary-ingredient-release-1985/water-coordinates-v2` in the ingredient-release selection document to assess this profile. Reopen every emitted ingredient position with `poetry run kg check-ingredient-release SELECTION --show-rows`. Complete archive verification additionally takes `--archive ARCHIVE`. The external exact mapping to `CHEBI:15377` stays withheld.
