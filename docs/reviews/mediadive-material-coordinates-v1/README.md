# Coordinate-scoped permanent ingredient IDs

The ordinary MediaDive profile `mediadive-1855-water-ferrous-and-material-coordinates-v1` admits 27 of the 1,876 source positions for yeast extract (ingredient 16) at `MIM.ingredient:0002661`. The 1,849 OPEN positions retain their existing graph endpoint `FOODON:03315426` and receive no reviewed identity credit. The same FOODON identifier occurs in the withheld external assertion at canonical row 2976. The graph admits no equivalence from that assertion.

Select the existing iron profile inputs and supply `--reviewed-mediadive-material-coverage` with the MIM native coordinate coverage. The material and iron selections share the exact reviewed mapping release. The material enrollment includes the distinct scientific review pair, native target, permanent owner, original occurrence hashes and full withheld row. The persisted source and portable package are independently checked against those same identities.

| Native evidence | SHA-256 |
|---|---|
| Full material coverage | `05b327d2106fffc6548dd2ad8d7a93a13a45373e46a4f9ce2027606151a7b359` |
| Selected consumer claims | `2aa0c8d8de0ee924ffa59a18b441558740e5c9966834d65131ac1575fa796e92` |
| Withheld external assertion | `9fa0511125ace9b949bbad3529b7333a6337ced4008ccc6e5dcdf46354e40694` |

The source receipt and graph retain each native input and original position. `kg check-ingredient-release` accepts `ordinary-ingredient-release-1985/water-ferrous-and-material-coordinates-v1` as the selection profile. [Native MIM package and reviews](https://github.com/CultureBotAI/MediaIngredientMech/pull/1838) · [Prior iron and water profile](../mediadive-ferrous-coordinates-v1/README.md)

## Rehearsal against the frozen build inputs

The one-position canary gave the same result on M5 and M1. The full M5 run exhausted scratch space while staging the NCIt authority. M1 completed two ordinary MediaDive transforms at `aba4b742971aab78c4cfab6a0b41106c2c211ed5` using the frozen M5 inputs. All 14,457 members of the selected provider generation passed checksum verification. The two completed source runs produced byte-identical nodes, edges, finalization receipts and Biolink 4.4.6 fingerprints. [Original canary](original-canary.json)

Comparison against the previous M5 graph covered all 114,163 edge records. Exactly 27 target identifiers changed. Every other edge field and every other row matched. A sorted full-row comparison of nodes found one new row for `MIM.ingredient:0002661` and no removed rows. [Complete edge comparison](ordinary-source-comparison.json)

The registry-backed census counted 35,133 MediaDive ingredient positions. It accepted 161 at permanent MIM identifiers and four at an exact external identifier. The remaining 34,968 await a verified source identity. Only one of 1,214 source ingredient identifiers has every position accepted. The release gate returned status 2 for outstanding source identities, incomplete producer-role coverage and the unverified final archive. The full census has SHA-256 `07dab891bdb4418d6166942a3b65ba2bceb6adcd282d41a54c88e3b455e56c5c`. [Native census excerpt](ordinary-census.json)

```sh
poetry run kg check-ingredient-release "$SELECTION" --show-rows > census.json
jq -ef scripts/adhoc/summarize_material_ingredient_census.jq census.json
```
