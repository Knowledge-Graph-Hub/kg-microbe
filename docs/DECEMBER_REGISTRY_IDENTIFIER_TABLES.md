# December MIM registry identifier tables

`python -m kg_microbe.registry_identifier_tables` projects the authenticated standalone MIM registry into four identifier tables. It uses the December registry validator and the SSSOM graph projection of the [standalone registry producer](REVIEWED_MIM_REGISTRY.md).

## Prepare the December inputs

Use a local workspace with the layout below. The selector accepts absolute paths and checks the original input bytes. The December pin identifies the source archive by URL and SHA-256 and lists the expected checksums for the four reviewed release files.

| Local path | Source and integrity check |
| --- | --- |
| `mappings/mim_reviewed_release.json` | Save the [December pin from KGM commit `44b8bbf3`](https://raw.githubusercontent.com/Knowledge-Graph-Hub/kg-microbe/44b8bbf33e9b8e45b520a09cdfde3933a0635746/mappings/mim_reviewed_release.json). Its SHA-256 is `70d6558cb9a0f8f014e3205cf9afd2fedcbb90ef2587550d8ccad1b594666705`. The file of the same name in the `065d7ed9` checkout selects an earlier release. |
| `mim-source-865c13d8.tar.gz` | Use the original MIM commit archive named in the December pin. Its SHA-256 is `27d5a1fa8a21b52e7d4583806f6fd92e7d9fa96f3bafdee316d7de4da2646501`. |
| `reviewed-release/` | Use the four files from the staged December review or the `mim-reviewed-sssom` artifact of the [pinned MIM workflow](https://github.com/CultureBotAI/MediaIngredientMech/actions/runs/47474447559). They are `manifest.json` (SHA-256 `686f09628ae60a102af2e7199bf366663d1c90fd2672aa6470a65ad388423579`), `ingredient_mappings.sssom.tsv`, `withheld_mappings.sssom.tsv` and `mapping-dispositions.tsv`. Compare the three TSV checksums with `files` in the December pin. |
| `subject-id-migration.tsv` | Use the staged December migration or the member of that name in the staged December `mim-reviewed-sssom.tar.gz` package. The four-file workflow artifact above contains only the reviewed mappings and decisions. The [MIM package producer](https://github.com/CultureBotAI/MediaIngredientMech/blob/865c13d8e6be03144d555babcc4e916ba98eef68/src/mediaingredientmech/export/sssom_release_package.py) generates the migration from the frozen owner records. Its TSV SHA-256 is `176456535a350e72617d5223ce05d6f3338a19844f5269d49d364cc696b90ca9`. |
| `raw/micro.owl` | Put the [pinned MicrO ontology](https://raw.githubusercontent.com/carrineblank/MicrO/73963269d9a681157d710f272f8e65e4f7e8897e/MicrOandImportModules/MicrO.owl) directly under `raw`, alongside `mim_registry/`. Its SHA-256 is `ef21dbfab755143a9c390ad274d4e1405f344f6a8dbfbd749de09af0b4b54910`. |

Create `raw/mim_registry/selection.json` with the actual absolute paths on your machine. For example, if the inputs are under `/work/december`, use the following selector.

```json
{
  "release_pin": "/work/december/mappings/mim_reviewed_release.json",
  "release_pin_sha256": "70d6558cb9a0f8f014e3205cf9afd2fedcbb90ef2587550d8ccad1b594666705",
  "archive": "/work/december/mim-source-865c13d8.tar.gz",
  "release": "/work/december/reviewed-release"
}
```

## Create or verify the download

Run from the KG-Microbe checkout in its Python environment. Use a new ZIP path in an existing output directory.

```sh
python -m kg_microbe.registry_identifier_tables \
  --selection /work/december/raw/mim_registry/selection.json \
  --migration /work/december/subject-id-migration.tsv \
  --archive /work/december/december-mim-registry-identifiers.zip
```

Add `--verify` to the same command to reconstruct the tables and compare every archived member. To verify the exact December download bytes, run `shasum -a 256 /work/december/december-mim-registry-identifiers.zip` and compare the result with `91925ea2de16236bea1f48068cc593b3c2dfd907dc1f4618ee532815616573b0`.

| Table | Contents |
| --- | --- |
| `registered-ingredients.tsv` | Every permanent MIM ID, its KG-Microbe identifier, the record's native mapping status and the SHA-256 of its owner record. |
| `external-mappings.tsv` | Supported exact or broader links to allowlisted external database IDs, retaining the original predicate direction and SSSOM row digest. |
| `mapping-decisions.tsv` | Every reviewed original candidate with its source position, identifiers, original predicate, official disposition, graph projection and evidence hashes. Rows marked `evidence_only` are audit observations. |
| `legacy-to-permanent.tsv` | Each original subject ID, permanent MIM ID and graph ID, checked against its registered owner. |

`manifest.json` identifies the original registry commit, native ledgers, release and migration hashes, all output hashes, counts and the ingredient IRI prefix. `MIM.ingredient:` is the ingredient namespace used inside KG-Microbe. `MIM:` in the two registry lookup tables is the original MediaIngredientMech spelling. Provider-to-owner links are qualified separately from this registry projection.

## Attribution to include with the ZIP

> These tables are derived from the December registry and reviewed mappings by MediaIngredientMech and contributors. KG-Microbe converted the permanent and legacy identifiers into lookup tables, retained each original mapping decision, and selected eligible external mappings for the active table. Project-authored source data are licensed under Creative Commons Attribution 4.0 International (CC BY 4.0). Retain upstream source attributions with redistribution. Third-party material retains its original terms. [Source and original attributions](https://github.com/CultureBotAI/MediaIngredientMech/tree/865c13d8e6be03144d555babcc4e916ba98eef68) · [Upstream data licence](https://github.com/CultureBotAI/MediaIngredientMech/blob/865c13d8e6be03144d555babcc4e916ba98eef68/LICENSE-DATA) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
