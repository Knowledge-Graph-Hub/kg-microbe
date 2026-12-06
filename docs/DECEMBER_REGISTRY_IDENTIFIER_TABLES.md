# December MIM registry identifier tables

`python -m kg_microbe.registry_identifier_tables` projects the authenticated standalone MIM registry into a reproducible ZIP download. It uses the same December registry validator and SSSOM graph projection as the standalone registry producer. Its inputs are the standalone producer's `raw/mim_registry/selection.json` and the native December `subject-id-migration.tsv`.

```sh
python -m kg_microbe.registry_identifier_tables \
  --selection /path/to/raw/mim_registry/selection.json \
  --migration /path/to/subject-id-migration.tsv \
  --archive /path/to/december-mim-registry-identifiers.zip
```

Add `--verify` to reconstruct the expected contents from the native inputs and compare every archived member. Creation requires a new destination in an existing directory.

| Table | Contents |
| --- | --- |
| `registered-ingredients.tsv` | Every permanent MIM ID, its KG-Microbe identifier, the record's native mapping status and the SHA-256 of its owner record. |
| `external-mappings.tsv` | Supported exact or broader links to allowlisted external database IDs, retaining the original predicate direction and SSSOM row digest. |
| `mapping-decisions.tsv` | Every reviewed original candidate with its source position, identifiers, original predicate, official disposition, graph projection and evidence hashes. Rows marked `evidence_only` are audit observations. |
| `legacy-to-permanent.tsv` | Each original subject ID, permanent MIM ID and graph ID, checked against its registered owner. |

`manifest.json` identifies the original registry commit, native ledgers, release and migration hashes, all output hashes, counts and the ingredient IRI prefix. `MIM.ingredient:` is the ingredient namespace used inside KG-Microbe. `MIM:` in the two registry lookup tables is the original MediaIngredientMech spelling. Provider-to-owner links are qualified separately from this registry projection.
