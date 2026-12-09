# Ferrous sulfate heptahydrate at four original MediaDive positions

The `mediadive-1855-water-and-ferrous-coordinates-v1` profile joins four original positions of MediaDive ingredient 12 to permanent owner `MIM:0001089`. The reviewed release supports `skos:exactMatch` to `CHEBI:75836` at canonical row 1213. This admission applies to four of 409 positions. The other 405 retain their previous review status even when the existing graph resolver emits the same ChEBI identifier. The eleven JCM and 123 water positions retain their earlier permanent identifiers. [Iron source reviews and reproducible export](https://github.com/CultureBotAI/MediaIngredientMech/pull/1834) · [Earlier water selection](../mediadive-water-coordinates-v2/README.md)

| Evidence | SHA-256 |
|---|---|
| Native iron coordinate coverage | `7a0de1a316c4fd7d5280281444b438e6169c090b901e5df28e9e2cc9a6861313` |
| Native consumer claims | `186a5a058de32bb8eefed46180cc35972741141a4cf6fce0d5e8591f1669af02` |
| Iron coverage's native reviewed SSSOM archive | `1e5357160774064ae652e6494dbc20cc3906a70117019b8be526053847c16ea9` |
| Complete original SSSOM row | `2b32692cdf3c24a6413e52bcee804f60a343114057deba3ad330bf4013d8ac05` |

The earlier source census at KG-Microbe revision `d39f41e85` records all 409 of these positions at `CHEBI:75836`. The iron profile checks that physical endpoint for all 409 and grants the reviewed exact classification only to the four selected original records. [Earlier 35,133-position source census](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2011)

```sh
poetry run kg transform -s mediadive \
  --reviewed-mediadive-ingredient mediadive-1855-water-and-ferrous-coordinates-v1 \
  --reviewed-mediadive-coordinate-coverage "$WATER_118_COVERAGE" \
  --reviewed-mediadive-additional-coordinate-coverage "$WATER_5_COVERAGE" \
  --reviewed-mediadive-iron-coverage "$IRON_COVERAGE" \
  --reviewed-mediadive-iron-release "$IRON_SSSOM_ARCHIVE"
```

Use `ordinary-ingredient-release-1985/water-and-ferrous-coordinates-v1` in the ingredient selection document. Run `poetry run kg check-ingredient-release SELECTION --show-rows` to reopen the finalized source, enrolled population and independent registry. Supply `--archive ARCHIVE` to also verify the archived graph. Both the native coverage and its complete SSSOM archive travel with the portable qualification.
