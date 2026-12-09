# Source and registry rehearsal for nested stock 5980

The December M1 MediaDive source build adds one material owner, `MIM:0002997`, at 308 original positions referencing `mediadive.solution:5980`. Each position retains its native child recipe and original fields. The additional ingredient assertion points to the reviewed whole-stock owner. The complete 114,163 prior edges and 32,072 prior nodes survived unchanged. The new graph contains 114,471 edges and 32,073 nodes. [MIM scientific intake](https://github.com/CultureBotAI/MediaIngredientMech/pull/1885) · [KG source admission](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2082)

| MediaDive source positions | Reviewed permanent MIM | Reviewed external with MIM owner | Outstanding | Total |
| --- | ---: | ---: | ---: | ---: |
| Direct ingredients | 162 | 4 | 34,967 | 35,133 |
| Nested references examined for a whole-material role | 308 | 0 | 4,513 | 4,821 |
| Combined positions | 470 | 4 | 39,480 | 39,954 |

These are occurrence counts. The independent source/registry gate used both MIM downloads and the original registry and found 9,980 permanent identities. It returned exit 2 for the outstanding identities, other producers' unverified ingredient-role coverage and the unverified final whole-build archive. The source/registry receipt SHA-256 is `d866f4b72d851178ad805e81702e68e7c05ed4ede986709b31edd17773917001`. [Aggregate receipt](source-registry-census-summary.json)

The native source revision was `1cd708253d877b17edda21cbf4f97274022db9ee`. The M1 environment supplied the pre-existing KG dependencies, the sealed MediaDive generation and previously selected native ontology/BacDive inputs. The enrolled manifest SHA-256 is `053eb2855359a810cefb31f20311f17ccc4e4ae309d11f637a0dc1d9324a5009`. The ingredient and unified mapping inputs were respectively `7700a8fca989c00997ee1de7923953a0ed6c795b2ac3e4dc13af29b89d0ff429` and `da54d6dbc483f42594567f9d52e7a705ed8a87ca824e763bb03222709c24e8e7`. The first original-position canary matched its complete source row and expected owner. The full source finalized at `163a8e723fb1784bc036444d53946903d6209d947fba4e28ddd162bfa376a5f7`. The private SQLite snapshot of the 2,725,195,776-byte NCIt authority also passed with less available space than its logical size. [Snapshot readback](ncit-snapshot-2083.json)

Run the ordinary source and gate with the frozen inputs and the paired-registry selection. The local selection used here had SHA-256 `36557e0fc526e68fa05f031ec492339e7c5d91fff38d64b951ee08921cf0c71e`. Independently project the aggregate from the full gate result, then run the existing loose and tar readers on a fresh private output path.

```sh
kg transform --no-show-status -i "$RAW" -o "$TRANSFORMED" -s mediadive \
  --reviewed-ingredient-manifest "$REVIEWED_INPUT_MANIFEST"
kg check-ingredient-release --selection "$SOURCE_AND_REGISTRY_SELECTION" > source-registry-census.json
jq -e -f scripts/adhoc/summarize_nested_stock_census_2074.jq source-registry-census.json
python scripts/adhoc/archive_nested_material_source_2074.py \
  --source "$TRANSFORMED/mediadive" --previous "$PREVIOUS_MEDIADIVE_SOURCE" \
  --output "$PRIVATE_OUTPUT/new-source-only.tar.gz" > source-archive.json
```

Two physical source-only tar writes and their loose manifests passed. Both tar files contain the same manifest (`c8f112b7e8659f8a5370658d43810d2e8d5c89bf13d347621a2913ab1e10f875`) and the same 12 checked member identities. The first tar SHA-256 is `9c92c71087ec9739813f12e0fc68c22c4e043f63b5b874cd4f337fcdc3b1557b`. The repeat is `b9105b83bfb2e8c27d8ef4a2a20188db6ba97bce56fc542023548376fc78f148`. The ordinary writer records staging and compression timestamps. These checks cover the finalized MediaDive source. Whole-build archive admission remains open. [Repeat archive receipt](source-archive.json) · [Container reproducibility](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2091)
